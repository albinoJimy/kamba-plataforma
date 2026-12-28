/**
 * A cobrança fecha com a encomenda (KAM-297 e KAM-399): o `order.cancelled`
 * e o `order.expired`, com a forma dos contratos, contra o servidor ProxyPay
 * falso e a base falsa.
 *
 * O `order.expired` sai do processo de expiração do KAM-289; aqui usa-se o
 * evento com a forma do contrato (`contratos/eventos/order.expired/`), como o
 * bloco do ticket pede.
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { afterEach, describe, it } from "node:test";

import {
  ALERTA_CANCELADA_COM_RECEBIDO,
  ALERTA_PAGA_COM_RECEBIDO,
  CobrancaAMeio,
  type DependenciasDoFecho,
  type FechoDaEncomenda,
  cancelarReferenciaDaEncomenda,
  consumirFechoDaEncomenda,
} from "../src/cancelamento.ts";
import { VALIDADE_DA_REFERENCIA_MS, emitirReferencia } from "../src/emissao.ts";
import { mudarMeioDaEncomenda } from "../src/mudanca.ts";
import { reconciliadorNaBase, reconciliarLimpa } from "../src/reconciliacao.ts";
import { AGORA, CHAVE, ENCOMENDA, TENANT, type Montagem, montar } from "./montagem.ts";

const CONTRATOS = new URL("../../../contratos/eventos/", import.meta.url);

/** O exemplo do contrato, com a encomenda e a loja dos ensaios. */
function evento(tipo: "order.cancelled" | "order.expired" | "order.paid"): FechoDaEncomenda {
  const exemplo = JSON.parse(readFileSync(new URL(`${tipo}/exemplo.json`, CONTRATOS), "utf8")) as FechoDaEncomenda;
  return { ...exemplo, tenant_id: TENANT, payload: { ...exemplo.payload, order_id: ENCOMENDA } };
}

let m: Montagem | undefined;
afterEach(async () => {
  await m?.fechar();
  m = undefined;
});

/** O fecho com a volta da fila a sério, e o que ele alertou. */
function fecho(x: Montagem, outras: Partial<DependenciasDoFecho> = {}): DependenciasDoFecho & { alertas: string[] } {
  const alertas: string[] = [];
  const reconciliador = reconciliadorNaBase({
    lojas: async () => [TENANT],
    transaccao: x.base.transaccao,
    fila: x.rps,
    alertar: () => undefined,
  });
  return { ...x.emissao, reconciliar: reconciliarLimpa(reconciliador), alertar: (a) => alertas.push(a), alertas, ...outras };
}

/** Uma loja com a referência da encomenda emitida e pagável. */
async function comReferencia(): Promise<{ m: Montagem; referencia: string; chargeId: string }> {
  const montagem = await montar();
  const r = await emitirReferencia(montagem.base.ligacao(TENANT), TENANT, ENCOMENDA, montagem.emissao);
  assert.equal(r.tipo, "emitida");
  if (r.tipo !== "emitida") throw new Error("inalcancavel");
  montagem.servidor.registo.length = 0;
  return { m: montagem, referencia: r.referencia, chargeId: r.chargeId };
}

describe("cancelamento: a referencia pagavel cancela-se com a encomenda", () => {
  for (const tipo of ["order.cancelled", "order.expired"] as const) {
    it(`${tipo}: DELETE /references/{id}, e a referencia deixa de existir no facilitador`, async () => {
      const c = await comReferencia();
      m = c.m;
      const r = await consumirFechoDaEncomenda(m.base.ligacao(TENANT), evento(tipo), fecho(m));
      assert.deepEqual(r, { tipo: "cancelada", chargeId: c.chargeId });
      assert.equal(m.servidor.registo[0], `DELETE /references/${c.referencia}`);
      assert.equal(m.servidor.conta(CHAVE).referencias.has(c.referencia), false);
      // KAM-399: a que o cliente cancelou anula-se no ledger; a que expira, fecha-a a volta do KAM-289.
      const cancelada = tipo === "order.cancelled";
      assert.deepEqual(m.base.estado.factos.map((f) => f.tipo), ["referencia_emitida", ...(cancelada ? ["cobranca_cancelada"] : [])]);
      assert.equal(m.base.estado.cobrancas.get(c.chargeId)?.estado, cancelada ? "cancelada" : "emitida");
    });
  }

  it("o payload que o contrato recusa nao chega ao facilitador", async () => {
    const c = await comReferencia();
    m = c.m;
    const mau = { ...evento("order.expired"), payload: { order_id: ENCOMENDA } };
    await assert.rejects(consumirFechoDaEncomenda(m.base.ligacao(TENANT), mau, fecho(m)));
    assert.deepEqual(m.servidor.registo, []);
  });

  it("um tipo que nao fecha a encomenda e configuracao errada", async () => {
    const c = await comReferencia();
    m = c.m;
    const outro = { ...evento("order.cancelled"), tipo: "order.delivered" };
    await assert.rejects(consumirFechoDaEncomenda(m.base.ligacao(TENANT), outro, fecho(m)), /nao consome order\.delivered/);
    assert.deepEqual(m.servidor.registo, []);
  });
});

