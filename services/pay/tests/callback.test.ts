/**
 * O *callback* pela app, do HTTP ao *ledger* (KAM-278): os três códigos, G2–G7,
 * a repetição, o reinício entre o 2xx e a escrita, e o corpo que o adaptador não
 * lê. A base é a falsa (`base_falsa.ts`); o facilitador é o servidor falso do
 * KAM-056, que assina os corpos com a chave da conta.
 */

import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { afterEach, describe, it } from "node:test";

import * as pagamentos from "@kamba/core-ts/pagamentos";

import { ROTA_DO_CALLBACK, criarApp } from "../src/app.ts";
import { emitirReferencia } from "../src/emissao.ts";
import {
  MARGEM_DO_AVISO_MS,
  METRICA_AVISOS_RECUSADOS,
  METRICA_RECUPERADOS,
  METRICA_VOLTAS_FALHADAS,
  MetricasDoPay,
} from "../src/metricas.ts";
import { reconciliadorNaBase } from "../src/reconciliacao.ts";
import { ALERTA_CALLBACK_ILEGIVEL, ALERTA_FILA_ILEGIVEL, adaptadorDoHook, encaminhador, processarComRepeticao, type Lidos } from "../src/recepcao.ts";
import type { ResultadoDoWorker } from "../src/worker.ts";
import { CHAVE, CONTA, ENCOMENDA, REF_DA_CHAVE, TENANT, TOKEN, type Montagem, montar } from "./montagem.ts";

const { proxypay } = pagamentos;

type Entrega = { recibo: bigint; estado: string; authnOk?: boolean | undefined };

type Cena = {
  readonly m: Montagem;
  readonly entregas: Entrega[];
  readonly alertas: string[];
  /** Resolve quando o *worker* terminar o próximo trabalho. */
  proximo(): Promise<ResultadoDoWorker | Error>;
  enviar(corpo: string, opcoes?: { assinatura?: string; token?: string }): Promise<Response>;
  referencia: string;
  /** Os contadores do KAM-463, com o relógio na mão do ensaio. */
  readonly metricas: MetricasDoPay;
  avancar(ms: number): void;
};

let cena: Cena | undefined;
afterEach(async () => {
  await cena?.m.fechar();
  cena = undefined;
});

async function preparar(opcoes: { workerMorto?: boolean; baseOcupada?: number } = {}): Promise<Cena> {
  const m = await montar();
  const emitida = await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao);
  if (emitida.tipo !== "emitida") throw new Error("a montagem nao emitiu");
  const entregas: Entrega[] = [];
  const alertas: string[] = [];
  const esperas: ((r: ResultadoDoWorker | Error) => void)[] = [];
  let proximoRecibo = 1n;
  const inbox: pagamentos.Inbox = {
    async inserir(e) {
      const recibo = proximoRecibo++;
      entregas.push({ recibo, estado: e.estado });
      return recibo;
    },
    async marcar(recibo, estado, campos) {
      const e = entregas.find((x) => x.recibo === recibo);
      if (e !== undefined) {
        e.estado = estado;
        e.authnOk = campos?.authnOk;
      }
    },
  };
  // As primeiras transacções do *worker* esgotam a espera por uma tranca.
  let ocupadas = opcoes.baseOcupada ?? 0;
  const ocupada: typeof m.base.transaccao = (tenant, trabalho) =>
    ocupadas-- > 0
      ? Promise.reject(Object.assign(new Error("canceling statement due to lock timeout"), { code: "55P03" }))
      : m.base.transaccao(tenant, trabalho);
  const lidos: Lidos = new WeakMap();
  let agora = 0;
  const metricas = new MetricasDoPay(() => agora);
  const alertar = metricas.contarRecusas((alerta) => {
    alertas.push(alerta);
  });
  const hooks: pagamentos.DependenciasDoHook = {
    inbox,
    resolverToken: async (token) =>
      token === TOKEN
        ? { accountId: CONTA, tenantId: TENANT, provider: proxypay.ID_PROXYPAY_RPS, entidade: "00123", posId: null, estado: "teste_sandbox_ok" }
        : null,
    adaptador: (provider) =>
      provider === proxypay.ID_PROXYPAY_RPS
        ? adaptadorDoHook(m.rps, async (conta) => ({ accountId: conta.accountId, credenciaisRef: REF_DA_CHAVE }), lidos, alertar)
        : null,
    // O *worker* morto é o processo que reinicia entre o 2xx e a escrita.
    encaminhar: opcoes.workerMorto
      ? () => undefined
      : encaminhador({ transaccao: ocupada, inbox, lidos, alertar, aoTratarAviso: (c, id) => metricas.avisoTratado(c, id), aoTerminar: (_r, r) => esperas.shift()?.(r) }),
    alertar,
    sha256: (corpo) => new Uint8Array(createHash("sha256").update(corpo).digest()),
    prazoDaVerificacao: 2_000,
  };
  const app = criarApp(hooks, undefined, metricas);
  return {
    m,
    entregas,
    alertas,
    referencia: emitida.referencia,
    metricas,
    avancar: (ms) => {
      agora += ms;
    },
    proximo: () => new Promise((resolver) => esperas.push(resolver)),
    async enviar(corpo, o = {}) {
      return app.request(`/hooks/pay/${proxypay.ID_PROXYPAY_RPS}/${o.token ?? TOKEN}`, {
        method: "POST",
        headers: { "content-type": "application/json", "x-signature": o.assinatura ?? proxypay.assinaturaRps(new TextEncoder().encode(corpo), CHAVE) },
        body: corpo,
      });
    },
  };
}

