/**
 * A preparação da encomenda (KAM-406): o que se decide sem base.
 *
 * O CAS, a concorrência e os eventos correm no processo real, contra a base, em
 * `db/tests_entrada/test_preparacao.py`.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import * as api from "../src/api/preparacao.ts";
import { obterEncomenda, listarEncomendas, transitar } from "../src/api/encomendas.ts";
import { CORPO_INVALIDO, type DependenciasDaApi } from "../src/api/comum.ts";
import { ESPERA_DAS_OBSERVACOES_MS, linhasDe, linhasPedidas, operacoesDaPreparacao, preparacaoLigada, semAsFaltas, valorDe, type LinhaEmFalta } from "../src/preparacao/index.ts";

const UUID = "7c1d5e3a-2b4f-4a6c-8d0e-1f2a3b4c5d6e";
const CTX = { tenantId: UUID, actor: { kind: "dono", id: UUID }, traceId: "t" } as never;
const DESLIGADA = { tipo: "erro", erro: "NOT_IMPLEMENTED" };

const linha = (sku: string, qty: number, precoMinor = 100n): LinhaEmFalta => ({ sku, nome: sku, qty, precoMinor });

/** As dependências, com um duplo que guarda a operação e os argumentos dela. */
function montar() {
  const chamadas: unknown[][] = [];
  const preparacao = new Proxy({}, {
    get: (_, nome) => async (_ctx: unknown, ...resto: unknown[]) => {
      chamadas.push([nome, ...resto]);
      return { tipo: "ok", valor: null };
    },
  });
  const porta = { transition: async (_ctx: unknown, ...resto: unknown[]) => (chamadas.push(["transition", ...resto]), { tipo: "ok" }) };
  return { chamadas, deps: { preparacao, operacoes: { porta } } as unknown as DependenciasDaApi };
}

test("a flag liga-se so com 1", () => {
  assert.equal(preparacaoLigada({ COM_PREPARACAO: "1" }), true);
  for (const valor of [undefined, "", "0", "true", "ligada"]) {
    assert.equal(preparacaoLigada({ COM_PREPARACAO: valor }), false, String(valor));
  }
});

test("o que falta sai das linhas da encomenda, mesmo com o artigo em duas linhas", () => {
  const encomenda = [linha("a", 2, 100n), linha("b", 1), linha("a", 3, 150n)];
  assert.deepEqual(linhasPedidas(encomenda, [{ sku: "a", qty: 4 }]), [linha("a", 2, 100n), linha("a", 2, 150n)]);
  assert.equal(valorDe(linhasPedidas(encomenda, [{ sku: "a", qty: 4 }]) ?? []), 500n);
  assert.deepEqual(semAsFaltas(encomenda, [linha("a", 4)]), [linha("b", 1), linha("a", 1, 150n)]);
  assert.deepEqual(semAsFaltas(encomenda, [linha("a", 5), linha("b", 1)]), []);
});

test("uma cotacao vale pela linha inteira, e uma parte dela nao tem valor", () => {
  const cotada: LinhaEmFalta = { ...linha("a", 10, 5_000n), cotada: true };
  assert.equal(valorDe(linhasPedidas([cotada], [{ sku: "a", qty: 10 }]) ?? []), 5_000n);
  assert.equal(valorDe(linhasPedidas([cotada], [{ sku: "a", qty: 3 }]) ?? []), 0n);
  const lida = linhasDe([{ sku: "a", nome: "a", qty: 10, preco_minor: 5000, origem_preco: "cotacao_dono" }]);
  assert.deepEqual(lida, [cotada]);
});

test("um pedido de falta que a encomenda nao tem recusa-se inteiro", () => {
  const encomenda = [linha("a", 2), linha("b", 1)];
  for (const pedidas of [
    [],
    [{ sku: "a", qty: 3 }],
    [{ sku: "c", qty: 1 }],
    [{ sku: "a", qty: 0 }],
    [{ sku: "a", qty: 1.5 }],
    [{ sku: "a", qty: 1 }, { sku: "a", qty: 1 }],
    [{ sku: "b", qty: 1 }, { sku: "a", qty: 3 }],
  ]) {
    assert.equal(linhasPedidas(encomenda, pedidas), null, JSON.stringify(pedidas));
  }
});