describe("cancelamento: so a referencia que ainda se pode pagar", () => {
  it("depois do valid_until o facilitador ja recusa: nao se pede nada", async () => {
    const c = await comReferencia();
    m = c.m;
    const depois = { ...m.emissao, agora: () => AGORA + VALIDADE_DA_REFERENCIA_MS };
    const r = await cancelarReferenciaDaEncomenda(m.base.ligacao(TENANT), TENANT, ENCOMENDA, depois);
    assert.deepEqual(r, { tipo: "nada", motivo: "vencida" });
    assert.deepEqual(m.servidor.registo, []);
  });

  for (const estado of ["paga", "expirada", "falhada"]) {
    it(`a cobranca ${estado} nao se cancela`, async () => {
      const c = await comReferencia();
      m = c.m;
      const cobranca = m.base.estado.cobrancas.get(c.chargeId);
      assert.ok(cobranca !== undefined);
      cobranca.estado = estado;
      const r = await cancelarReferenciaDaEncomenda(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao);
      assert.deepEqual(r, { tipo: "nada", motivo: "nao_pagavel" });
      assert.deepEqual(m.servidor.registo, []);
    });
  }

  it("a encomenda sem cobranca (o COM cancelou-a sem referencia, KAM-289)", async () => {
    m = await montar();
    const r = await cancelarReferenciaDaEncomenda(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao);
    assert.deepEqual(r, { tipo: "nada", motivo: "sem_cobranca" });
    assert.deepEqual(m.servidor.registo, []);
  });

  it("a cobranca a meio da emissao levanta, e a repeticao cancela-a depois do PUT", async () => {
    const c = await comReferencia();
    m = c.m;
    const cobranca = m.base.estado.cobrancas.get(c.chargeId);
    assert.ok(cobranca !== undefined);
    cobranca.estado = "iniciada";
    await assert.rejects(
      cancelarReferenciaDaEncomenda(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao),
      (erro: unknown) => erro instanceof CobrancaAMeio,
    );
    assert.deepEqual(m.servidor.registo, [], "nao se apaga o que o PUT seguinte tornava pagavel");
    cobranca.estado = "emitida";
    const r = await cancelarReferenciaDaEncomenda(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao);
    assert.equal(r.tipo, "cancelada");
  });
});

