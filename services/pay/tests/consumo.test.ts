/**
 * A ligacao do consumidor `pay` (KAM-297): o efeito que o `server.ts` entrega ao
 * BullMQ encaminha cada evento para a accao dele, e as subscricoes de `staging`
 * dizem os mesmos eventos. Os ensaios do `cancelamento.ts` chamam as funcoes
 * directamente; estes passam pelo efeito, que e o que corre em producao.
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { afterEach, describe, it } from "node:test";

import type { ClienteSql, Envelope } from "@kamba/core-ts/eventos";

import { EVENTOS_DO_PAY, VERSAO_DA_RECUSA, criarEfeito, criarNaDlq } from "../src/consumo.ts";
import { SQL_EMITIR_RECUSA } from "../src/sql.ts";
import { emitirReferencia } from "../src/emissao.ts";
import { CHAVE, ENCOMENDA, TENANT, type Montagem, montar } from "./montagem.ts";

const RAIZ = new URL("../../../", import.meta.url);

/** O exemplo do contrato, com a encomenda e a loja dos ensaios. */
function envelope(tipo: string): Envelope {
  const exemplo = JSON.parse(readFileSync(new URL(`contratos/eventos/${tipo}/exemplo.json`, RAIZ), "utf8")) as {
    payload: Record<string, unknown>;
  };
  return { ...exemplo, tenant_id: TENANT, payload: { ...exemplo.payload, order_id: ENCOMENDA } } as unknown as Envelope;
}

let m: Montagem | undefined;
afterEach(async () => {
  await m?.fechar();
  m = undefined;
});

function efeitoDe(montagem: Montagem, activo = true): { efeito: ReturnType<typeof criarEfeito>; outcomes: string[] } {
  const outcomes: string[] = [];
  const efeito = criarEfeito({
    activo,
    emissao: montagem.emissao,
    reconciliar: async () => undefined,
    relatar: (o) => outcomes.push(o),
    alertar: (a) => outcomes.push(`alerta:${a}`),
  });
  return { efeito, outcomes };
}

const bd = (montagem: Montagem): ClienteSql => montagem.base.ligacao(TENANT) as unknown as ClienteSql;

