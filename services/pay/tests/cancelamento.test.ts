/**
 * A referência pagável cancela-se com a encomenda (KAM-297): o `order.cancelled`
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
  CobrancaAMeio,
  type FechoDaEncomenda,
  cancelarReferenciaDaEncomenda,
  consumirFechoDaEncomenda,
} from "../src/cancelamento.ts";
import { VALIDADE_DA_REFERENCIA_MS, emitirReferencia } from "../src/emissao.ts";
import { AGORA, CHAVE, ENCOMENDA, TENANT, type Montagem, montar } from "./montagem.ts";

const CONTRATOS = new URL("../../../contratos/eventos/", import.meta.url);

/** O exemplo do contrato, com a encomenda e a loja dos ensaios. */
function evento(tipo: "order.cancelled" | "order.expired"): FechoDaEncomenda {
  const exemplo = JSON.parse(readFileSync(new URL(`${tipo}/exemplo.json`, CONTRATOS), "utf8")) as FechoDaEncomenda;
  return { ...exemplo, tenant_id: TENANT, payload: { ...exemplo.payload, order_id: ENCOMENDA } };
}

let m: Montagem | undefined;
afterEach(async () => {
  await m?.fechar();
  m = undefined;
});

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
      const r = await consumirFechoDaEncomenda(m.base.ligacao(TENANT), evento(tipo), m.emissao);
      assert.deepEqual(r, { tipo: "cancelada", chargeId: c.chargeId });
      assert.deepEqual(m.servidor.registo, [`DELETE /references/${c.referencia}`]);
      assert.equal(m.servidor.conta(CHAVE).referencias.has(c.referencia), false);
      // Nada se escreve na base: o ledger nao tem facto de cancelamento.
      assert.deepEqual(m.base.estado.factos.map((f) => f.tipo), ["referencia_emitida"]);
      assert.equal(m.base.estado.cobrancas.get(c.chargeId)?.estado, "emitida");
    });
  }

  it("o payload que o contrato recusa nao chega ao facilitador", async () => {
    const c = await comReferencia();
    m = c.m;
    const mau = { ...evento("order.expired"), payload: { order_id: ENCOMENDA } };
    await assert.rejects(consumirFechoDaEncomenda(m.base.ligacao(TENANT), mau, m.emissao));
    assert.deepEqual(m.servidor.registo, []);
  });

  it("um tipo que nao fecha a encomenda e configuracao errada", async () => {
    const c = await comReferencia();
    m = c.m;
    const outro = { ...evento("order.cancelled"), tipo: "order.paid" };
    await assert.rejects(consumirFechoDaEncomenda(m.base.ligacao(TENANT), outro, m.emissao), /nao consome order\.paid/);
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
    await assert.rejects(consumirFechoDaEncomenda(m.base.ligacao(TENANT), evento("order.cancelled"), m.emissao));
    assert.equal(m.servidor.conta(CHAVE).referencias.has(c.referencia), true, "ainda pagavel");
    assert.deepEqual([...m.base.estado.cobrancas.values()], antes);
    assert.deepEqual(m.base.estado.factos.map((f) => f.tipo), ["referencia_emitida"]);
    const r = await consumirFechoDaEncomenda(m.base.ligacao(TENANT), evento("order.cancelled"), m.emissao);
    assert.equal(r.tipo, "cancelada");
    assert.equal(m.servidor.conta(CHAVE).referencias.has(c.referencia), false);
  });

  it("o facilitador em baixo: levanta, e a referencia continua na base como estava", async () => {
    const c = await comReferencia();
    m = c.m;
    await m.servidor.fechar();
    await assert.rejects(consumirFechoDaEncomenda(m.base.ligacao(TENANT), evento("order.expired"), m.emissao));
    assert.equal(m.base.estado.cobrancas.get(c.chargeId)?.estado, "emitida");
  });

  it("a regra do 404 nao mudou: uma referencia que o facilitador nao conhece e erro, e repete-se", async () => {
    const c = await comReferencia();
    m = c.m;
    m.servidor.conta(CHAVE).referencias.delete(c.referencia);
    await assert.rejects(consumirFechoDaEncomenda(m.base.ligacao(TENANT), evento("order.cancelled"), m.emissao), /404/);
  });
});
