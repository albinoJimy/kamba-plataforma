/**
 * A referência de uma encomenda (KAM-278, decisão 1A do KAM-277): a ordem das
 * chamadas, as retomas e as três recusas definitivas, contra o servidor ProxyPay
 * falso e a base falsa.
 */

import assert from "node:assert/strict";
import { afterEach, describe, it } from "node:test";

import { VALIDADE_DA_REFERENCIA_MS, emitirReferencia } from "../src/emissao.ts";
import { AGORA, CHAVE, CONTA, CONTA_MANUAL, ENCOMENDA, TENANT, type Montagem, montar } from "./montagem.ts";

let m: Montagem | undefined;
afterEach(async () => {
  await m?.fechar();
  m = undefined;
});

describe("emissao: a ordem das chamadas", () => {
  it("POST, cobranca com o numero, PUT, e o facto na transaccao do consumo", async () => {
    m = await montar();
    const r = await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao);
    assert.equal(r.tipo, "emitida");
    assert.deepEqual(m.servidor.registo, ["POST /reference_ids", `PUT /references/${r.tipo === "emitida" ? r.referencia : ""}`]);
    const [cobranca] = [...m.base.estado.cobrancas.values()];
    assert.ok(cobranca !== undefined);
    assert.equal(cobranca.estado, "emitida");
    assert.equal(cobranca.amount_minor, 150_000n);
    assert.equal(Date.parse(cobranca.valid_until) - AGORA, VALIDADE_DA_REFERENCIA_MS, "24 h (9A)");
    // O PUT leva o chargeId nos custom_fields e o valor em decimal2.
    const ref = m.servidor.conta(CHAVE).referencias.get(cobranca.referencia ?? "");
    assert.deepEqual(ref?.custom_fields, { charge: cobranca.id });
    assert.equal(ref?.amount, "1500.00");
    assert.deepEqual(m.base.eventos, ["payment.reference_issued"]);
    assert.equal(m.base.estado.factos[0]?.authn, "sistema");
  });

  it("o mesmo order.created outra vez nao pede outra referencia", async () => {
    m = await montar();
    await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao);
    const r = await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao);
    assert.equal(r.tipo, "ja_emitida");
    assert.equal(m.servidor.registo.filter((p) => p.startsWith("POST")).length, 1);
    assert.equal(m.base.estado.cobrancas.size, 1);
  });

  it("PUT perdido: a repeticao faz o MESMO PUT sobre a cobranca gravada, sem POST novo", async () => {
    m = await montar();
    m.servidor.programar("resposta_perdida");
    await assert.rejects(emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao));
    const [gravada] = [...m.base.estado.cobrancas.values()];
    assert.ok(gravada !== undefined, "a cobranca ficou confirmada antes do PUT");
    assert.equal(gravada.estado, "iniciada");
    const r = await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao);
    assert.equal(r.tipo, "emitida");
    assert.equal(r.tipo === "emitida" ? r.referencia : "", gravada.referencia);
    assert.equal(m.servidor.registo.filter((p) => p.startsWith("POST")).length, 1);
    assert.equal(m.servidor.criacoes, 1, "uma so referencia pagavel");
    assert.deepEqual(m.base.eventos, ["payment.reference_issued"]);
  });

  it("o facilitador em baixo: nada fica na base, e a repeticao pede o numero de novo", async () => {
    m = await montar();
    await m.servidor.fechar();
    await assert.rejects(emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao));
    assert.equal(m.base.estado.cobrancas.size, 0);
  });
});

describe("emissao: o numero que colide com outra cobranca da conta", () => {
  it("o INSERT nao entra, levanta antes do PUT, e a repeticao pede outro numero", async () => {
    m = await montar();
    // Outra cobranca da mesma conta ja tem o numero que o facilitador vai dar a seguir.
    m.base.estado.cobrancas.set("outra", {
      id: "outra", tenant_id: TENANT, order_id: "outra-encomenda", account_id: CONTA, provider: "proxypay_rps",
      referencia: "100000001", amount_minor: 1n, valid_until: new Date(AGORA).toISOString(), estado: "emitida",
    });
    await assert.rejects(emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao), /colide/);
    assert.deepEqual(m.servidor.registo, ["POST /reference_ids"], "sem PUT: o numero nunca ficou pagavel");
    const r = await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao);
    assert.equal(r.tipo === "emitida" ? r.referencia : "", "100000002");
  });
});