function pagar(c: Cena, id: string, campos: { amount?: string; referencia?: string; entidade?: unknown } = {}): string {
  const pagamento = c.m.servidor.pagar(CHAVE, {
    id,
    referencia: campos.referencia ?? c.referencia,
    amount: campos.amount ?? "1500.00",
    datetime: "2026-12-02T10:05:00.000Z",
  });
  // A entidade da conta da loja (o servidor falso poe outra por omissao).
  pagamento.entity_id = campos.entidade ?? "00123";
  return JSON.stringify(pagamento);
}

const recebidos = (c: Cena): number => c.m.base.estado.factos.filter((f) => f.tipo === "pagamento_recebido").length;

describe("callback: os tres codigos, e nenhum deixa linha no ledger", () => {
  it("o caminho da app e o do hooks.ts", () => {
    assert.equal(ROTA_DO_CALLBACK, pagamentos.CAMINHO_DO_HOOK);
  });

  it("assinatura invalida: 401, hmac_invalido, zero factos", async () => {
    cena = await preparar();
    const corpo = pagar(cena, "700000001");
    const r = await cena.enviar(corpo, { assinatura: "0".repeat(64) });
    assert.equal(r.status, 401);
    assert.deepEqual(cena.entregas.map((e) => e.estado), ["hmac_invalido"]);
    assert.equal(recebidos(cena), 0);
  });

  it("acima do tecto: 413, sem entrega gravada e sem factos", async () => {
    cena = await preparar();
    const r = await cena.enviar(" ".repeat(pagamentos.TECTO_DO_CORPO + 1));
    assert.equal(r.status, 413);
    assert.deepEqual([cena.entregas, recebidos(cena)], [[], 0]);
  });

  it("corpo alterado num byte: 401", async () => {
    cena = await preparar();
    const corpo = pagar(cena, "700000002");
    const assinatura = proxypay.assinaturaRps(new TextEncoder().encode(corpo), CHAVE);
    const r = await cena.enviar(corpo.replace("1500.00", "1500.01"), { assinatura });
    assert.equal(r.status, 401);
    assert.equal(recebidos(cena), 0);
  });

  it("token desconhecido: 404 com o corpo uniforme, e a entrega fica gravada", async () => {
    cena = await preparar();
    const r = await cena.enviar(pagar(cena, "700000003"), { token: "u".repeat(43) });
    assert.equal(r.status, 404);
    assert.deepEqual(await r.json(), pagamentos.CORPO_DO_404);
    assert.deepEqual(cena.entregas.map((e) => e.estado), ["token_desconhecido"]);
    assert.equal(recebidos(cena), 0);
  });
});

