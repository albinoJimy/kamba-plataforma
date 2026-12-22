/**
 * As definições da loja: o catálogo e a leitura (KAM-425).
 *
 * Os casos da leitura são os do `policy/definicoes_da_loja.casos.json`, que a
 * bateria de Python (`libs/py-core/tests/test_definicoes_da_loja.py`) corre
 * também; é ela que confere as duas cópias do catálogo com a política.
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";

import {
  CATALOGO,
  definicaoDe,
  definicoesLigadas,
  lerDefinicoes,
  SQL_LER_DEFINICOES,
  type Definicao,
} from "../src/definicoes/index.ts";

const TENANT = "11111111-1111-4111-8111-111111111111";

interface Caso {
  readonly nome: string;
  readonly definicao: string;
  readonly linha: { readonly versao: number; readonly valor: unknown } | null;
  readonly valor: unknown;
  readonly versao: number;
  readonly da_loja: boolean;
  readonly fora: boolean;
}

const FICHEIRO = JSON.parse(
  readFileSync(new URL("../../../policy/definicoes_da_loja.casos.json", import.meta.url), "utf8"),
) as { readonly definicoes: Readonly<Record<string, Definicao>>; readonly casos: readonly Caso[] };

function base(linhas: readonly Readonly<Record<string, unknown>>[]) {
  const pedidos: { sql: string; parametros: readonly unknown[] }[] = [];
  return {
    pedidos,
    query: async (sql: string, parametros: readonly unknown[] = []) => {
      pedidos.push({ sql, parametros });
      return { rows: linhas };
    },
  };
}

describe("a leitura das definições (KAM-425)", () => {
  for (const caso of FICHEIRO.casos) {
    it(`caso comum às duas linguagens: ${caso.nome}`, async () => {
      const d = FICHEIRO.definicoes[caso.definicao];
      assert.ok(d !== undefined);
      const linhas = caso.linha === null ? [] : [{ chave: d.chave, ...caso.linha }];
      assert.deepEqual(await lerDefinicoes(base(linhas), TENANT, [d]), [
        { chave: d.chave, valor: caso.valor, versao: caso.versao, daLoja: caso.da_loja, foraDoCatalogo: caso.fora },
      ]);
    });
  }

  it("lê o catálogo inteiro por omissão, do tenant que se diz e numa consulta só", async () => {
    const bd = base([]);
    const lidas = await lerDefinicoes(bd, TENANT);
    assert.deepEqual(bd.pedidos, [{ sql: SQL_LER_DEFINICOES, parametros: [TENANT, CATALOGO.map((d) => d.chave)] }]);
    assert.deepEqual(lidas.map((l) => [l.chave, l.valor]), CATALOGO.map((d) => [d.chave, d.omissao]));
  });

  it("a falha da base levanta, e não vira a omissão", async () => {
    await assert.rejects(lerDefinicoes({ query: () => Promise.reject(new Error("base")) }, TENANT), /base/);
  });
});

describe("o catálogo e o interruptor (KAM-425)", () => {
  it("uma chave fora do catálogo não tem definição", () => {
    assert.equal(definicaoDe("atendimento.nada"), undefined);
    assert.equal(definicaoDe("atendimento.silencio_dono_min")?.omissao, 30);
  });

  it("só o valor `ligada` liga, e nasce desligado", () => {
    assert.equal(definicoesLigadas({}), false);
    assert.equal(definicoesLigadas({ KAMBA_DEFINICOES_DA_LOJA: "1" }), false);
    assert.equal(definicoesLigadas({ KAMBA_DEFINICOES_DA_LOJA: "ligada" }), true);
  });
});