describe("emissao: as tres recusas definitivas nao pedem numero", () => {
  it("a encomenda que espera pelo dono (8A)", async () => {
    m = await montar({ confirmacaoDono: "pendente" });
    const r = await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao);
    assert.deepEqual(r, { tipo: "recusada", motivo: "confirmacao_dono" });
    assert.deepEqual(m.servidor.registo, []);
  });

  it("sem nivel de confianca, ou acima do tecto (0065): antes do POST", async () => {
    m = await montar({ tecto: null });
    assert.deepEqual(await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao), { tipo: "recusada", motivo: "tecto" });
    await m.fechar();
    m = await montar({ tecto: 149_999n });
    assert.deepEqual(await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao), { tipo: "recusada", motivo: "tecto" });
    assert.deepEqual(m.servidor.registo, []);
  });

  it("sem conta que possa cobrar", async () => {
    m = await montar({ estadoDaConta: "credenciais_recebidas" });
    assert.deepEqual(await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao), { tipo: "recusada", motivo: "sem_conta" });
    assert.deepEqual(m.servidor.registo, []);
  });
});

describe("emissao: a barreira com o cancelamento por prazo (KAM-289, 2A)", () => {
  it("a encomenda ja cancelada pelo COM: recusa, sem pedir numero", async () => {
    m = await montar();
    const encomenda = m.base.estado.encomendas.get(ENCOMENDA);
    assert.ok(encomenda !== undefined);
    encomenda.estado = "cancelada";
    const r = await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao);
    assert.deepEqual(r, { tipo: "recusada", motivo: "encomenda_fechada" });
    assert.deepEqual(m.servidor.registo, []);
  });

  it("cancelada entre a leitura e o INSERT: a cobranca nao entra, nao ha PUT, e a recusa e definitiva", async () => {
    m = await montar();
    const base = m.base;
    let n = 0;
    // A terceira transaccao da emissao (ler, `porCobranca`, `reservar`) e a do
    // INSERT, depois do POST: o COM cancelou a encomenda antes de ela tomar a tranca.
    const transaccao: typeof base.transaccao = async (tenant, trabalho) => {
      n += 1;
      if (n === 3) {
        const encomenda = base.estado.encomendas.get(ENCOMENDA);
        if (encomenda !== undefined) encomenda.estado = "cancelada";
      }
      return base.transaccao(tenant, trabalho);
    };
    const r = await emitirReferencia(base.ligacao(TENANT), TENANT, ENCOMENDA, { ...m.emissao, transaccao });
    assert.deepEqual(r, { tipo: "recusada", motivo: "encomenda_fechada" });
    assert.deepEqual(m.servidor.registo, ["POST /reference_ids"], "o numero pedido nunca ficou pagavel");
    assert.equal(base.estado.cobrancas.size, 0);
    assert.deepEqual(base.eventos, []);
  });

  it("a tranca da encomenda vem antes do INSERT, na mesma transaccao", async () => {
    m = await montar();
    await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao);
    const consultas = m.base.consultas;
    const tranca = consultas.indexOf("SQL_TRANCAR_COBRANCA_DA_ENCOMENDA");
    assert.ok(tranca >= 0);
    assert.equal(consultas[tranca + 1], "SQL_INSERIR_COBRANCA");
    assert.deepEqual(m.base.trancas, [ENCOMENDA]);
  });
});

