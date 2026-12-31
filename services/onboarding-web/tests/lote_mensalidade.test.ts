/** A régua da mensalidade no lote (KAM-534): desligada não corre nem serve séries, e o registo nunca diz a loja. */

import assert from "node:assert/strict";
import { test } from "node:test";

import type { RelatorioDaRegua } from "@kamba/core-ts/pagamentos";

import { Mensalidade, ligarRegua, registarVoltaDaRegua } from "../src/lote/mensalidade.ts";

const LOJA = "3f2504e0-4f89-41d3-9a0c-0305e82c3301";

function registo() {
  const escrito: string[] = [];
  const linha = (nivel: string) => (campos: { outcome?: string }) => void escrito.push(`${nivel} ${campos.outcome}${JSON.stringify(campos).includes(LOJA) ? " LOJA" : ""}`);
  return { escrito, log: { info: linha("info"), warn: linha("warn"), error: linha("error") } as never };
}

test("KAM-534: com a flag por ligar não se toca na base", () => {
  const { log } = registo();
  const lote = { connect: () => assert.fail("tocou na base"), query: () => assert.fail("tocou na base") } as never;
  for (const valor of [undefined, "", "1", "true"]) {
    assert.equal(ligarRegua({ lote, sms: null, env: { KAMBA_MENSALIDADE: valor, KAMBA_PARAGEM_DO_ASSISTENTE: "ligada" }, log }), null);
  }
});

test("KAM-534: as séries só existem depois de ligada, e a que não se consegue ler não faz as outras cair", async () => {
  const m = new Mensalidade();
  const { log, escrito } = registo();
  assert.equal(m.exposicao(), "");
  m.ligar();
  const lote = {
    query: async (sql: string) => {
      if (sql.includes("entregue_at IS NULL")) throw new Error("caiu");
      return { rows: [{ valor: 7 }] };
    },
  };
  await m.ler(lote as never, log);
  const texto = m.exposicao();
  for (const serie of ["mensalidade_parada_age_seconds", "mensalidade_lojas_sem_preco", "mensalidade_declaracao_por_ver_age_seconds", "mensalidade_paragens_do_dia"]) {
    assert.match(texto, new RegExp(`^${serie} 7$`, "m"));
  }
  assert.doesNotMatch(texto, /^mensalidade_aviso_por_entregar_age_seconds 7$/m);
  assert.match(texto, /mensalidade_paragens_adiadas 0/);
  assert.deepEqual(escrito, ["error mensalidade_por_ler"]);
});

test("KAM-534: uma volta sem nada não escreve, e a que tem diz o que fez sem dizer a loja", () => {
  const { log, escrito } = registo();
  const nada = { criadas: 0, passos: [], retomados: [], adiadas: [], falhas: [] };
  registarVoltaDaRegua(log, nada as unknown as RelatorioDaRegua);
  assert.deepEqual(escrito, []);
  registarVoltaDaRegua(log, {
    criadas: 1, retomados: [LOJA], adiadas: [LOJA], falhas: [LOJA],
    passos: [{ tenantId: LOJA, passo: "pedido" }, { tenantId: LOJA, passo: "pedido" }, { tenantId: LOJA, passo: "paragem" }],
  } as unknown as RelatorioDaRegua);
  assert.deepEqual(escrito, [
    "info mensalidade_assinaturas_criadas", "info mensalidade_pedido", "info mensalidade_paragem", "info mensalidade_assistente_retomado",
    "warn mensalidade_paragem_adiada", "error mensalidade_com_falhas",
  ]);
});