describe("callback: G2-G7 pela porta do ledger", () => {
  it("o pagamento certo: recebido e confirmado na mesma transaccao, um payment.confirmed", async () => {
    cena = await preparar();
    const fim = cena.proximo();
    const r = await cena.enviar(pagar(cena, "700000010"));
    assert.equal(r.status, 200);
    const resultado = await fim;
    assert.ok(!(resultado instanceof Error), String(resultado));
    assert.deepEqual(resultado.escritos, ["pagamento_recebido", "pagamento_confirmado"]);
    assert.equal([...cena.m.base.estado.cobrancas.values()][0]?.estado, "paga");
    assert.deepEqual(cena.m.base.eventos, ["payment.reference_issued", "payment.confirmed"]);
    assert.deepEqual(cena.entregas.map((e) => [e.estado, e.authnOk]), [["processado", true]]);
    assert.equal(cena.m.base.estado.factos[1]?.authn, "hmac");
  });

  it("o mesmo callback duas vezes: um facto, um evento, e a segunda entrega duplicado", async () => {
    cena = await preparar();
    const corpo = pagar(cena, "700000011");
    let fim = cena.proximo();
    await cena.enviar(corpo);
    await fim;
    fim = cena.proximo();
    await cena.enviar(corpo);
    const segunda = await fim;
    assert.ok(!(segunda instanceof Error));
    assert.equal(segunda.veredicto.tipo, "duplicado");
    assert.equal(recebidos(cena), 1);
    assert.deepEqual(cena.m.base.eventos.filter((e) => e === "payment.confirmed"), ["payment.confirmed"]);
    assert.deepEqual(cena.entregas.map((e) => e.estado), ["processado", "duplicado"]);
  });

  it("valor diferente: recebido e divergente (G4), e a cobranca falha", async () => {
    cena = await preparar();
    const fim = cena.proximo();
    await cena.enviar(pagar(cena, "700000012", { amount: "1499.99" }));
    const r = await fim;
    assert.ok(!(r instanceof Error));
    assert.deepEqual(r.escritos, ["pagamento_recebido", "pagamento_divergente"]);
    assert.equal(cena.m.base.estado.factos.at(-1)?.motivo, "valor_divergente");
    assert.equal([...cena.m.base.estado.cobrancas.values()][0]?.estado, "falhada");
    assert.equal(cena.m.base.eventos.includes("payment.confirmed"), false);
  });

  it("referencia desconhecida: orfao, nada no ledger, alerta e recibo ignorado", async () => {
    cena = await preparar();
    const fim = cena.proximo();
    await cena.enviar(pagar(cena, "700000013", { referencia: "100009999" }));
    const r = await fim;
    assert.ok(!(r instanceof Error));
    assert.equal(r.veredicto.tipo, "orfao");
    assert.equal(recebidos(cena), 0);
    assert.ok(cena.alertas.includes("pay_pagamento_orfao"));
    assert.deepEqual(cena.entregas.map((e) => e.estado), ["ignorado"]);
  });

  it("o charge de outra integracao, ou nenhum: orfao, nada no ledger, e a cobranca nao se move", async () => {
    for (const charge of ["loja-web-da-mesma-conta", null]) {
      await cena?.m.fechar();
      cena = await preparar();
      const pagamento = cena.m.servidor.pagar(CHAVE, {
        id: "700000017",
        referencia: cena.referencia,
        amount: "1500.00",
        datetime: "2026-12-02T10:05:00.000Z",
      });
      pagamento.entity_id = "00123";
      pagamento.custom_fields = charge === null ? {} : { charge };
      const fim = cena.proximo();
      await cena.enviar(JSON.stringify(pagamento));
      const r = await fim;
      assert.ok(!(r instanceof Error));
      assert.equal(r.veredicto.tipo, "orfao", String(charge));
      assert.equal(recebidos(cena), 0);
      assert.equal([...cena.m.base.estado.cobrancas.values()][0]?.estado, "emitida");
      assert.equal(cena.m.base.eventos.includes("payment.confirmed"), false);
      // E pela fila: nem se escreve, nem se reconhece.
      await reconciliadorNaBase({ lojas: async () => [TENANT], transaccao: cena.m.base.transaccao, fila: cena.m.rps, alertar: () => undefined }).volta();
      assert.equal(recebidos(cena), 0);
      assert.deepEqual(cena.m.servidor.fila(CHAVE), ["700000017"]);
    }
  });

  it("a entidade de outra conta: divergente (G2); a mesma como numero JSON: confirma", async () => {
    cena = await preparar();
    let fim = cena.proximo();
    await cena.enviar(pagar(cena, "700000015", { entidade: "00999" }));
    let r = await fim;
    assert.ok(!(r instanceof Error));
    assert.equal(cena.m.base.estado.factos.at(-1)?.motivo, "entidade_divergente");
    await cena.m.fechar();
    cena = await preparar();
    fim = cena.proximo();
    await cena.enviar(pagar(cena, "700000016", { entidade: 123 }));
    r = await fim;
    assert.ok(!(r instanceof Error));
    assert.equal(r.veredicto.tipo, "confirmado", "00123 e 123 sao a mesma entidade");
  });

  it("pagamento tardio (cobranca expirada): o facto e a confirmacao, e a cobranca fica paga (KAM-289, 3A)", async () => {
    cena = await preparar();
    const cobranca = [...cena.m.base.estado.cobrancas.values()][0];
    assert.ok(cobranca !== undefined);
    cobranca.estado = "expirada";
    const fim = cena.proximo();
    await cena.enviar(pagar(cena, "700000014"));
    const r = await fim;
    assert.ok(!(r instanceof Error));
    assert.equal(r.veredicto.tipo, "tardio");
    assert.deepEqual(r.escritos, ["pagamento_recebido", "pagamento_confirmado"]);
    assert.equal(cobranca.estado, "paga");
    assert.ok(!cena.alertas.includes("pay_pagamento_em_cobranca_anulada"), "a expirada nao e uma referencia por cancelar");
  });
});