describe("emissao: a conta manual (KAM-318)", () => {
  it("sem facilitador e com conta manual: cobranca sem referencia, metodo manual, e o facto na transaccao do consumo", async () => {
    m = await montar({ semProxyPay: true, manual: {} });
    const r = await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao);
    assert.equal(r.tipo, "emitida_manual");
    assert.deepEqual(m.servidor.registo, [], "nada vai ao facilitador");
    const [cobranca] = [...m.base.estado.cobrancas.values()];
    assert.ok(cobranca !== undefined);
    assert.equal(cobranca.provider, "manual");
    assert.equal(cobranca.account_id, CONTA_MANUAL);
    assert.equal(cobranca.referencia, null);
    assert.equal(cobranca.estado, "emitida");
    assert.deepEqual(m.base.eventos, ["payment.reference_issued"]);
    assert.equal(m.base.estado.factos[0]?.authn, "sistema");
    // A tranca antes do INSERT, como na referencia (KAM-289).
    const tranca = m.base.consultas.indexOf("SQL_TRANCAR_COBRANCA_DA_ENCOMENDA");
    assert.equal(m.base.consultas[tranca + 1], "SQL_INSERIR_COBRANCA");
  });

  it("KAM-595: a conta vazia de uma loja nova nao cobra uma transferencia, que ninguem saberia pagar", async () => {
    m = await montar({ semProxyPay: true, manual: { vazia: true } });
    assert.deepEqual(await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao), { tipo: "recusada", motivo: "sem_conta" });
    assert.equal(m.base.estado.cobrancas.size, 0);
    assert.deepEqual(m.base.eventos, []);
  });

  it("o mesmo order.created outra vez: ja_emitida, sem segunda cobranca", async () => {
    m = await montar({ semProxyPay: true, manual: {} });
    await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao);
    const r = await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao);
    assert.equal(r.tipo, "ja_emitida");
    assert.equal(m.base.estado.cobrancas.size, 1);
    assert.deepEqual(m.base.eventos, ["payment.reference_issued"]);
  });

  it("cobranca gravada e facto perdido: a repeticao escreve so o facto, sobre a mesma cobranca", async () => {
    m = await montar({ semProxyPay: true, manual: {} });
    const consumo = m.base.ligacao(TENANT);
    const perdido = { query: async () => Promise.reject(new Error("consumo perdido")) };
    await assert.rejects(emitirReferencia(perdido, TENANT, ENCOMENDA, m.emissao), /consumo perdido/);
    const [gravada] = [...m.base.estado.cobrancas.values()];
    assert.equal(gravada?.estado, "iniciada");
    const r = await emitirReferencia(consumo, TENANT, ENCOMENDA, m.emissao);
    assert.deepEqual(r, { tipo: "emitida_manual", chargeId: gravada?.id });
    assert.equal(m.base.estado.cobrancas.size, 1);
  });

  it("acima do manual_max_minor, ou sem ele: REJECTED e a recusa tecto, sem cobranca", async () => {
    m = await montar({ semProxyPay: true, manual: { max: 149_999n } });
    assert.deepEqual(await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao), { tipo: "recusada", motivo: "tecto" });
    await m.fechar();
    m = await montar({ semProxyPay: true, manual: { max: null } });
    assert.deepEqual(await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao), { tipo: "recusada", motivo: "tecto" });
    assert.equal(m.base.estado.cobrancas.size, 0);
  });

  it("no limite exacto aceita; acima do tecto de confianca recusa", async () => {
    m = await montar({ semProxyPay: true, manual: { max: 150_000n } });
    assert.equal((await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao)).tipo, "emitida_manual");
    await m.fechar();
    m = await montar({ semProxyPay: true, manual: {}, tecto: 149_999n });
    assert.deepEqual(await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao), { tipo: "recusada", motivo: "tecto" });
    assert.equal(m.base.estado.cobrancas.size, 0);
  });

  it("com as duas contas, ganha o facilitador", async () => {
    m = await montar({ manual: {} });
    const r = await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao);
    assert.equal(r.tipo, "emitida");
    assert.equal([...m.base.estado.cobrancas.values()][0]?.provider, "proxypay_rps");
  });

  it("conta manual que nao pode cobrar: sem_conta", async () => {
    m = await montar({ semProxyPay: true, manual: { estado: "suspenso" } });
    assert.deepEqual(await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao), { tipo: "recusada", motivo: "sem_conta" });
  });

  it("conta do facilitador suspensa: a manual nao a contorna (achado 5)", async () => {
    m = await montar({ estadoDaConta: "suspenso", manual: {} });
    assert.deepEqual(await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao), { tipo: "recusada", motivo: "sem_conta" });
    assert.equal(m.base.estado.cobrancas.size, 0);
    // O controlo: revogada (a relacao acabou), a manual cobra. A primeira
    // montagem fecha-se aqui: o `afterEach` so fecha a ultima.
    await m.fechar();
    m = await montar({ estadoDaConta: "revogado", manual: {} });
    const r = await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao);
    assert.equal(r.tipo, "emitida_manual");
  });

  it("a encomenda ja cancelada: encomenda_fechada, e nada se grava", async () => {
    m = await montar({ semProxyPay: true, manual: {} });
    const encomenda = m.base.estado.encomendas.get(ENCOMENDA);
    assert.ok(encomenda !== undefined);
    encomenda.estado = "cancelada";
    assert.deepEqual(await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao), {
      tipo: "recusada",
      motivo: "encomenda_fechada",
    });
    assert.equal(m.base.estado.cobrancas.size, 0);
  });
});

describe("emissao: o prazo que a loja deu (KAM-398)", () => {
  const HORA = 3_600_000;
  for (const [nome, opcoes, espera] of [
    ["os 30 minutos da loja", { prazo: 30 }, HORA / 2],
    ["sem prazo na encomenda, as 24 h de sempre", {}, 24 * HORA],
    ["72 h com a cobranca a nascer um minuto depois: nunca alem das 72 h da criacao", { prazo: 4320, criadaEm: AGORA - 60_000 }, 72 * HORA - 60_000],
    ["o prazo curto conta da cobranca, e nao encurta por ela sair tarde", { prazo: 30, criadaEm: AGORA - 20 * 60_000 }, HORA / 2],
  ] as const) {
    for (const [conta, com] of [["referencia", {}], ["manual", { semProxyPay: true, manual: {} }]] as const) {
      it(`${nome} (${conta})`, async () => {
        m = await montar({ ...opcoes, ...com });
        await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao);
        const [cobranca] = [...m.base.estado.cobrancas.values()];
        assert.equal(Date.parse(cobranca?.valid_until ?? "") - AGORA, espera);
      });
    }
  }
});