describe("consumo: o efeito encaminha cada evento do pay", () => {
  it("order.created emite a referencia", async () => {
    m = await montar();
    const { efeito, outcomes } = efeitoDe(m);
    await efeito(bd(m), envelope("order.created"));
    assert.deepEqual(outcomes, ["referencia_emitida"]);
    assert.deepEqual(m.servidor.registo.map((r) => r.split(" ")[0]), ["POST", "PUT"]);
  });

  it("KAM-432: a que espera pela loja nao se cobra nem alerta, e cobra-se uma vez quando ela aceita", async () => {
    m = await montar({ confirmacaoDono: "pendente" });
    const { efeito, outcomes } = efeitoDe(m);
    await efeito(bd(m), envelope("order.created"));
    assert.deepEqual([outcomes, m.servidor.registo, m.base.recusas], [["referencia_recusada"], [], []]);
    const encomenda = m.base.estado.encomendas.get(ENCOMENDA);
    if (encomenda === undefined) throw new Error("a encomenda desapareceu");
    encomenda.confirmacao_dono = "confirmada";
    await efeito(bd(m), envelope("order.owner_confirmed"));
    await efeito(bd(m), envelope("order.owner_confirmed"));
    assert.deepEqual(outcomes, ["referencia_recusada", "referencia_emitida", "referencia_ja_emitida"]);
    assert.deepEqual(m.servidor.registo.map((r) => r.split(" ")[0]), ["POST", "PUT"]);
  });

  it("KAM-432: a cobranca que falha de vez depois da aceitacao avisa o cliente", async () => {
    m = await montar({ confirmacaoDono: "confirmada" });
    await criarNaDlq({ alertar: () => undefined })(bd(m), envelope("order.owner_confirmed"));
    assert.equal(m.base.recusas.length, 1);
    assert.match(m.base.recusas[0] ?? "", /"motivo":"falha_tecnica"/);
  });

  for (const tipo of ["order.cancelled", "order.expired"]) {
    it(`${tipo} cancela a referencia pagavel pelo DELETE`, async () => {
      m = await montar();
      const r = await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao);
      if (r.tipo !== "emitida") throw new Error("a emissao nao emitiu");
      m.servidor.registo.length = 0;
      const { efeito, outcomes } = efeitoDe(m);
      await efeito(bd(m), envelope(tipo));
      assert.deepEqual(outcomes, [tipo === "order.cancelled" ? "cobranca_cancelada" : "referencia_cancelada"]);
      assert.deepEqual(m.servidor.registo, [`DELETE /references/${r.referencia}`]);
      assert.equal(m.servidor.conta(CHAVE).referencias.has(r.referencia), false);
    });
  }

  it("order.paid: a paga pela ultima cobranca nao muda nada, e a que ainda se podia pagar anula-se (KAM-555)", async () => {
    m = await montar();
    const r = await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao);
    if (r.tipo !== "emitida") throw new Error("a emissao nao emitiu");
    const cobranca = m.base.estado.cobrancas.get(r.chargeId);
    assert.ok(cobranca !== undefined);
    m.servidor.registo.length = 0;
    const { efeito, outcomes } = efeitoDe(m);
    cobranca.estado = "paga";
    await efeito(bd(m), envelope("order.paid"));
    assert.deepEqual([outcomes, m.servidor.registo], [["paga_nao_pagavel"], []]);
    cobranca.estado = "emitida";
    await efeito(bd(m), envelope("order.paid"));
    assert.deepEqual(outcomes, ["paga_nao_pagavel", "cobranca_cancelada"]);
    assert.deepEqual(m.servidor.registo, [`DELETE /references/${r.referencia}`]);
  });

  it("um evento que o pay nao consome levanta, sem pedido", async () => {
    m = await montar();
    const { efeito } = efeitoDe(m);
    await assert.rejects(efeito(bd(m), { ...envelope("order.cancelled"), tipo: "order.delivered" }), /nao consome order\.delivered/);
    assert.deepEqual(m.servidor.registo, []);
  });

  it("sem o adaptador activo, o que chamaria o facilitador volta a fila, sem pedido", async () => {
    m = await montar();
    const { efeito } = efeitoDe(m, false);
    await assert.rejects(efeito(bd(m), envelope("order.created")), /nao esta activo/);
    assert.deepEqual(m.servidor.registo, []);
    // A referencia pagavel, emitida com o adaptador: o fecho tambem volta a fila.
    const r = await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao);
    if (r.tipo !== "emitida") throw new Error("a emissao nao emitiu");
    m.servidor.registo.length = 0;
    for (const tipo of ["order.cancelled", "order.expired"]) {
      await assert.rejects(efeito(bd(m), envelope(tipo)), /nao esta activo/);
    }
    assert.deepEqual(m.servidor.registo, []);
  });

  it("sem o adaptador activo, a conta manual emite, e a cobranca dela anula-se na mesma (KAM-318, KAM-399)", async () => {
    m = await montar({ semProxyPay: true, manual: {} });
    const { efeito, outcomes } = efeitoDe(m, false);
    await efeito(bd(m), envelope("order.created"));
    await efeito(bd(m), envelope("order.cancelled"));
    assert.deepEqual(outcomes, ["referencia_emitida_manual", "cobranca_cancelada"]);
    assert.deepEqual(m.servidor.registo, []);
  });
});