describe("dinheiro numa cobranca anulada por uma mudanca de meio (KAM-400, KAM-555)", () => {
  it("paga a encomenda, e alerta: a referencia antiga devia ter deixado de se poder pagar (KAM-555)", async () => {
    cena = await preparar();
    const cobranca = [...cena.m.base.estado.cobrancas.values()][0];
    assert.ok(cobranca !== undefined);
    cobranca.estado = "cancelada";
    const fim = cena.proximo();
    await cena.enviar(pagar(cena, "700000015"));
    const r = await fim;
    assert.ok(!(r instanceof Error));
    assert.deepEqual([r.veredicto.tipo, r.escritos], ["tardio", ["pagamento_recebido", "pagamento_confirmado"]]);
    assert.equal(cobranca.estado, "paga");
    assert.ok(cena.m.base.eventos.includes("payment.confirmed"));
    assert.ok(cena.alertas.includes("pay_pagamento_em_cobranca_anulada"));
  });

  it("se foi a encomenda que se cancelou, a confirmacao segue e o COM abre a devolucao (KAM-399)", async () => {
    cena = await preparar();
    const cobranca = [...cena.m.base.estado.cobrancas.values()][0];
    const encomenda = cobranca === undefined ? undefined : cena.m.base.estado.encomendas.get(cobranca.order_id);
    assert.ok(cobranca !== undefined && encomenda !== undefined);
    cobranca.estado = "cancelada";
    encomenda.estado = "cancelada";
    const fim = cena.proximo();
    await cena.enviar(pagar(cena, "700000019"));
    const r = await fim;
    assert.ok(!(r instanceof Error));
    assert.deepEqual(r.escritos, ["pagamento_recebido", "pagamento_duplicado"]);
    assert.equal(cobranca.estado, "cancelada");
    assert.ok(cena.alertas.includes("pay_pagamento_em_cobranca_anulada"));
  });

  it("tambem quando so a fila do facilitador o traz", async () => {
    cena = await preparar({ workerMorto: true });
    const cobranca = [...cena.m.base.estado.cobrancas.values()][0];
    assert.ok(cobranca !== undefined);
    cobranca.estado = "cancelada";
    await cena.enviar(pagar(cena, "700000018"));
    const alertas: string[] = [];
    await reconciliadorNaBase({ lojas: async () => [TENANT], transaccao: cena.m.base.transaccao, fila: cena.m.rps, alertar: (a) => alertas.push(a) }).volta();
    assert.deepEqual(alertas, ["pay_pagamento_em_cobranca_anulada"]);
    assert.equal(cobranca.estado, "paga");
  });

  it("um segundo pagamento de uma ja paga nao e este alerta", async () => {
    cena = await preparar();
    for (const id of ["700000016", "700000017"]) {
      const fim = cena.proximo();
      await cena.enviar(pagar(cena, id));
      await fim;
    }
    assert.ok(!cena.alertas.includes("pay_pagamento_em_cobranca_anulada"));
  });
});