test("/internal/transition muda a encomenda ou a preparacao, e nunca as duas", async () => {
  const { chamadas, deps } = montar();
  const passo = { order_id: UUID, preparacao: "pronta", expected_version: 2 };
  await transitar(CTX, passo, deps);
  assert.deepEqual(chamadas, [["avancar", UUID, "pronta", 2]]);
  for (const mau of [{ para: "paga", causa: "c" }, { preparacao: "paga" }, { expected_version: "2" }, { order_id: 1 }]) {
    assert.deepEqual(await transitar(CTX, { ...passo, ...mau }, deps), CORPO_INVALIDO, JSON.stringify(mau));
  }
  assert.equal(chamadas.length, 1);
  await transitar(CTX, { order_id: UUID, para: "paga", expected_version: 1, causa: "c" }, deps);
  assert.equal(chamadas[1]?.[0], "transition");
});

test("cada forma do resolve-missing-item chama a sua operacao", async () => {
  const { chamadas, deps } = montar();
  await api.resolverFalta(CTX, { falta_id: UUID }, deps);
  await api.resolverFalta(CTX, { order_id: UUID, valor_minor: "900" }, deps);
  await api.resolverFalta(CTX, { falta_id: UUID, contact_id: UUID, saida: "seguir_sem_ele" }, deps);
  assert.deepEqual(chamadas, [["fecharFalta", UUID], ["marcarDevolvida", UUID, 900n], ["escolherSaida", UUID, UUID, "seguir_sem_ele"]]);
  for (const mau of [
    {},
    { falta_id: UUID, order_id: UUID },
    { order_id: UUID },
    { order_id: UUID, valor_minor: "9,5" },
    { falta_id: UUID, saida: "seguir_sem_ele" },
    { falta_id: UUID, contact_id: UUID },
    { falta_id: UUID, contact_id: UUID, saida: "loja_resolveu" },
  ]) {
    assert.deepEqual(await api.resolverFalta(CTX, mau, deps), CORPO_INVALIDO, JSON.stringify(mau));
  }
  assert.equal(chamadas.length, 3);
});

test("sem a flag a preparacao que ja havia nao se diz", async () => {
  const encomenda = { orderId: UUID, estado: "paga", preparacao: "pronta" };
  const porta = {
    getOrder: async () => ({ tipo: "ok", valor: encomenda }),
    listOrders: async () => ({ tipo: "ok", valor: { itens: [encomenda] } }),
  };
  for (const [preparacao, esperada] of [[undefined, undefined], [{}, "pronta"]] as const) {
    const deps = { preparacao, operacoes: { porta } } as unknown as DependenciasDaApi;
    const uma = (await obterEncomenda(CTX, { order_id: UUID }, deps)) as { valor: { preparacao?: string } };
    const lista = (await listarEncomendas(CTX, {}, deps)) as { valor: { itens: { preparacao?: string }[] } };
    assert.deepEqual([uma.valor.preparacao, lista.valor.itens[0]?.preparacao], [esperada, esperada]);
  }
});

test("sem a flag nada disto se monta, e as rotas dizem-no", async () => {
  const deps = { operacoes: { porta: {} } } as unknown as DependenciasDaApi;
  for (const rota of [api.listar, api.registarFalta, api.resolverFalta]) {
    assert.deepEqual(await rota(CTX, { falta_id: UUID }, deps), DESLIGADA);
  }
  assert.deepEqual(await transitar(CTX, { order_id: UUID, preparacao: "pronta", expected_version: 1 }, deps), DESLIGADA);
});

test("KAM-637: uma base de identidade pendurada não leva a lista da Preparação", async () => {
  const falhas: unknown[] = [];
  const cliente = { query: async () => ({ rows: [], rowCount: 0 }) };
  const operacoes = operacoesDaPreparacao(async (_t, trabalho) => await trabalho(cliente as never), {
    das: () => new Promise(() => {}),
    falhou: (e) => falhas.push(e),
  });
  const antes = Date.now();
  const r = await operacoes.listar(CTX);
  assert.equal(r.tipo, "ok");
  assert.equal(falhas.length, 1);
  // O painel desiste do COM aos 5 s, contados de antes da consulta principal.
  assert.ok(Date.now() - antes < ESPERA_DAS_OBSERVACOES_MS + 1_000);
});