describe("cancelamento: a falha do facilitador nao bloqueia a encomenda e fica para repetir", () => {
  it("o facilitador recusa (429): levanta, nada muda na base, e a repeticao cancela", async () => {
    const c = await comReferencia();
    m = c.m;
    const antes = structuredClone([...m.base.estado.cobrancas.values()]);
    m.servidor.programar("rate_limit");
    // O consumo reverte e o BullMQ entrega outra vez. A encomenda ja esta
    // cancelada no COM, numa transaccao que nao e esta: nada aqui a bloqueia.
    await assert.rejects(consumirFechoDaEncomenda(m.base.ligacao(TENANT), evento("order.cancelled"), fecho(m)));
    assert.equal(m.servidor.conta(CHAVE).referencias.has(c.referencia), true, "ainda pagavel");
    assert.deepEqual([...m.base.estado.cobrancas.values()], antes);
    assert.deepEqual(m.base.estado.factos.map((f) => f.tipo), ["referencia_emitida"]);
    const r = await consumirFechoDaEncomenda(m.base.ligacao(TENANT), evento("order.cancelled"), fecho(m));
    assert.equal(r.tipo, "cancelada");
    assert.equal(m.servidor.conta(CHAVE).referencias.has(c.referencia), false);
  });

  it("o facilitador em baixo: levanta, e a referencia continua na base como estava", async () => {
    const c = await comReferencia();
    m = c.m;
    await m.servidor.fechar();
    await assert.rejects(consumirFechoDaEncomenda(m.base.ligacao(TENANT), evento("order.expired"), fecho(m)));
    assert.equal(m.base.estado.cobrancas.get(c.chargeId)?.estado, "emitida");
  });

  it("order.expired: uma referencia que o facilitador nao conhece e erro, e repete-se", async () => {
    const c = await comReferencia();
    m = c.m;
    m.servidor.conta(CHAVE).referencias.delete(c.referencia);
    await assert.rejects(consumirFechoDaEncomenda(m.base.ligacao(TENANT), evento("order.expired"), fecho(m)), /404/);
  });

  it("order.cancelled: a repeticao encontra a referencia ja apagada, anula na mesma e alerta (KAM-399)", async () => {
    const c = await comReferencia();
    m = c.m;
    m.servidor.conta(CHAVE).referencias.delete(c.referencia);
    const deps = fecho(m);
    const r = await consumirFechoDaEncomenda(m.base.ligacao(TENANT), evento("order.cancelled"), deps);
    assert.equal(r.tipo, "cancelada");
    assert.equal(m.base.estado.cobrancas.get(c.chargeId)?.estado, "cancelada");
    assert.deepEqual(deps.alertas, ["pay_referencia_a_anular_nao_existe"]);
  });
});

describe("cancelamento: a cobranca que o cliente cancelou anula-se (KAM-399)", () => {
  for (const [meio, metodo] of [["transferencia", "manual"], ["numerario_loja", "cod"]] as const) {
    it(`${meio}: sem referencia, anula-se so no ledger, e o evento repetido nao faz nada`, async () => {
      m = await montar({ manual: {}, meio });
      await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao);
      const anular = async (x: Montagem) => consumirFechoDaEncomenda(x.base.ligacao(TENANT), evento("order.cancelled"), fecho(x));
      assert.equal((await anular(m)).tipo, "cancelada");
      assert.deepEqual([...m.base.estado.cobrancas.values()].map((c) => [c.metodo, c.estado]), [[metodo, "cancelada"]]);
      assert.deepEqual(m.servidor.registo, []);
      assert.deepEqual(await anular(m), { tipo: "nada", motivo: "nao_pagavel" });
      assert.equal(m.base.estado.factos.filter((f) => f.tipo === "cobranca_cancelada").length, 1);
    });
  }

  it("de que a loja ja recebeu uma parte: nao se anula, e alguem e avisado", async () => {
    m = await montar({ manual: {}, meio: "transferencia" });
    await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao);
    const [cobranca] = [...m.base.estado.cobrancas.values()];
    assert.ok(cobranca !== undefined);
    m.base.comRecebido.add(cobranca.id);
    const deps = fecho(m);
    const r = await consumirFechoDaEncomenda(m.base.ligacao(TENANT), evento("order.cancelled"), deps);
    assert.deepEqual(r, { tipo: "nada", motivo: "com_recebido" });
    assert.equal(cobranca.estado, "emitida");
    assert.deepEqual(deps.alertas, [ALERTA_CANCELADA_COM_RECEBIDO]);
  });

  it("depois do prazo quem a fecha e a expiracao", async () => {
    const c = await comReferencia();
    m = c.m;
    const depois = fecho(m, { agora: () => AGORA + VALIDADE_DA_REFERENCIA_MS });
    const r = await consumirFechoDaEncomenda(m.base.ligacao(TENANT), evento("order.cancelled"), depois);
    assert.deepEqual(r, { tipo: "nada", motivo: "vencida" });
    assert.deepEqual(m.servidor.registo, []);
  });

  it("a meio da emissao levanta: o PUT seguinte tornava-a pagavel", async () => {
    const c = await comReferencia();
    m = c.m;
    const cobranca = m.base.estado.cobrancas.get(c.chargeId);
    assert.ok(cobranca !== undefined);
    cobranca.estado = "iniciada";
    await assert.rejects(
      consumirFechoDaEncomenda(m.base.ligacao(TENANT), evento("order.cancelled"), fecho(m)),
      (erro: unknown) => erro instanceof CobrancaAMeio,
    );
    assert.deepEqual(m.servidor.registo, []);
  });

  it("o cliente pagou antes do DELETE: a volta da fila le o pagamento, e a cobranca fica paga", async () => {
    const c = await comReferencia();
    m = c.m;
    const cobranca = m.base.estado.cobrancas.get(c.chargeId);
    assert.ok(cobranca !== undefined);
    const deps = fecho(m, { reconciliar: async () => void (cobranca.estado = "paga") });
    await consumirFechoDaEncomenda(m.base.ligacao(TENANT), evento("order.cancelled"), deps);
    assert.equal(cobranca.estado, "paga");
    assert.equal(m.base.estado.factos.some((f) => f.tipo === "cobranca_cancelada"), false);
  });
});