describe("callback: o que o 2xx nao pode perder", () => {
  it("o processo morre entre o 2xx e a escrita: a fila do facilitador repoe, uma vez", async () => {
    cena = await preparar({ workerMorto: true });
    const r = await cena.enviar(pagar(cena, "700000020"));
    assert.equal(r.status, 200);
    assert.deepEqual(cena.entregas.map((e) => e.estado), ["recebido"]);
    assert.equal(recebidos(cena), 0, "nada escrito: o worker nao correu");
    // O processo novo: a volta de reconciliacao le a fila, escreve e so entao reconhece.
    const volta = await reconciliadorNaBase({ lojas: async () => [TENANT], transaccao: cena.m.base.transaccao, fila: cena.m.rps, alertar: () => undefined }).volta();
    assert.equal(volta.falhas.size, 0);
    assert.equal(volta.resultados.get(CONTA)?.reconhecidos, 1);
    assert.equal(recebidos(cena), 1);
    assert.equal([...cena.m.base.estado.cobrancas.values()][0]?.estado, "paga");
    assert.deepEqual(cena.m.servidor.fila(CHAVE), [], "reconhecido depois do commit");
    // E uma segunda volta nao escreve outra vez.
    await reconciliadorNaBase({ lojas: async () => [TENANT], transaccao: cena.m.base.transaccao, fila: cena.m.rps, alertar: () => undefined }).volta();
    assert.equal(recebidos(cena), 1);
  });

  it("o callback e a fila sobre o mesmo pagamento: um facto so", async () => {
    cena = await preparar();
    const fim = cena.proximo();
    const corpo = pagar(cena, "700000021");
    const [resposta] = await Promise.all([
      cena.enviar(corpo),
      reconciliadorNaBase({ lojas: async () => [TENANT], transaccao: cena.m.base.transaccao, fila: cena.m.rps, alertar: () => undefined }).volta(),
    ]);
    assert.equal(resposta.status, 200);
    await fim;
    assert.equal(recebidos(cena), 1);
    assert.deepEqual(cena.m.base.eventos.filter((e) => e === "payment.confirmed"), ["payment.confirmed"]);
  });

  it("o aviso que so chega depois de a reconciliacao pagar (KAM-464): 200, duplicado, um facto so", async () => {
    cena = await preparar();
    const corpo = pagar(cena, "700000022");
    await reconciliadorNaBase({ lojas: async () => [TENANT], transaccao: cena.m.base.transaccao, fila: cena.m.rps, alertar: () => undefined }).volta();
    assert.equal(recebidos(cena), 1);
    const fim = cena.proximo();
    const resposta = await cena.enviar(corpo);
    assert.equal(resposta.status, 200);
    await fim;
    assert.deepEqual(cena.entregas.map((e) => e.estado), ["duplicado"]);
    assert.equal(recebidos(cena), 1);
    assert.deepEqual(cena.m.base.eventos.filter((e) => e === "payment.confirmed"), ["payment.confirmed"]);
  });

  it("a outra via escreveu primeiro (23505): o worker repete uma vez e sai duplicado", async () => {
    cena = await preparar();
    const base = cena.m.base;
    // A outra via (a fila) confirma o pagamento entre a leitura do G7 e a escrita
    // desta: a base levanta 23505 a esta transaccao, que reverte.
    pagar(cena, "700000022");
    await reconciliadorNaBase({ lojas: async () => [TENANT], transaccao: base.transaccao, fila: cena.m.rps, alertar: () => undefined }).volta();
    let primeira = true;
    const transaccao: typeof base.transaccao = async (tenant, trabalho) => {
      if (primeira) {
        primeira = false;
        throw Object.assign(new Error("payment_events_entrega_uq"), { code: "23505" });
      }
      return base.transaccao(tenant, trabalho);
    };
    const evento = proxypay.eventoDoPagamento(
      proxypay.lerPagamentoRps({ id: "700000022", reference_id: cena.referencia, amount: "1500.00", datetime: "2026-12-02T10:05:00.000Z", custom_fields: { charge: [...base.estado.cobrancas.values()][0]?.id } }),
      "hmac",
    );
    const r = await processarComRepeticao(transaccao, TENANT, { accountId: CONTA, provider: proxypay.ID_PROXYPAY_RPS, entidade: "00123", posId: null }, evento, undefined);
    assert.equal(primeira, false);
    assert.equal(r.veredicto.tipo, "duplicado");
    assert.equal(recebidos(cena), 1);
    // Outro erro nao se repete.
    let chamadas = 0;
    await assert.rejects(
      processarComRepeticao(async () => {
        chamadas += 1;
        throw Object.assign(new Error("outra"), { code: "23514" });
      }, TENANT, { accountId: CONTA, provider: proxypay.ID_PROXYPAY_RPS, entidade: "00123", posId: null }, evento, undefined),
    );
    assert.equal(chamadas, 1);
  });

  it("KAM-539: a base ocupada uma vez nao atrasa o pagamento; duas vezes, recolhe-o a volta, e conta uma vez", async () => {
    for (const falhas of [1, 2]) {
      cena = await preparar({ baseOcupada: falhas });
      const corpo = pagar(cena, `70000005${falhas}`);
      const fim = cena.proximo();
      assert.equal((await cena.enviar(corpo)).status, 200);
      const r = await fim;
      assert.equal(r instanceof Error, falhas === 2);
      assert.equal(recebidos(cena), falhas === 1 ? 1 : 0);
      await reconciliadorNaBase({ lojas: async () => [TENANT], transaccao: cena.m.base.transaccao, fila: cena.m.rps, alertar: () => undefined }).volta();
      await cena.enviar(corpo);
      assert.equal(recebidos(cena), 1, `${falhas} falha(s)`);
      if (falhas === 1) await cena.m.fechar();
    }
  });

  it("um corpo assinado que o adaptador nao le: 200, fica em erro, alerta, e nao para os outros", async () => {
    cena = await preparar();
    const mau = cena.m.servidor.pagar(CHAVE, { id: "700000030", referencia: cena.referencia, amount: "1500.00", datetime: "2026-12-02T10:05:00.000Z" });
    mau.amount = 1500;
    const r = await cena.enviar(JSON.stringify(mau));
    assert.equal(r.status, 200);
    assert.deepEqual(cena.entregas.map((e) => e.estado), ["erro"]);
    assert.ok(cena.alertas.includes(ALERTA_CALLBACK_ILEGIVEL));
    assert.equal(cena.metricas.ler(METRICA_AVISOS_RECUSADOS), 0, "a assinatura estava certa: outro alerta nao e uma recusa");
    assert.equal(recebidos(cena), 0);
    // Na fila, o ilegivel alerta e fica; um pagamento legivel atras dele processa-se.
    pagar(cena, "700000031");
    const alertas: string[] = [];
    const volta = await reconciliadorNaBase({
      lojas: async () => [TENANT],
      transaccao: cena.m.base.transaccao,
      fila: cena.m.rps,
      alertar: (a) => alertas.push(a),
    }).volta();
    const resultado = volta.resultados.get(CONTA);
    assert.equal(resultado?.ilegiveis, 1);
    assert.equal(resultado?.reconhecidos, 1);
    assert.deepEqual(alertas, [ALERTA_FILA_ILEGIVEL, "pay_reconciliacao_pagamento_ilegivel"]);
    assert.deepEqual(cena.m.servidor.fila(CHAVE), ["700000030"]);
  });
});

