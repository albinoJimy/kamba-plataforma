/**
 * O meio de pagamento escolhido e a mudança dele (KAM-400), contra o servidor ProxyPay
 * falso e a base falsa. O índice que recusa duas cobranças activas é da base real, e
 * mede-o `db/tests_pagamentos/test_servico_pay.py`.
 */

import assert from "node:assert/strict";
import { afterEach, describe, it } from "node:test";

import { VALIDADE_DA_REFERENCIA_MS, emitirReferencia } from "../src/emissao.ts";
import { anularCobrancaDaEncomenda } from "../src/cancelamento.ts";
import { type DependenciasDaMudanca, PRAZO_MINIMO_DEPOIS_DE_MUDAR_MS, mudarMeioDaEncomenda } from "../src/mudanca.ts";
import { reconciliadorNaBase, reconciliarLimpa } from "../src/reconciliacao.ts";
import { AGORA, CHAVE, CONTA_MANUAL, ENCOMENDA, TENANT, type Montagem, montar } from "./montagem.ts";

let m: Montagem | undefined;
afterEach(async () => {
  await m?.fechar();
  m = undefined;
});

const emitir = (x: Montagem) => emitirReferencia(x.base.ligacao(TENANT), TENANT, ENCOMENDA, x.emissao);
const cobrancas = (x: Montagem) => [...x.base.estado.cobrancas.values()];
const activas = (x: Montagem) => cobrancas(x).filter((c) => ["iniciada", "emitida"].includes(c.estado));

function escolher(x: Montagem, meio: string, estado = "aguarda_pagamento"): void {
  const encomenda = x.base.estado.encomendas.get(ENCOMENDA);
  assert.ok(encomenda !== undefined);
  encomenda.meio_pagamento = meio;
  encomenda.estado = estado;
}

function deps(x: Montagem, outras: Partial<DependenciasDaMudanca> = {}): DependenciasDaMudanca & { alertas: string[] } {
  const alertas: string[] = [];
  const reconciliador = reconciliadorNaBase({
    lojas: async () => [TENANT],
    transaccao: x.base.transaccao,
    fila: x.rps,
    alertar: () => undefined,
  });
  return { ...x.emissao, reconciliar: reconciliarLimpa(reconciliador), alertar: (a) => alertas.push(a), alertas, ...outras };
}

describe("emissao: cobra-se pelo meio que o cliente escolheu", () => {
  for (const [meio, metodo] of [["transferencia", "manual"], ["numerario_loja", "cod"], ["numerario_entrega", "cod"]] as const) {
    it(`${meio} com as duas contas: a manual, metodo ${metodo}, sem pedido ao facilitador`, async () => {
      m = await montar({ manual: {}, meio });
      assert.equal((await emitir(m)).tipo, "emitida_manual");
      const [c] = cobrancas(m);
      assert.deepEqual([c?.account_id, c?.metodo, c?.referencia, c?.tentativa], [CONTA_MANUAL, metodo, null, 1]);
      assert.deepEqual(m.servidor.registo, []);
    });
  }

  it("multicaixa_express com as duas contas: a do facilitador", async () => {
    m = await montar({ manual: {}, meio: "multicaixa_express" });
    assert.equal((await emitir(m)).tipo, "emitida");
    assert.equal(cobrancas(m)[0]?.metodo, "referencia");
  });

  it("o meio sem a conta dele e recusa, e nunca o outro meio", async () => {
    m = await montar({ meio: "transferencia" });
    assert.deepEqual(await emitir(m), { tipo: "recusada", motivo: "sem_conta" });
    await m.fechar();
    m = await montar({ semProxyPay: true, manual: {}, meio: "multicaixa_express" });
    assert.deepEqual(await emitir(m), { tipo: "recusada", motivo: "sem_conta" });
    assert.equal(cobrancas(m).length, 0);
  });

  it("KAM-595: a conta manual vazia serve para o dinheiro, e nao para a transferencia", async () => {
    m = await montar({ manual: { vazia: true }, meio: "transferencia" });
    assert.deepEqual(await emitir(m), { tipo: "recusada", motivo: "sem_conta" });
    await m.fechar();
    m = await montar({ manual: { vazia: true }, meio: "numerario_loja" });
    assert.equal((await emitir(m)).tipo, "emitida_manual");
    await m.fechar();
    m = await montar({ manual: { vazia: true }, meio: "multicaixa_express" });
    await emitir(m);
    escolher(m, "transferencia");
    assert.notEqual((await mudarMeioDaEncomenda(TENANT, ENCOMENDA, deps(m))).tipo, "mudada");
    assert.deepEqual(cobrancas(m).map((c) => c.estado), ["emitida"], "a referencia continua de pe");
  });

  it("a conta do facilitador suspensa trava tambem os meios da manual", async () => {
    m = await montar({ estadoDaConta: "suspenso", manual: {}, meio: "numerario_loja" });
    assert.deepEqual(await emitir(m), { tipo: "recusada", motivo: "sem_conta" });
  });

  it("um meio que o servico nao conhece levanta", async () => {
    m = await montar({ manual: {}, meio: "cheque" });
    await assert.rejects(emitir(m), /desconhecido/);
  });
});