describe("consumo: a recusa definitiva avisa o cliente (KAM-343, criterio 12)", () => {
  it("sem conta, o payment.reference_failed sai na transaccao do consumo", async () => {
    m = await montar({ semProxyPay: true });
    const { efeito, outcomes } = efeitoDe(m);
    await efeito(bd(m), envelope("order.created"));
    assert.deepEqual(outcomes, ["alerta:pay_cobranca_recusada_sem_conta", "referencia_recusada"]);
    // Pela ligação do consumo, e não por uma transacção própria: a repetição do evento
    // pára no `events_consumed`, e o aviso não sai duas vezes.
    assert.deepEqual(m.base.recusas, [`consumo ${TENANT} ${ENCOMENDA} {"order_id":"${ENCOMENDA}","motivo":"sem_conta"}`]);
  });

  it("acima do tecto, tambem", async () => {
    m = await montar({ tecto: 1n });
    const { efeito } = efeitoDe(m);
    await efeito(bd(m), envelope("order.created"));
    assert.equal(m.base.recusas.length, 1);
    assert.match(m.base.recusas[0] ?? "", /"motivo":"tecto"/);
  });

  it("a encomenda emitida nao emite recusa nenhuma", async () => {
    m = await montar();
    const { efeito } = efeitoDe(m);
    await efeito(bd(m), envelope("order.created"));
    assert.deepEqual(m.base.recusas, []);
  });
});

describe("consumo: a falha tecnica na DLQ avisa o cliente (KAM-343, decisao avaria tecnica A)", () => {
  function naDlqDe(): { naDlq: ReturnType<typeof criarNaDlq>; alertas: string[] } {
    const alertas: string[] = [];
    return { naDlq: criarNaDlq({ alertar: (a) => alertas.push(a) }), alertas };
  }

  it("o order.created na DLQ emite o payment.reference_failed com falha_tecnica, na ligacao da DLQ", async () => {
    m = await montar();
    const { naDlq, alertas } = naDlqDe();
    await naDlq(bd(m), envelope("order.created"));
    // Pela ligação que o `paraDlq` lhe passa, dentro da transacção dele: nenhuma própria.
    assert.deepEqual(m.base.recusas, [`consumo ${TENANT} ${ENCOMENDA} {"order_id":"${ENCOMENDA}","motivo":"falha_tecnica"}`]);
    assert.deepEqual(alertas, ["pay_cobranca_recusada_falha_tecnica"]);
    assert.deepEqual(m.servidor.registo, [], "o aviso nao chama o facilitador");
  });

  it("com a referencia ja gravada, nao diz ao cliente que falhou", async () => {
    m = await montar();
    const r = await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao);
    if (r.tipo !== "emitida") throw new Error("a emissao nao emitiu");
    const { naDlq, alertas } = naDlqDe();
    await naDlq(bd(m), envelope("order.created"));
    assert.deepEqual(m.base.recusas, []);
    assert.deepEqual(alertas, ["pay_falha_tecnica_com_referencia"]);
  });

  for (const tipo of ["order.cancelled", "order.expired"]) {
    it(`${tipo} na DLQ nao avisa ninguem`, async () => {
      m = await montar();
      const { naDlq, alertas } = naDlqDe();
      await naDlq(bd(m), envelope(tipo));
      assert.deepEqual(m.base.recusas, []);
      assert.deepEqual(alertas, []);
    });
  }

  it("uma falha da emissao alerta e sobe, para a entrada reverter", async () => {
    const { naDlq, alertas } = naDlqDe();
    const caida: ClienteSql = { query: async () => Promise.reject(new Error("base em baixo")) };
    await assert.rejects(naDlq(caida, envelope("order.created")), /base em baixo/);
    assert.deepEqual(alertas, ["pay_aviso_de_falha_tecnica_falhou"]);
  });

  it("o SQL emite a versao que o payload valida", () => {
    assert.match(SQL_EMITIR_RECUSA, new RegExp(`'payment\\.reference_failed', ${VERSAO_DA_RECUSA}::smallint`));
  });
});

describe("consumo: as subscricoes dizem os mesmos eventos", () => {
  it("cada evento do efeito tem a linha do pay, e o pay nao subscreve mais nenhum", () => {
    const texto = readFileSync(new URL("db/subscricoes.py", RAIZ), "utf8");
    const subscritos = [...texto.matchAll(/^\s*\("pay", "([a-z_.]+)", 1, "transacao", False\),$/gm)].map((l) => l[1]);
    assert.deepEqual([...subscritos].sort(), [...EVENTOS_DO_PAY].sort());
  });
});
