/** A gestão das vendas (KAM-411): a porta HTTP dela, e quando já não se mexe numa encomenda. O resto prova-se na base. */

import assert from "node:assert/strict";
import { test } from "node:test";

import { Logger } from "@kamba/core-ts/logger";

import type { OperacoesDoCom } from "../src/adapters/registo_proprio/index.ts";
import { CABECALHO_INTERNO, CABECALHO_TENANT } from "../src/api/interna.ts";
import { createApp } from "../src/app.ts";
import { recusaDeCorrigir, recusaDeProlongar, recusaPorEstado } from "../src/gestao/encomenda.ts";
import { gestaoLigada, type OperacoesDaGestao } from "../src/gestao/index.ts";
import { ok } from "../src/port/index.ts";

const UUID = "0000000a-0000-4000-8000-000000000000";
const CREDENCIAL = "a-credencial-do-com";

function montar(ligada = true) {
  const pedidos: unknown[][] = [];
  const gestao = new Proxy({}, {
    get: (_, nome) => async (_ctx: unknown, ...resto: unknown[]) => {
      pedidos.push([nome, ...resto]);
      return ok({});
    },
  }) as OperacoesDaGestao;
  const log = new Logger("com", { destino: { write: () => true } });
  const app = createApp(log, { log, credencial: CREDENCIAL, operacoes: {} as OperacoesDoCom, ...(ligada ? { gestao } : {}) });
  const pedir = async (rota: string, corpo: object) =>
    (
      await app.request(`/internal/${rota}`, {
        method: "POST",
        headers: { [CABECALHO_INTERNO]: CREDENCIAL, [CABECALHO_TENANT]: UUID },
        body: JSON.stringify({ ...corpo, actor: { kind: "dono", id: UUID }, trace_id: "t" }),
      })
    ).status;
  return { pedir, pedidos };
}

const DELA = { order_id: UUID };
const PROPOR = { ...DELA, motivo: "outro", linhas: [{ sku: "s", qty: 2 }] };
const DEVOLVER = { ...DELA, motivo: "outro", valor_minor: "150", maximo_minor: "900" };
const PRAZO = "2026-12-27T10:00:00.000Z";
const RESPONDER = { correccao_id: UUID, contact_id: UUID, aceite: true };

test("só «1» liga a flag, e sem ela nenhuma rota existe", async () => {
  assert.deepEqual([undefined, "0", "ligada", " 1 "].map((v) => gestaoLigada({ COM_PAINEL_DE_GESTAO: v })), [false, false, false, true]);
  const { pedir } = montar(false);
  for (const [rota, corpo] of [
    ["active-reservations", {}], ["release-reservation", DELA], ["extend-reservation", { ...DELA, horas: 6, prazo: PRAZO }], ["propose-correction", PROPOR],
    ["withdraw-correction", { correccao_id: UUID }], ["answer-correction", RESPONDER], ["order-corrections", DELA],
    ["request-partial-refund", DEVOLVER], ["lost-sales", {}], ["customer-record", DELA],
  ] as const) {
    assert.equal(await pedir(rota, corpo), 501, rota);
  }
});

test("um corpo mal formado não chega à operação", async () => {
  const { pedir, pedidos } = montar();
  const maus: readonly (readonly [string, object])[] = [
    ["release-reservation", {}], ["extend-reservation", DELA], ["extend-reservation", { ...DELA, horas: "6", prazo: PRAZO }],
    ["extend-reservation", { ...DELA, horas: 6 }], ["extend-reservation", { ...DELA, horas: 6, prazo: "x" }],
    ["request-partial-refund", { ...DEVOLVER, maximo_minor: null }],
    ["withdraw-correction", {}], ["order-corrections", {}], ["customer-record", {}],
    ["answer-correction", { ...RESPONDER, aceite: "sim" }], ["answer-correction", { correccao_id: UUID, aceite: true }],
    ["propose-correction", { ...PROPOR, motivo: "constructor" }], ["propose-correction", { ...PROPOR, linhas: "s" }],
    ["propose-correction", { ...PROPOR, linhas: [null] }], ["propose-correction", { ...PROPOR, linhas: [{ sku: "s", qty: 1e9 }] }],
    ["propose-correction", { ...PROPOR, entrega: { modo: "entrega" } }], ["propose-correction", { ...PROPOR, entrega: { modo: "rua" } }],
    ["propose-correction", { ...PROPOR, entrega: { modo: "levantamento", ponto_id: 1 } }],
    ["request-partial-refund", { ...DEVOLVER, valor_minor: "1,5" }], ["request-partial-refund", { ...DEVOLVER, motivo: "porque sim" }],
  ];
  for (const [rota, corpo] of maus) assert.equal(await pedir(rota, corpo), 400, `${rota} ${JSON.stringify(corpo)}`);
  assert.deepEqual(pedidos, []);
});

test("a entrega vai como a loja a pediu, e ausente fica como está", async () => {
  const { pedir, pedidos } = montar();
  const base = { motivo: "outro", linhas: [{ sku: "s", qty: 2 }] };
  for (const entrega of [undefined, null, { modo: "levantamento" }, { modo: "levantamento", ponto_id: UUID }, { modo: "entrega", zona_id: UUID }]) {
    assert.equal(await pedir("propose-correction", { ...PROPOR, entrega }), 200);
  }
  assert.deepEqual(pedidos.map((p) => p[2]), [
    { ...base, entrega: undefined }, { ...base, entrega: undefined }, { ...base, entrega: { modo: "levantamento" } },
    { ...base, entrega: { modo: "levantamento", pontoId: UUID } }, { ...base, entrega: { modo: "entrega", zonaId: UUID } },
  ]);
});

test("não se mexe no que está pago, a ser pago, a caminho ou fechado", () => {
  const por = (extra: object) => recusaPorEstado({ estado: "aguarda_pagamento", ...extra });
  for (const estado of ["criada", "aguarda_pagamento"]) assert.equal(por({ estado }), null);
  for (const estado of ["paga", "em_entrega", "entrega_falhada", "entregue", "em_disputa"]) assert.equal(por({ estado }), "ja_paga");
  for (const estado of ["expirada", "cancelada", "reembolso_pendente", "reembolsada"]) assert.equal(por({ estado }), "ja_fechada");
  assert.equal(por({ estado: "pendente_confirmacao" }), "em_verificacao");
  assert.equal(por({ cobranca_estado: "pendente_confirmacao" }), "em_verificacao");
  for (const entrega_estado of ["em_transito", "entregue"]) assert.equal(por({ entrega_estado }), "em_entrega");
  assert.equal(por({ cobranca_com_recebido: true }), "com_recebido");
  assert.equal(recusaDeProlongar({ estado: "paga" }), "ja_paga");
});

test("a que a loja ainda não aceitou não se corrige: a proposta não parava o prazo da resposta", () => {
  assert.equal(recusaDeCorrigir({ estado: "criada", confirmacao_dono: "pendente" }), "por_aceitar");
  for (const confirmacao_dono of ["nao_aplicavel", "confirmada"]) {
    assert.equal(recusaDeCorrigir({ estado: "criada", confirmacao_dono }), null);
  }
  assert.equal(recusaDeCorrigir({ estado: "cancelada", confirmacao_dono: "pendente" }), "ja_fechada");
});