describe("reconciliacao na base: o estado vem da base", () => {
  it("uma conta em teste_sandbox_ok reconcilia-se; em credenciais_recebidas nao", async () => {
    cena = await preparar();
    const reconciliador = (): ReturnType<typeof reconciliadorNaBase> =>
      reconciliadorNaBase({ lojas: async () => [TENANT], transaccao: cena!.m.base.transaccao, fila: cena!.m.rps, alertar: () => undefined });
    assert.ok((await reconciliador().volta()).resultados.has(CONTA));
    const conta = cena.m.base.estado.contas[0];
    assert.ok(conta !== undefined);
    conta.estado = "credenciais_recebidas";
    assert.equal((await reconciliador().volta()).resultados.has(CONTA), false);
  });
});

/** Os três contadores, pela ordem: recusados, voltas falhadas, recuperados. */
const contadores = (c: Cena): number[] =>
  [METRICA_AVISOS_RECUSADOS, METRICA_VOLTAS_FALHADAS, METRICA_RECUPERADOS].map((m) => c.metricas.ler(m));

function reconciliar(
  c: Cena,
  o: { lojas?: () => Promise<readonly string[]>; fila?: pagamentos.proxypay.FilaRps; registo?: [string, unknown][] } = {},
): ReturnType<ReturnType<typeof reconciliadorNaBase>["volta"]> {
  return reconciliadorNaBase({
    lojas: o.lojas ?? (async () => [TENANT]),
    transaccao: c.m.base.transaccao,
    fila: o.fila ?? c.m.rps,
    alertar: (alerta, detalhe) => o.registo?.push([alerta, detalhe]),
    metricas: c.metricas,
  }).volta();
}

