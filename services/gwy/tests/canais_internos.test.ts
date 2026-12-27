/**
 * O que o arranque do GWY monta para o `POST /internal/channels` (KAM-443).
 *
 * Aqui prova-se a decisão (que configuração serve a rota, e o que se diz no registo) e
 * a forma da transacção. O processo a sério, com base e fila, está em
 * `db/tests_integracao/test_gwy_e_entrada.py`.
 */

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { Logger } from "@kamba/core-ts/logger";
import {
  type ClienteSql,
  GraphRecusouError,
  type Onboarding,
} from "@kamba/core-ts/onboarding";
import { EnvSecretProvider } from "@kamba/core-ts/secrets";

import {
  PAPEL_DOS_CANAIS,
  PapelDosCanaisError,
  montarCanaisInternos,
  transaccaoDosCanais,
} from "../src/canais_internos.ts";

const KEK = `k-ensaio:${Buffer.alloc(32, 7).toString("base64")}`;

const CREDENCIAL = "de-ensaio";

const COMPLETO = {
  KAMBA_GWY_CANAIS_DB_URL: "postgres://kamba_batch:x@127.0.0.1:1/kamba",
  KAMBA_SECRET_GWY_CANAIS_TOKEN: CREDENCIAL,
  KAMBA_META_APP_ID: "123456",
  KAMBA_SECRET_DOPPLER_META_TOKENS_ESCRITA: "ensaio-escrita",
  KAMBA_SECRET_KEK_TOKEN_CLIENTE: KEK,
};

async function arrancar(env: Record<string, string | undefined>) {
  const linhas: string[] = [];
  const log = new Logger("gwy", { destino: { write: (linha: string) => linhas.push(linha) }, estrito: true });
  const r = await montarCanaisInternos({
    env,
    provider: new EnvSecretProvider({ ambiente: "staging", env }),
    appSecret: "ensaio-app",
    log,
  });
  await r.fechar();
  return { r, registo: linhas.join("\n") };
}

describe("o que o arranque decide", () => {
  const sem = (...nomes: string[]) =>
    Object.fromEntries(Object.entries(COMPLETO).filter(([nome]) => !nomes.includes(nome)));

  for (const [nome, env, desfecho, serve, codigo] of [
    ["tudo", COMPLETO, "canais_internos_montados", true, null],
    ["nada", {}, "canais_internos_desligados", false, null],
    ["sem credencial", sem("KAMBA_SECRET_GWY_CANAIS_TOKEN"), "canais_internos_mal_configurados", false, "sem_credencial"],
    ["credencial só com espaços", { ...COMPLETO, KAMBA_SECRET_GWY_CANAIS_TOKEN: "  " }, "canais_internos_mal_configurados", false, "sem_credencial"],
    ["sem base", sem("KAMBA_GWY_CANAIS_DB_URL"), "canais_internos_mal_configurados", false, "sem_base"],
    ["uma URL sem forma", { ...COMPLETO, KAMBA_GWY_CANAIS_DB_URL: "segredo sem forma" }, "canais_internos_mal_configurados", false, "url_invalida"],
    ["uma versão da Graph sem forma", { ...COMPLETO, KAMBA_META_GRAPH_VERSION: "ontem" }, "canais_internos_mal_configurados", false, "VersaoDaGraphInvalidaError"],
    ["sem app_id", sem("KAMBA_META_APP_ID"), "canais_internos_sem_meta", true, "sem_app_id"],
    ["sem token de escrita", sem("KAMBA_SECRET_DOPPLER_META_TOKENS_ESCRITA"), "canais_internos_sem_meta", true, "sem_token_de_escrita"],
    ["sem KEK", sem("KAMBA_SECRET_KEK_TOKEN_CLIENTE"), "canais_internos_sem_meta", true, "sem_kek"],
    ["uma KEK sem kid", { ...COMPLETO, KAMBA_SECRET_KEK_TOKEN_CLIENTE: Buffer.alloc(32, 7).toString("base64") }, "canais_internos_sem_meta", true, "sem_kek"],
  ] as const) {
    it(`${nome} => ${desfecho}`, async () => {
      const { r, registo } = await arrancar(env);
      assert.equal(r.desfecho, desfecho);
      assert.equal(r.canais !== undefined, serve);
      assert.ok(registo.includes(desfecho), registo);
      if (codigo !== null) assert.ok(registo.includes(codigo), registo);
      for (const valor of Object.values(COMPLETO)) assert.ok(!registo.includes(valor), "um valor saiu no registo");
      assert.ok(!registo.includes("segredo sem forma"));
    });
  }
});

/** Uma ligação que regista as instruções e responde com o papel dado. */
function ligacao(papel: string, falhaNo?: string) {
  const instrucoes: string[] = [];
  const soltas: (Error | undefined)[] = [];
  return {
    instrucoes,
    soltas,
    ligar: async () => ({
      query: async (texto: string) => {
        instrucoes.push(texto);
        if (texto === falhaNo) throw new Error(`falhou ${texto}`);
        return { rows: texto.includes("current_user") ? [{ papel }] : [], rowCount: 0 };
      },
      release: (erro?: Error) => void soltas.push(erro),
    }) as never,
  };
}

const SERVICO = (sql: ClienteSql) => ({ sql }) as unknown as Onboarding;

describe("a transacção de cada pedido", () => {
  it("confirma, e devolve a ligação ao conjunto", async () => {
    const l = ligacao(PAPEL_DOS_CANAIS);
    assert.equal(await transaccaoDosCanais(l.ligar, SERVICO)(async () => 7), 7);
    assert.deepEqual([l.instrucoes[0], l.instrucoes.at(-1)], ["BEGIN", "COMMIT"]);
    assert.deepEqual(l.soltas, [undefined]);
  });

  it("reverte quando o corpo levanta, e o erro que sobe é o dele", async () => {
    const l = ligacao(PAPEL_DOS_CANAIS);
    const erro = new GraphRecusouError("oauth/access_token", 400, 100);
    await assert.rejects(transaccaoDosCanais(l.ligar, SERVICO)(async () => Promise.reject(erro)), erro);
    assert.equal(l.instrucoes.at(-1), "ROLLBACK");
    assert.ok(!l.instrucoes.includes("COMMIT"));
  });

  it("com outro papel não corre nada: contava só as lojas dele", async () => {
    const l = ligacao("kamba_app");
    let correu = false;
    await assert.rejects(
      transaccaoDosCanais(l.ligar, SERVICO)(async () => {
        correu = true;
      }),
      PapelDosCanaisError,
    );
    assert.equal(correu, false);
    assert.equal(l.instrucoes.at(-1), "ROLLBACK");
  });

  it("uma ligação que nem o ROLLBACK aceita não volta ao conjunto", async () => {
    const l = ligacao(PAPEL_DOS_CANAIS, "ROLLBACK");
    await assert.rejects(transaccaoDosCanais(l.ligar, SERVICO)(async () => Promise.reject(new Error("o do corpo"))), /o do corpo/);
    assert.ok(l.soltas[0] instanceof Error);
  });
});