describe("mudanca: anula a primeira e emite a segunda, com uma so activa", () => {
  it("da referencia para a transferencia: DELETE, cancelada, e a tentativa 2 com o mesmo prazo", async () => {
    m = await montar({ manual: {}, meio: "multicaixa_express" });
    const r = await emitir(m);
    if (r.tipo !== "emitida") throw new Error("nao emitiu");
    m.servidor.registo.length = 0;
    escolher(m, "transferencia");
    // Uma hora depois: o prazo novo e o da primeira, e nao mais 24 h.
    const mudada = await mudarMeioDaEncomenda(TENANT, ENCOMENDA, deps(m, { agora: () => AGORA + 3_600_000 }));
    assert.equal(mudada.tipo, "mudada");
    assert.equal(m.servidor.registo[0], `DELETE /references/${r.referencia}`);
    assert.equal(m.servidor.conta(CHAVE).referencias.size, 0, "a antiga deixou de se poder pagar");
    const [antiga, nova] = cobrancas(m);
    assert.deepEqual([antiga?.estado, nova?.estado, nova?.metodo, nova?.tentativa], ["cancelada", "emitida", "manual", 2]);
    assert.equal(Date.parse(nova?.valid_until ?? ""), AGORA + VALIDADE_DA_REFERENCIA_MS);
    assert.equal(activas(m).length, 1);
    assert.deepEqual(m.base.eventos, ["payment.reference_issued", "payment.reference_issued"]);
  });

  it("da transferencia para o express: nada a apagar, e uma referencia nova", async () => {
    m = await montar({ manual: {}, meio: "transferencia" });
    await emitir(m);
    escolher(m, "multicaixa_express");
    assert.equal((await mudarMeioDaEncomenda(TENANT, ENCOMENDA, deps(m))).tipo, "mudada");
    assert.deepEqual(m.servidor.registo.map((x) => x.split(" ")[0]), ["POST", "PUT"]);
    assert.deepEqual(cobrancas(m).map((c) => [c.estado, c.metodo]), [["cancelada", "manual"], ["emitida", "referencia"]]);
  });

  it("com uma parte ja recebida pela loja nao se anula, nem se ela chega a meio (KAM-403)", async () => {
    m = await montar({ manual: {}, meio: "transferencia" });
    await emitir(m);
    const [cobranca] = cobrancas(m);
    assert.ok(cobranca !== undefined);
    escolher(m, "numerario_loja");
    // A meio: a primeira pergunta diz que nao, e a da transaccao que anula diz que sim.
    const { comRecebido } = m.base;
    const perguntas = [false, true];
    const has = comRecebido.has.bind(comRecebido);
    comRecebido.has = () => perguntas.shift() ?? true;
    await assert.rejects(mudarMeioDaEncomenda(TENANT, ENCOMENDA, deps(m)), /uma parte/);
    assert.deepEqual(cobrancas(m).map((c) => c.estado), ["emitida"]);
    comRecebido.has = has;
    comRecebido.add(cobranca.id);
    assert.deepEqual(await mudarMeioDaEncomenda(TENANT, ENCOMENDA, deps(m)), { tipo: "nada", motivo: "nao_mudavel" });
    assert.deepEqual(cobrancas(m).map((c) => c.estado), ["emitida"]);
  });

  it("o mesmo evento outra vez nao muda nada, e o mesmo meio tambem nao", async () => {
    m = await montar({ manual: {}, meio: "transferencia" });
    await emitir(m);
    assert.deepEqual(await mudarMeioDaEncomenda(TENANT, ENCOMENDA, deps(m)), { tipo: "nada", motivo: "mesmo_meio" });
    escolher(m, "numerario_loja");
    await mudarMeioDaEncomenda(TENANT, ENCOMENDA, deps(m));
    assert.deepEqual(await mudarMeioDaEncomenda(TENANT, ENCOMENDA, deps(m)), { tipo: "nada", motivo: "mesmo_meio" });
    assert.equal(cobrancas(m).length, 2);
  });

  it("vai e volta: a terceira tentativa, e uma so activa", async () => {
    m = await montar({ manual: {}, meio: "transferencia" });
    await emitir(m);
    for (const meio of ["multicaixa_express", "transferencia"]) {
      escolher(m, meio);
      await mudarMeioDaEncomenda(TENANT, ENCOMENDA, deps(m));
    }
    assert.deepEqual(cobrancas(m).map((c) => c.estado), ["cancelada", "cancelada", "emitida"]);
    assert.equal(cobrancas(m)[2]?.tentativa, 3);
  });

  it("a mudanca que chega antes do order.created emite logo no meio novo, e o order.created nao emite segunda", async () => {
    m = await montar({ manual: {}, meio: "transferencia" });
    assert.equal((await mudarMeioDaEncomenda(TENANT, ENCOMENDA, deps(m))).tipo, "mudada");
    assert.equal((await emitir(m)).tipo, "ja_emitida");
    assert.equal(cobrancas(m).length, 1);
  });

  it("perto do prazo antigo, a nova ainda da tempo de pagar", async () => {
    m = await montar({ manual: {}, meio: "transferencia" });
    await emitir(m);
    escolher(m, "numerario_loja");
    const quase = AGORA + VALIDADE_DA_REFERENCIA_MS - 1_000;
    await mudarMeioDaEncomenda(TENANT, ENCOMENDA, deps(m, { agora: () => quase }));
    assert.equal(Date.parse(cobrancas(m)[1]?.valid_until ?? ""), quase + PRAZO_MINIMO_DEPOIS_DE_MUDAR_MS);
  });

  it("mudar outra e outra vez nao estica o prazo sem fim: o tecto conta-se da primeira cobranca", async () => {
    m = await montar({ manual: {}, meio: "transferencia" });
    await emitir(m);
    const primeira = AGORA + VALIDADE_DA_REFERENCIA_MS;
    for (const [meio, instante] of [["numerario_loja", primeira - 1_000], ["transferencia", primeira + 600_000]] as const) {
      escolher(m, meio);
      assert.equal((await mudarMeioDaEncomenda(TENANT, ENCOMENDA, deps(m, { agora: () => instante }))).tipo, "mudada");
    }
    assert.equal(Date.parse(cobrancas(m)[2]?.valid_until ?? ""), primeira + PRAZO_MINIMO_DEPOIS_DE_MUDAR_MS);
  });

  for (const [nome, prazo, ate] of [
    ["um prazo maior no meio novo vale, a contar da criacao", 2880, 2880],
    ["um prazo menor nao encurta o que o cliente ja tinha", 60, 1440],
    ["e nunca alem das 72 h da criacao", 4320, 4320],
  ] as const) {
    it(`mudar de meio com outro prazo: ${nome} (KAM-398)`, async () => {
      m = await montar({ manual: {}, meio: "transferencia" });
      await emitir(m);
      escolher(m, "numerario_loja");
      const encomenda = m.base.estado.encomendas.get(ENCOMENDA);
      if (encomenda !== undefined) encomenda.prazo_reserva_min = prazo;
      await mudarMeioDaEncomenda(TENANT, ENCOMENDA, deps(m, { agora: () => AGORA + 3_600_000 }));
      assert.equal(Date.parse(cobrancas(m)[1]?.valid_until ?? ""), AGORA + ate * 60_000);
    });
  }

  it("a minutos das 72 h nao se anula: a nova podia ja nao nascer (KAM-398)", async () => {
    m = await montar({ manual: {}, meio: "transferencia" });
    const encomenda = m.base.estado.encomendas.get(ENCOMENDA);
    if (encomenda !== undefined) encomenda.prazo_reserva_min = 4320;
    await emitir(m);
    escolher(m, "numerario_loja");
    const quase = AGORA + 4320 * 60_000 - PRAZO_MINIMO_DEPOIS_DE_MUDAR_MS;
    const r = await mudarMeioDaEncomenda(TENANT, ENCOMENDA, deps(m, { agora: () => quase }));
    assert.deepEqual(r, { tipo: "nada", motivo: "vencida" });
    assert.deepEqual(cobrancas(m).map((c) => c.estado), ["emitida"]);
  });

  it("a volta que caiu depois de anular e so se repete passado o prazo todo nao emite", async () => {
    m = await montar({ manual: {}, meio: "transferencia" });
    await emitir(m);
    const [c] = cobrancas(m);
    if (c !== undefined) c.estado = "cancelada";
    escolher(m, "numerario_loja");
    const tarde = AGORA + VALIDADE_DA_REFERENCIA_MS + PRAZO_MINIMO_DEPOIS_DE_MUDAR_MS;
    const r = await mudarMeioDaEncomenda(TENANT, ENCOMENDA, deps(m, { agora: () => tarde }));
    assert.deepEqual(r, { tipo: "nada", motivo: "vencida" });
    assert.equal(cobrancas(m).length, 1);
  });

  it("vai e volta antes de o primeiro evento correr: a cobranca que ha serve, e nada se anula", async () => {
    m = await montar({ manual: {}, meio: "multicaixa_express" });
    await emitir(m);
    escolher(m, "transferencia");
    escolher(m, "multicaixa_express");
    for (let i = 0; i < 2; i += 1) {
      assert.deepEqual(await mudarMeioDaEncomenda(TENANT, ENCOMENDA, deps(m)), { tipo: "nada", motivo: "mesmo_meio" });
    }
    assert.deepEqual(cobrancas(m).map((c) => c.estado), ["emitida"]);
  });
});