describe("contadores: o que falha entre o pagamento e a loja (KAM-463)", () => {
  it("assinatura errada: 401, sobe um o dos recusados, e so esse", async () => {
    cena = await preparar();
    assert.deepEqual(contadores(cena), [0, 0, 0]);
    const r = await cena.enviar(pagar(cena, "700000040"), { assinatura: "0".repeat(64) });
    assert.equal(r.status, 401);
    assert.deepEqual(contadores(cena), [1, 0, 0]);
    assert.equal(recebidos(cena), 0);
    assert.deepEqual(cena.m.base.eventos.filter((e) => e.startsWith("payment.") && e !== "payment.reference_issued"), []);
  });

  it("um token desconhecido e um aviso certo nao contam como recusa", async () => {
    cena = await preparar();
    await cena.enviar("{}", { token: "x".repeat(43) });
    const fim = cena.proximo();
    await cena.enviar(pagar(cena, "700000041"));
    await fim;
    assert.deepEqual(contadores(cena), [0, 0, 0]);
  });

  it("o aviso perdido: conta so depois da margem, uma vez", async () => {
    cena = await preparar();
    pagar(cena, "700000042");
    await reconciliar(cena);
    assert.equal(recebidos(cena), 1);
    cena.avancar(MARGEM_DO_AVISO_MS - 1);
    assert.deepEqual(contadores(cena), [0, 0, 0]);
    cena.avancar(1);
    assert.deepEqual(contadores(cena), [0, 0, 1]);
    await reconciliar(cena);
    cena.avancar(MARGEM_DO_AVISO_MS);
    assert.deepEqual(contadores(cena), [0, 0, 1]);
  });

  it("o aviso que chega logo a seguir a volta nao conta: ele nao se perdeu", async () => {
    cena = await preparar();
    const corpo = pagar(cena, "700000043");
    await reconciliar(cena);
    const fim = cena.proximo();
    await cena.enviar(corpo);
    await fim;
    cena.avancar(MARGEM_DO_AVISO_MS);
    assert.deepEqual(contadores(cena), [0, 0, 0]);
  });

  it("o aviso que so chega passada a margem ja se contou, mesmo sem recolha pelo meio", async () => {
    cena = await preparar();
    const corpo = pagar(cena, "700000048");
    await reconciliar(cena);
    cena.avancar(MARGEM_DO_AVISO_MS);
    const fim = cena.proximo();
    await cena.enviar(corpo);
    await fim;
    assert.deepEqual(contadores(cena), [0, 0, 1]);
  });

  it("o aviso que ficou por escrever e a volta recuperou: conta", async () => {
    cena = await preparar({ workerMorto: true });
    await cena.enviar(pagar(cena, "700000044"));
    await reconciliar(cena);
    cena.avancar(MARGEM_DO_AVISO_MS);
    assert.deepEqual(contadores(cena), [0, 0, 1]);
  });

  it("o aviso tratado primeiro, com o pagamento ainda na fila: a volta nao o conta", async () => {
    cena = await preparar();
    const fim = cena.proximo();
    await cena.enviar(pagar(cena, "700000045"));
    await fim;
    await reconciliar(cena);
    cena.avancar(MARGEM_DO_AVISO_MS);
    assert.deepEqual(contadores(cena), [0, 0, 0]);
  });

  it("um orfao na fila nao e uma volta falhada nem um pagamento recuperado", async () => {
    cena = await preparar();
    pagar(cena, "700000046", { referencia: "999999999" });
    await reconciliar(cena);
    cena.avancar(MARGEM_DO_AVISO_MS);
    assert.deepEqual(contadores(cena), [0, 0, 0]);
  });

  it("a conta que nao se le: a volta conta uma falha, e o registo leva a loja", async () => {
    cena = await preparar();
    const registo: [string, unknown][] = [];
    const fila = { ...cena.m.rps, entradasPorReconhecer: async () => Promise.reject(new pagamentos.AuthError("chave revogada")) };
    await reconciliar(cena, { fila: fila as unknown as pagamentos.proxypay.FilaRps, registo });
    assert.deepEqual(contadores(cena), [0, 1, 0]);
    assert.deepEqual(registo, [["pay_reconciliacao_conta_por_ler", { tenant_id: TENANT }]]);
  });

  it("as lojas que nao se leem: a volta levanta como dantes, e conta uma falha", async () => {
    cena = await preparar();
    await assert.rejects(reconciliar(cena, { lojas: async () => Promise.reject(new Error("base em baixo")) }), /base em baixo/);
    assert.deepEqual(contadores(cena), [0, 1, 0]);
  });

  it("um pagamento lido que nao se escreveu: a volta nao foi limpa, e conta", async () => {
    cena = await preparar();
    pagar(cena, "700000047");
    const registo: [string, unknown][] = [];
    const base = cena.m.base;
    const transaccao = base.transaccao;
    const volta = reconciliadorNaBase({
      lojas: async () => [TENANT],
      transaccao: (tenant, trabalho) =>
        transaccao(tenant, (bd) =>
          trabalho({
            query: (texto, valores) =>
              texto === pagamentos.SQL_APPEND_PAYMENT_EVENT ? Promise.reject(new Error("base cheia")) : bd.query(texto, valores),
          }),
        ),
      fila: cena.m.rps,
      alertar: (alerta, detalhe) => registo.push([alerta, detalhe]),
      metricas: cena.metricas,
    }).volta();
    assert.equal((await volta).falhas.size, 0);
    assert.deepEqual(contadores(cena), [0, 1, 0]);
    assert.deepEqual(registo, [["pay_reconciliacao_processamento_falhado", { tenant_id: TENANT }]]);
  });
});
