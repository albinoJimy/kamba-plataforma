/**
 * O gate de go-live na activação automática (KAM-442).
 *
 * Os casos são os do `policy/golive.casos.json`, que o Python corre também
 * (`libs/py-core/tests/test_golive_casos.py`): é o que prova que as duas
 * linguagens dão a mesma resposta. As consultas comparam-se com as do Python,
 * lidas dos ficheiros.
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";

import {
  avaliarGoLive,
  codigoDaFalta,
  GoLiveSql,
  SQL_DESTINOS_DO_TENANT,
  SQL_DPA_ACEITE,
} from "../src/activacao/index.ts";

const TENANT = "11111111-1111-4111-8111-111111111111";
const MAPA = "1.0+0123456789ab";

interface Caso {
  readonly nome: string;
  readonly destinos: readonly Record<string, unknown>[];
  readonly dpa: boolean;
  readonly mapa: string | null;
  readonly faltas?: readonly string[];
  readonly ilegivel?: boolean;
}

function texto(caminho: string): string {
  return readFileSync(new URL(`../../../${caminho}`, import.meta.url), "utf8");
}

const FICHEIRO = JSON.parse(texto("policy/golive.casos.json")) as {
  readonly ambientes: Readonly<Record<string, "recusa" | "avisa">>;
  readonly casos: readonly Caso[];
};

/** Uma base que responde às duas consultas, ou falha nas que se pedir. */
function base(o: { destinos?: readonly Record<string, unknown>[]; dpa?: unknown; falham?: readonly string[] } = {}) {
  const pedidos: { sql: string; valores: readonly unknown[] | undefined }[] = [];
  return {
    pedidos,
    async query<T>(sql: string, valores?: readonly unknown[]) {
      pedidos.push({ sql, valores });
      if (o.falham?.includes(sql) === true) throw new Error("base em baixo");
      const linhas = sql === SQL_DPA_ACEITE ? [{ aceite: "dpa" in o ? o.dpa : true }] : (o.destinos ?? []);
      return { rows: linhas as unknown as T[] };
    },
  };
}

describe("KAM-442: o gate de go-live, com os casos das duas linguagens", () => {
  for (const c of FICHEIRO.casos) {
    it(c.nome, () => {
      for (const [ambiente, efeito] of Object.entries(FICHEIRO.ambientes)) {
        const a = avaliarGoLive(ambiente, { destinos: c.destinos, dpaAceite: c.dpa, mapaRef: c.mapa });
        if (c.ilegivel === true) {
          assert.deepEqual(a.faltas.map(codigoDaFalta), ["destino_ilegivel"]);
          assert.equal(a.recusa, true, ambiente);
          continue;
        }
        assert.deepEqual(a.faltas.map(codigoDaFalta), c.faltas);
        assert.equal(a.recusa, c.faltas!.length > 0 && efeito === "recusa", ambiente);
      }
    });
  }

  it("as duas consultas sao as do Python, letra a letra", () => {
    const normal = (s: string) => s.replace(/\s+/g, " ").trim();
    const doPython = (caminho: string, nome: string): string => {
      const m = new RegExp(`^${nome} = """([\\s\\S]*?)"""`, "m").exec(texto(`libs/py-core/src/kamba_core/destinos/${caminho}`));
      assert.ok(m, nome);
      return normal(m[1]!).replaceAll("%s", "$1");
    };
    assert.equal(normal(SQL_DESTINOS_DO_TENANT), doPython("consultas.py", "SQL_DESTINOS_DO_TENANT"));
    assert.equal(normal(SQL_DPA_ACEITE).replace(/ AS aceite$/, ""), doPython("dbapi.py", "SQL_DPA_ACEITE"));
  });
});

describe("KAM-442: o gate sobre a base", () => {
  it("le os destinos e o dpa do tenant, e a referencia que lhe derem", async () => {
    const b = base();
    const a = await new GoLiveSql({ leitura: b, ambiente: "prod", mapaRef: async () => MAPA }).avaliar(TENANT);
    assert.deepEqual(a, { faltas: [], recusa: false });
    assert.deepEqual(b.pedidos, [
      { sql: SQL_DESTINOS_DO_TENANT, valores: [TENANT] },
      { sql: SQL_DPA_ACEITE, valores: [TENANT] },
    ]);
  });

  it("sem quem de a referencia do mapa, prod recusa e staging avisa", async () => {
    const faltas = [{ condicao: "mapa", razao: "em_falta" }];
    assert.deepEqual(await new GoLiveSql({ leitura: base(), ambiente: "prod" }).avaliar(TENANT), { faltas, recusa: true });
    assert.deepEqual(await new GoLiveSql({ leitura: base(), ambiente: "staging" }).avaliar(TENANT), { faltas, recusa: false });
  });

  it("uma leitura que falha diz qual, nao levanta, e recusa tambem fora de prod", async () => {
    const mapaRef = async () => MAPA;
    for (const [falham, dpa, mapa, esperada] of [
      [[SQL_DESTINOS_DO_TENANT], true, mapaRef, "destino_ilegivel"],
      [[SQL_DPA_ACEITE], true, mapaRef, "dpa_ilegivel"],
      [[], "t", mapaRef, "dpa_ilegivel"],
      [[], undefined, mapaRef, "dpa_ilegivel"],
      [[], true, () => Promise.reject(new Error("ficheiro em falta")), "mapa_ilegivel"],
    ] as const) {
      for (const ambiente of ["prod", "staging", "dev"]) {
        const a = await new GoLiveSql({ leitura: base({ falham, dpa }), ambiente, mapaRef: mapa }).avaliar(TENANT);
        assert.deepEqual(a.faltas.map(codigoDaFalta), [esperada]);
        assert.equal(a.recusa, true, `${ambiente} ${esperada}`);
      }
    }
  });
});