describe("cancelamento: a encomenda paga pela referencia antiga nao se cobra outra vez (KAM-555)", () => {
  /** O cliente mudou de meio: a primeira ficou `cancelada`, e a segunda esta por pagar. */
  async function comMudanca(para: "transferencia" | "multicaixa_express"): Promise<{ x: Montagem; antiga: string; nova: string }> {
    const x = await montar({ manual: {}, meio: para === "transferencia" ? "multicaixa_express" : "transferencia" });
    await emitirReferencia(x.base.ligacao(TENANT), TENANT, ENCOMENDA, x.emissao);
    const encomenda = x.base.estado.encomendas.get(ENCOMENDA);
    assert.ok(encomenda !== undefined);
    encomenda.meio_pagamento = para;
    encomenda.estado = "aguarda_pagamento";
    assert.equal((await mudarMeioDaEncomenda(TENANT, ENCOMENDA, fecho(x))).tipo, "mudada");
    const [antiga, nova] = [...x.base.estado.cobrancas.values()];
    assert.ok(antiga !== undefined && nova !== undefined);
    assert.deepEqual([antiga.estado, nova.estado], ["cancelada", "emitida"]);
    // O pagamento da antiga: a cobranca dela e a encomenda ficam pagas.
    antiga.estado = "paga";
    encomenda.estado = "paga";
    x.servidor.registo.length = 0;
    return { x, antiga: antiga.id, nova: nova.id };
  }

  for (const para of ["transferencia", "multicaixa_express"] as const) {
    it(`a do meio novo (${para}) anula-se, a paga fica, e o evento repetido nao faz nada`, async () => {
      const c = await comMudanca(para);
      m = c.x;
      const deps = fecho(m);
      const r = await consumirFechoDaEncomenda(m.base.ligacao(TENANT), evento("order.paid"), deps);
      assert.deepEqual(r, { tipo: "cancelada", chargeId: c.nova });
      assert.equal(m.base.estado.cobrancas.get(c.nova)?.estado, "cancelada");
      assert.equal(m.base.estado.cobrancas.get(c.antiga)?.estado, "paga");
      assert.equal(m.servidor.conta(CHAVE).referencias.size, 0, "nenhuma referencia se pode pagar");
      assert.deepEqual(deps.alertas, []);
      assert.deepEqual(await consumirFechoDaEncomenda(m.base.ligacao(TENANT), evento("order.paid"), deps), { tipo: "nada", motivo: "nao_pagavel" });
    });
  }

  it("a nova de que a loja ja recebeu uma parte nao se anula, e o alerta diz porque", async () => {
    const c = await comMudanca("transferencia");
    m = c.x;
    m.base.comRecebido.add(c.nova);
    const deps = fecho(m);
    assert.deepEqual(await consumirFechoDaEncomenda(m.base.ligacao(TENANT), evento("order.paid"), deps), { tipo: "nada", motivo: "com_recebido" });
    assert.deepEqual(deps.alertas, [ALERTA_PAGA_COM_RECEBIDO]);
  });

  it("a nova que o cliente ja disse ter pago fica para a loja responder", async () => {
    const c = await comMudanca("transferencia");
    m = c.x;
    const nova = m.base.estado.cobrancas.get(c.nova);
    assert.ok(nova);
    nova.estado = "pendente_confirmacao";
    const deps = fecho(m);
    assert.deepEqual(await consumirFechoDaEncomenda(m.base.ligacao(TENANT), evento("order.paid"), deps), { tipo: "nada", motivo: "nao_pagavel" });
    assert.equal(m.base.estado.cobrancas.get(c.nova)?.estado, "pendente_confirmacao");
    assert.deepEqual(deps.alertas, []);
  });
});
