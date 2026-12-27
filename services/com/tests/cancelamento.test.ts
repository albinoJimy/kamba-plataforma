/**
 * O cancelamento de uma encomenda (KAM-399), com um duplo da base que lê o predicado das
 * instruções que importam.
 *
 * O que só a base prova (a corrida com o pagamento, dois toques ao mesmo tempo, os eventos no
 * *outbox*, o isolamento) corre em `db/tests_entrada/test_cancelamento.py`.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import { SQL_LER_DEFINICOES } from "@kamba/core-ts/definicoes";
import { SQL_TRANCAR_COBRANCA_DA_ENCOMENDA } from "@kamba/core-ts/pagamentos";

import * as api from "../src/api/cancelamento.ts";
import { CORPO_INVALIDO, type DependenciasDaApi } from "../src/api/comum.ts";
import { listarEncomendas, obterEncomenda } from "../src/api/encomendas.ts";
import {
  cancelamentoLigado,
  cancelar,
  CancelamentoPorFazer,
  decidir,
  operacoesDoCancelamento,
  quemCancela,
  SQL_ACEITAR_O_ABERTO,
  SQL_CAUSA_DO_ESTADO,
  SQL_DECIDIR_CANCELAMENTO,
  SQL_ENCOMENDA_A_CANCELAR,
  SQL_ENCOMENDA_DO_PEDIDO,
} from "../src/cancelamento/index.ts";
import { SQL_EMITIR, SQL_GRAFO, SQL_LER, SQL_TRANSITAR } from "../src/orders/consultas.ts";
import { transition, type Encomendas } from "../src/orders/transition.ts";
import { repoBase } from "../src/repo-base/index.ts";
import { SQL_DEVOLVER_STOCK, SQL_LIBERTAR, SQL_TRANCAR_PARA_LIBERTAR } from "../src/reservations/consultas.ts";

const TENANT = "11111111-1111-4111-8111-111111111111";
const CONTACTO = "22222222-2222-4222-8222-222222222222";
const ORDEM = "33333333-3333-4333-8333-333333333333";
const PEDIDO = "44444444-4444-4444-8444-444444444444";

const GRAFO = [
  ["criada", "cancelada"],
  ["aguarda_pagamento", "cancelada"],
  ["paga", "reembolso_pendente"],
].map(([de, para]) => ({ de, para, flag: null }));

interface Inicial {
  estado?: string;
  preparacao?: string | null;
  cobranca?: string | null;
  recebido?: boolean;
  causa?: string;
  regra?: boolean;
  pedidoAberto?: boolean;
  jaDecidido?: boolean;
  stockDivergente?: boolean;
  actor?: "agente" | "dono";
}

function montar(inicial: Inicial = {}) {
  let estado = inicial.estado ?? "aguarda_pagamento";
  let version = 3;
  const vistas: string[] = [];
  const emitidos: { tipo: unknown; payload: Record<string, unknown> }[] = [];
  const causas: unknown[] = [];
  const decisoes: (readonly unknown[])[] = [];
  let libertadas = 0;
  let inseridos = 0;
  const linha = () => ({
    id: ORDEM,
    order_id: ORDEM,
    numero_publico: "ABCD2345",
    estado,
    version,
    total_minor: "150000",
    currency: "AOA",
    expira_at: null,
    paga_via: null,
    entrega_confirmada_por: null,
    entregue_at: null,
    preparacao: inicial.preparacao ?? null,
    cobranca_estado: inicial.cobranca === undefined ? "emitida" : inicial.cobranca,
    cobranca_com_recebido: inicial.recebido ?? false,
  });
  const uma = (r: Record<string, unknown> | null) => ({ rows: r === null ? [] : [r], rowCount: r === null ? 0 : 1 });
  const cliente = {
    async query(sql: string, valores: readonly unknown[] = []) {
      vistas.push(sql);
      switch (sql) {
        case SQL_TRANCAR_COBRANCA_DA_ENCOMENDA:
          return uma({});
        case SQL_ENCOMENDA_A_CANCELAR:
          return uma(valores[2] === CONTACTO ? linha() : null);
        case SQL_ENCOMENDA_DO_PEDIDO:
          return uma(valores[1] === PEDIDO ? linha() : null);
        case SQL_ACEITAR_O_ABERTO:
          return uma(inicial.pedidoAberto ? { id: PEDIDO } : null);
        case SQL_LER:
          return uma(linha());
        case SQL_GRAFO:
          return { rows: GRAFO, rowCount: GRAFO.length };
        case SQL_CAUSA_DO_ESTADO:
          return uma({ causa: inicial.causa ?? "sem_referencia" });
        case SQL_LER_DEFINICOES:
          return inicial.regra
            ? uma({ chave: "encomendas.cancelar_paga", valor: true, versao: 1 })
            : uma(null);
        case SQL_DECIDIR_CANCELAMENTO:
          decisoes.push(valores.slice(2));
          return uma(inicial.jaDecidido ? null : { order_id: ORDEM });
        case SQL_TRANSITAR: {
          const [, , v, de, para] = valores;
          if (v !== version || de !== estado) return uma(null);
          estado = String(para);
          version += 1;
          return uma(linha());
        }
        case SQL_EMITIR:
          emitidos.push({ tipo: `${valores[0]}@${valores[1]}`, payload: JSON.parse(String(valores[5])) });
          return uma({ event_id: "e" });
        case SQL_TRANCAR_PARA_LIBERTAR:
          return uma(null);
        case SQL_LIBERTAR:
          libertadas += 1;
          return uma({ id: "r", line_no: 0, sku: "arroz", qty: 2, estado: "libertada", expira_at: "x", version: 2 });
        case SQL_DEVOLVER_STOCK:
          return uma(inicial.stockDivergente ? null : { sku: "arroz" });
      }
      if (/^\s*INSERT INTO platform\.order_state_log\b/.test(sql)) {
        causas.push(valores.find((v) => typeof v === "string" && /cancelamento|cliente/.test(v)));
        return uma(null);
      }
      if (sql.startsWith("INSERT INTO platform.order_cancel_requests ")) {
        inseridos += 1;
        return uma(inicial.pedidoAberto && sql.includes("ON CONFLICT") ? null : { id: PEDIDO });
      }
      throw new Error(`o duplo nao conhece esta instrucao: ${sql.slice(0, 100)}`);
    },
  };
  const e: Encomendas = {
    ctx: { tenantId: TENANT, actor: { kind: inicial.actor ?? "agente", id: "a-1" }, traceId: "t" },
    repo: repoBase(cliente as never, TENANT, "m"),
    emitir: cliente as never,
    agora: () => new Date("2026-12-25T10:00:00Z"),
  };
  return { e, vistas, emitidos, causas, decisoes, estado: () => estado, libertadas: () => libertadas, inseridos: () => inseridos };
}

const DELA = { numeroPublico: "ABCD2345", totalMinor: 150_000n, currency: "AOA" };

test("por pagar: cancela, liberta a reserva e emite o motivo do cliente", async () => {
  for (const [estado, preparacao, cobranca] of [
    ["criada", null, null],
    ["aguarda_pagamento", null, "emitida"],
    ["aguarda_pagamento", "em_preparacao", "emitida"],
    ["aguarda_pagamento", "pronta", "emitida"],
  ] as const) {
    const b = montar({ estado, preparacao, cobranca });
    assert.deepEqual(await cancelar(b.e, ORDEM, CONTACTO), { feito: true, desfecho: "cancelada", ...DELA });
    assert.equal(b.vistas[0], SQL_TRANCAR_COBRANCA_DA_ENCOMENDA, "a tranca vem primeiro");
    assert.deepEqual([b.estado(), b.libertadas(), b.causas], ["cancelada", 1, ["cliente_desiste"]]);
    assert.deepEqual(b.emitidos, [
      { tipo: "order.cancelled@1", payload: { order_id: ORDEM, motivo: "cliente_desiste" } },
    ]);
  }
});

test("a reserva que nao volta desfaz o cancelamento", async () => {
  await assert.rejects(cancelar(montar({ stockDivergente: true }).e, ORDEM, CONTACTO), CancelamentoPorFazer);
});

test("com dinheiro a caminho, ou fora de tempo, recusa com o motivo e nao mexe em nada", async () => {
  for (const [inicial, motivo] of [
    [{ cobranca: "pendente_confirmacao" }, "em_verificacao"],
    [{ estado: "pendente_confirmacao" }, "em_verificacao"],
    [{ recebido: true }, "com_recebido"],
    [{ estado: "em_entrega" }, "em_entrega"],
    [{ estado: "entregue" }, "entregue"],
    [{ estado: "expirada" }, "expirada"],
    [{ estado: "em_disputa" }, "outra"],
    [{ estado: "cancelada", causa: "dono_recusa" }, "outra"],
  ] as const) {
    const b = montar(inicial);
    assert.deepEqual(await cancelar(b.e, ORDEM, CONTACTO), { feito: false, motivo, ...DELA }, motivo);
    assert.deepEqual([b.emitidos, b.libertadas()], [[], 0]);
  }
});

test("a de outro cliente nao existe", async () => {
  assert.equal(await cancelar(montar().e, ORDEM, TENANT), null);
});

test("o segundo toque responde como o primeiro, e nao emite nada", async () => {
  for (const [estado, causa, desfecho] of [
    ["cancelada", "cliente_desiste", "cancelada"],
    ["reembolso_pendente", "cancelamento_pela_regra", "reembolso"],
    ["reembolso_pendente", "cancelamento_aceite", "reembolso"],
  ] as const) {
    const b = montar({ estado, causa });
    assert.deepEqual(await cancelar(b.e, ORDEM, CONTACTO), { feito: true, desfecho, ...DELA });
    assert.deepEqual(b.emitidos, []);
  }
});

test("paga: o pedido vai a loja uma vez, e a encomenda fica como esta", async () => {
  const b = montar({ estado: "paga" });
  assert.deepEqual(await cancelar(b.e, ORDEM, CONTACTO), { feito: true, desfecho: "pedido", ...DELA });
  assert.equal(b.estado(), "paga");
  assert.deepEqual(b.emitidos, [
    {
      tipo: "order.exception@4",
      payload: { order_id: ORDEM, excepcao: "cancelamento_pedido", cancelamento_id: PEDIDO },
    },
  ]);
  const outra = montar({ estado: "paga", pedidoAberto: true });
  assert.deepEqual(await cancelar(outra.e, ORDEM, CONTACTO), { feito: true, desfecho: "pedido", ...DELA });
  assert.deepEqual(outra.emitidos, []);
});

test("paga, com a regra da loja: reembolsa ate estar em preparacao, e depois decide a loja", async () => {
  for (const [preparacao, estado, tipos] of [
    [null, "reembolso_pendente", ["order.refund_requested@1", "order.exception@4"]],
    ["em_preparacao", "reembolso_pendente", ["order.refund_requested@1", "order.exception@4"]],
    ["em_conferencia", "paga", ["order.exception@4"]],
    ["pronta", "paga", ["order.exception@4"]],
  ] as const) {
    const b = montar({ estado: "paga", regra: true, preparacao });
    await cancelar(b.e, ORDEM, CONTACTO);
    assert.equal(b.estado(), estado, String(preparacao));
    assert.deepEqual(b.emitidos.map((x) => x.tipo), tipos);
  }
});

test("a regra que se liga com um pedido por decidir fecha esse, e nao deixa outro aberto", async () => {
  for (const [pedidoAberto, inseridos] of [[true, 0], [false, 1]] as const) {
    const b = montar({ estado: "paga", regra: true, pedidoAberto });
    assert.deepEqual(await cancelar(b.e, ORDEM, CONTACTO), { feito: true, desfecho: "reembolso", ...DELA });
    assert.equal(b.inseridos(), inseridos);
    assert.deepEqual(b.emitidos.at(-1)?.payload, { order_id: ORDEM, excepcao: "cancelamento_pela_regra", cancelamento_id: PEDIDO });
  }
});

test("sem a regra da loja, o agente continua sem poder abrir um reembolso", async () => {
  const b = montar({ estado: "paga" });
  const pedido = { orderId: ORDEM, para: "reembolso_pendente", expectedVersion: 3, causa: { causa: "cancelamento_pela_regra" } } as const;
  assert.deepEqual(await transition(b.e, pedido), { tipo: "erro", erro: "VALIDATION_ERROR" });
});

test("a loja aceita: reembolso, quem decidiu fica escrito, e o cliente e avisado", async () => {
  const b = montar({ estado: "paga", actor: "dono" });
  assert.deepEqual(await decidir(b.e, PEDIDO, true), { feito: true, aceite: true });
  assert.deepEqual([b.estado(), b.decisoes, b.causas], ["reembolso_pendente", [["aceite", "dono:a-1"]], ["cancelamento_aceite"]]);
  assert.deepEqual(b.emitidos.map((x) => x.payload["excepcao"] ?? x.tipo), ["order.refund_requested@1", "cancelamento_aceite"]);
});

test("a loja recusa: nada muda na encomenda, e o cliente e avisado", async () => {
  const b = montar({ estado: "paga", actor: "dono" });
  assert.deepEqual(await decidir(b.e, PEDIDO, false), { feito: true, aceite: false });
  assert.equal(b.estado(), "paga");
  assert.deepEqual(b.emitidos.map((x) => x.payload["excepcao"]), ["cancelamento_recusado"]);
});

test("a loja responde tarde", async () => {
  const saiu = montar({ estado: "em_entrega", actor: "dono" });
  assert.deepEqual(await decidir(saiu.e, PEDIDO, true), { feito: false, motivo: "ja_nao_se_cancela" });
  assert.deepEqual(saiu.decisoes, []);
  assert.deepEqual(await decidir(saiu.e, PEDIDO, false), { feito: true, aceite: false });
  const outro = montar({ estado: "paga", jaDecidido: true, actor: "dono" });
  assert.deepEqual(await decidir(outro.e, PEDIDO, true), { feito: false, motivo: "ja_decidido" });
  assert.deepEqual([outro.estado(), outro.emitidos], ["paga", []]);
  const devolvida = montar({ estado: "reembolso_pendente", actor: "dono" });
  assert.deepEqual(await decidir(devolvida.e, PEDIDO, true), { feito: true, aceite: true });
  assert.deepEqual(devolvida.emitidos.map((x) => x.payload["excepcao"]), ["cancelamento_aceite"]);
  assert.equal(await decidir(outro.e, ORDEM, true), null);
  // Recusar com o dinheiro ja por devolver dizia ao cliente o contrario do que aconteceu.
  const tarde = montar({ estado: "reembolso_pendente", actor: "dono" });
  assert.deepEqual(await decidir(tarde.e, PEDIDO, false), { feito: false, motivo: "ja_em_reembolso" });
  assert.deepEqual([tarde.decisoes, tarde.emitidos], [[], []]);
});

test("quem cancela, na leitura", () => {
  const pagamento = (situacao: string, recebidoMinor = 0n) => ({ situacao, recebidoMinor });
  for (const [encomenda, quem] of [
    [{ estado: "criada" }, "cliente"],
    [{ estado: "aguarda_pagamento", pagamento: pagamento("em_processamento") }, "cliente"],
    [{ estado: "aguarda_pagamento", pagamento: pagamento("recusado") }, "cliente"],
    [{ estado: "aguarda_pagamento", pagamento: pagamento("em_verificacao") }, null],
    [{ estado: "aguarda_pagamento", pagamento: pagamento("parcial", 1n) }, null],
    [{ estado: "paga" }, "loja"],
    [{ estado: "paga", cancelamentoPedido: PEDIDO }, "pedido"],
    [{ estado: "em_entrega" }, null],
    [{ estado: "pendente_confirmacao" }, null],
  ] as const) {
    assert.equal(quemCancela(encomenda), quem, JSON.stringify(encomenda, (_, v) => (typeof v === "bigint" ? "n" : v)));
  }
});

test("so o agente cancela, e so a loja decide", async () => {
  const nunca = (async () => assert.fail("nao devia abrir transaccao")) as never;
  const operacoes = operacoesDoCancelamento(nunca);
  const ctx = (kind: string) => ({ tenantId: TENANT, actor: { kind, id: "x" }, traceId: "t" }) as never;
  const recusado = { tipo: "erro", erro: "VALIDATION_ERROR" };
  for (const kind of ["dono", "ops", "sistema"]) {
    assert.deepEqual(await operacoes.cancelar(ctx(kind), ORDEM, CONTACTO), recusado, kind);
  }
  for (const kind of ["agente", "sistema"]) assert.deepEqual(await operacoes.decidir(ctx(kind), PEDIDO, true), recusado, kind);
  assert.deepEqual(await operacoes.cancelar(ctx("agente"), "x", CONTACTO), recusado);
});

test("a flag: so com 1, e sem ela nada se diz nem se faz", async () => {
  assert.equal(cancelamentoLigado({ COM_CANCELAMENTO: "1" }), true);
  for (const valor of [undefined, "", "0", "ligada"]) assert.equal(cancelamentoLigado({ COM_CANCELAMENTO: valor }), false);
  const encomenda = { orderId: ORDEM, estado: "paga", cancelamentoPedido: PEDIDO };
  const porta = {
    getOrder: async () => ({ tipo: "ok", valor: encomenda }),
    listOrders: async () => ({ tipo: "ok", valor: { itens: [encomenda] } }),
  };
  const ctx = {} as never;
  const sem = { operacoes: { porta } } as unknown as DependenciasDaApi;
  const com = { ...sem, cancelamento: {} } as unknown as DependenciasDaApi;
  const semNada = { orderId: ORDEM, estado: "paga" };
  assert.deepEqual(await obterEncomenda(ctx, { order_id: ORDEM }, sem), { tipo: "ok", valor: semNada });
  assert.deepEqual(await listarEncomendas(ctx, {}, com), {
    tipo: "ok",
    valor: { itens: [{ ...encomenda, cancelamento: "pedido" }] },
  });
  for (const rota of [api.cancelar, api.decidir]) {
    assert.deepEqual(await rota(ctx, {}, sem), { tipo: "erro", erro: "NOT_IMPLEMENTED" });
    assert.deepEqual(await rota(ctx, { order_id: 1, cancelamento_id: PEDIDO, aceite: "sim" }, com), CORPO_INVALIDO);
  }
});