describe("mudanca: o que nao se anula", () => {
  it("o pagamento que ja esta na fila entra no ledger antes, e a cobranca fica paga", async () => {
    m = await montar({ manual: {}, meio: "multicaixa_express" });
    const r = await emitir(m);
    if (r.tipo !== "emitida") throw new Error("nao emitiu");
    const pago = m.servidor.pagar(CHAVE, {
      id: "1", referencia: r.referencia, amount: "1500.00", datetime: new Date(AGORA).toISOString(), charge: r.chargeId,
    });
    pago["entity_id"] = "00123";
    escolher(m, "transferencia");
    assert.deepEqual(await mudarMeioDaEncomenda(TENANT, ENCOMENDA, deps(m)), { tipo: "nada", motivo: "nao_mudavel" });
    assert.deepEqual(cobrancas(m).map((c) => c.estado), ["paga"]);
  });

  it("a fila que nao se le nao deixa anular; a repeticao, com o 404 do DELETE, acaba o trabalho e alerta", async () => {
    m = await montar({ manual: {}, meio: "multicaixa_express" });
    await emitir(m);
    escolher(m, "transferencia");
    const suja = deps(m, {
      reconciliar: async () => {
        throw new Error("fila por ler");
      },
    });
    await assert.rejects(mudarMeioDaEncomenda(TENANT, ENCOMENDA, suja), /fila por ler/);
    assert.deepEqual(cobrancas(m).map((c) => c.estado), ["emitida"], "nada se anulou sem ler a fila");
    const d = deps(m);
    assert.equal((await mudarMeioDaEncomenda(TENANT, ENCOMENDA, d)).tipo, "mudada");
    assert.deepEqual(d.alertas, ["pay_referencia_a_anular_nao_existe"]);
    assert.equal(activas(m).length, 1);
  });

  it("a volta que caiu entre anular e emitir retoma na emissao", async () => {
    m = await montar({ manual: {}, meio: "transferencia" });
    await emitir(m);
    escolher(m, "multicaixa_express");
    m.servidor.programar("resposta_perdida");
    await assert.rejects(mudarMeioDaEncomenda(TENANT, ENCOMENDA, deps(m)));
    assert.deepEqual(cobrancas(m).map((c) => c.estado), ["cancelada", "iniciada"]);
    assert.equal((await mudarMeioDaEncomenda(TENANT, ENCOMENDA, deps(m))).tipo, "mudada");
    assert.deepEqual(cobrancas(m).map((c) => c.estado), ["cancelada", "emitida"]);
    assert.equal(m.servidor.criacoes, 1);
  });

  it("o meio novo que ja nao se pode cobrar deixa a cobranca que ha", async () => {
    m = await montar({ meio: "multicaixa_express" });
    await emitir(m);
    escolher(m, "transferencia");
    assert.deepEqual(await mudarMeioDaEncomenda(TENANT, ENCOMENDA, deps(m)), {
      tipo: "recusada", motivo: "sem_conta", semCobranca: false,
    });
    await m.fechar();
    m = await montar({ manual: { max: 149_999n }, meio: "multicaixa_express" });
    await emitir(m);
    escolher(m, "transferencia");
    const r = await mudarMeioDaEncomenda(TENANT, ENCOMENDA, deps(m));
    assert.deepEqual(r, { tipo: "recusada", motivo: "tecto", semCobranca: false });
    assert.deepEqual(cobrancas(m).map((c) => c.estado), ["emitida"]);
    assert.equal(m.servidor.conta(CHAVE).referencias.size, 1, "a referencia continua pagavel");
  });

  it("acima do tecto da loja, ou com o adaptador parado, a cobranca que ha fica como esta", async () => {
    m = await montar({ manual: {}, meio: "transferencia" });
    await emitir(m);
    escolher(m, "multicaixa_express");
    const parado = deps(m, {
      adaptador: () => {
        throw new Error("o adaptador nao esta activo");
      },
    });
    await assert.rejects(mudarMeioDaEncomenda(TENANT, ENCOMENDA, parado), /nao esta activo/);
    assert.deepEqual(cobrancas(m).map((c) => c.estado), ["emitida"]);
    m.base.estado.tectos.set(TENANT, 149_999n);
    for (const meio of ["multicaixa_express", "numerario_loja"]) {
      escolher(m, meio);
      const r = await mudarMeioDaEncomenda(TENANT, ENCOMENDA, deps(m));
      assert.deepEqual(r, { tipo: "recusada", motivo: "tecto", semCobranca: false });
    }
    assert.deepEqual(cobrancas(m).map((c) => c.estado), ["emitida"]);
  });

  it("a referencia ainda a meio da emissao nao se anula: levanta, e a repeticao anula-a depois", async () => {
    m = await montar({ manual: {}, meio: "multicaixa_express" });
    m.servidor.programar("resposta_perdida");
    await assert.rejects(emitir(m));
    assert.deepEqual(cobrancas(m).map((c) => c.estado), ["iniciada"]);
    escolher(m, "transferencia", "criada");
    await assert.rejects(mudarMeioDaEncomenda(TENANT, ENCOMENDA, deps(m)), /a meio da emissao/);
    assert.deepEqual(cobrancas(m).map((c) => c.estado), ["iniciada"]);
    await emitir(m);
    escolher(m, "transferencia");
    assert.equal((await mudarMeioDaEncomenda(TENANT, ENCOMENDA, deps(m))).tipo, "mudada");
    assert.deepEqual(cobrancas(m).map((c) => c.estado), ["cancelada", "emitida"]);
    assert.equal(m.servidor.conta(CHAVE).referencias.size, 0);
  });

  it("cancelada com a cobranca nova a meio: acaba-se de emitir, e so entao se anula (KAM-399)", async () => {
    m = await montar({ manual: {}, meio: "transferencia" });
    await emitir(m);
    escolher(m, "multicaixa_express");
    m.servidor.programar("resposta_perdida");
    await assert.rejects(mudarMeioDaEncomenda(TENANT, ENCOMENDA, deps(m)));
    escolher(m, "multicaixa_express", "cancelada");
    const d = deps(m);
    const anular = () => anularCobrancaDaEncomenda(m!.base.ligacao(TENANT), TENANT, ENCOMENDA, d);
    await assert.rejects(anular(), /a meio da emissao/);
    // O evento da mudança repete-se.
    assert.deepEqual(await mudarMeioDaEncomenda(TENANT, ENCOMENDA, d), { tipo: "nada", motivo: "encomenda_fechada" });
    assert.equal((await anular()).tipo, "cancelada");
    assert.deepEqual(cobrancas(m).map((c) => c.estado), ["cancelada", "cancelada"]);
    assert.equal(m.servidor.conta(CHAVE).referencias.size, 0);
  });

  for (const estado of ["pendente_confirmacao", "paga", "expirada"]) {
    it(`a cobranca ${estado} nao se muda`, async () => {
      m = await montar({ manual: {}, meio: "transferencia" });
      await emitir(m);
      const [c] = cobrancas(m);
      if (c !== undefined) c.estado = estado;
      escolher(m, "numerario_loja");
      assert.deepEqual(await mudarMeioDaEncomenda(TENANT, ENCOMENDA, deps(m)), { tipo: "nada", motivo: "nao_mudavel" });
      assert.equal(cobrancas(m).length, 1);
    });
  }

  it("a encomenda fechada, a vencida e a que nunca teve meio", async () => {
    m = await montar({ manual: {}, meio: "transferencia" });
    await emitir(m);
    escolher(m, "numerario_loja", "cancelada");
    assert.deepEqual(await mudarMeioDaEncomenda(TENANT, ENCOMENDA, deps(m)), { tipo: "nada", motivo: "encomenda_fechada" });
    escolher(m, "numerario_loja");
    const tarde = deps(m, { agora: () => AGORA + VALIDADE_DA_REFERENCIA_MS });
    assert.deepEqual(await mudarMeioDaEncomenda(TENANT, ENCOMENDA, tarde), { tipo: "nada", motivo: "vencida" });
    const encomenda = m.base.estado.encomendas.get(ENCOMENDA);
    if (encomenda !== undefined) encomenda.meio_pagamento = null;
    assert.deepEqual(await mudarMeioDaEncomenda(TENANT, ENCOMENDA, deps(m)), { tipo: "nada", motivo: "sem_meio" });
  });
});
