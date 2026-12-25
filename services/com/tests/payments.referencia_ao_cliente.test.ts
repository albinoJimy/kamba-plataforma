/**
 * A leitura da referência de pagamento de uma encomenda (KAM-284).
 *
 * O SQL corre contra a base em `db/tests/test_referencia_ao_cliente.py`; aqui
 * prova-se o que não depende dela: quem pode pedir, o que se recusa antes de
 * custar uma ligação, e a forma da resposta. Os números são fictícios (999).
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import type { Ctx } from "../src/port/index.ts";
import type { Leitura } from "../src/orders/cart.ts";
import {
  comoReferencia,
  referenciaDaEncomenda,
  SQL_REFERENCIA_DA_ENCOMENDA,
} from "../src/payments/referencia_ao_cliente.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const ORDEM = "0000000a-0000-4000-8000-000000000000";
const CONTACTO = "7c1d5e3a-2b4f-4a6c-8d0e-1f2a3b4c5d6e";
const COBRANCA = "cccccccc-cccc-4ccc-8ccc-cccccccccccc";

const AGENTE: Ctx = { tenantId: TENANT, actor: { kind: "agente", id: "evento-vendedor" }, traceId: "t" };

const LINHA = {
  order_id: ORDEM,
  estado: "aguarda_pagamento",
  contact_id: CONTACTO,
  charge_id: COBRANCA,
  referencia: "999000123",
  amount_minor: "2450000",
  currency: "AOA",
  valid_until: new Date("2026-12-03T13:30:00.000Z"),
  entidade: "09999",
  lido_em: new Date("2026-12-02T10:00:00.000Z"),
  provider: "proxypay",
  tentativa: 1,
  metodo: "referencia",
  instrucoes: null,
  meio_pagamento: "multicaixa_express",
  pago_minor: null,
  moeda: "AOA",
  numero_publico: "K7Q2M9XA",
};

function leitura(ctx: Ctx, linhas: readonly Record<string, unknown>[]) {
  const pedidos: { sql: string; parametros: readonly unknown[] }[] = [];
  const l = {
    ctx,
    repo: {
      tenantId: ctx.tenantId,
      async noTenant(sql: string, parametros: readonly unknown[] = []) {
        pedidos.push({ sql, parametros });
        return linhas;
      },
      async inserirNoTenant() {
        throw new Error("a leitura nao insere");
      },
    },
  } as unknown as Leitura;
  return { l, pedidos };
}

test("a referencia sai com os numeros da cobranca, a entidade com o zero a esquerda e o contacto sem telefone", async () => {
  const { l, pedidos } = leitura(AGENTE, [LINHA]);
  const r = await referenciaDaEncomenda(l, ORDEM.toUpperCase());
  assert.deepEqual(r, {
    tipo: "ok",
    valor: {
      orderId: ORDEM,
      numeroPublico: "K7Q2M9XA",
      estado: "aguarda_pagamento",
      contactId: CONTACTO,
      cobranca: {
        chargeId: COBRANCA,
        entidade: "09999",
        referencia: "999000123",
        valorMinor: 2_450_000n,
        currency: "AOA",
        validaAte: "2026-12-03T13:30:00.000Z",
        provider: "proxypay",
        tentativa: 1,
        metodo: "referencia",
        instrucoes: null,
      },
      meioPagamento: "multicaixa_express",
      pago: null,
      pagamento: null,
      lidoEm: "2026-12-02T10:00:00.000Z",
    },
  });
  // O identificador vai em minúsculas, e é o único parâmetro: o tenant põe-no o repo-base.
  assert.deepEqual(pedidos, [{ sql: SQL_REFERENCIA_DA_ENCOMENDA, parametros: [ORDEM] }]);
});

test("sem cobranca emitida, a encomenda sai com a cobranca a nulo, e o estado decide no AGR", () => {
  const semCobranca = { ...LINHA, charge_id: null, referencia: null, amount_minor: null, currency: null, valid_until: null, entidade: null };
  assert.equal(comoReferencia(semCobranca).cobranca, null);
  assert.equal(comoReferencia(semCobranca).estado, "aguarda_pagamento");
  // Uma conta sem entidade não se esconde: sai `null`, e o AGR recusa mandar a referência.
  assert.equal(comoReferencia({ ...LINHA, entidade: null }).cobranca?.entidade, null);
});

test("KAM-318: a cobranca manual sai sem referencia, com o provider, a tentativa e as instrucoes da conta", () => {
  const manual = {
    ...LINHA,
    referencia: null,
    entidade: null,
    provider: "manual",
    tentativa: 2,
    instrucoes: "Transfira para a conta 999 da loja.",
  };
  const cobranca = comoReferencia(manual).cobranca;
  assert.equal(cobranca?.referencia, null);
  assert.equal(cobranca?.provider, "manual");
  assert.equal(cobranca?.tentativa, 2);
  assert.equal(cobranca?.instrucoes, "Transfira para a conta 999 da loja.");
  // Sem instrucoes sai `null`, e e o AGR que recusa mandar texto vazio.
  assert.equal(comoReferencia({ ...manual, instrucoes: null }).cobranca?.instrucoes, null);
});

test("KAM-403: o que falta sai com os tres numeros, tambem depois de a cobranca expirar", () => {
  const parcial = {
    ...LINHA, charge_id: null, estado: "expirada", situacao: "expirado",
    recebido_minor: "40000", falta_minor: "60000", tentar_ate: new Date("2026-12-03T13:30:00.000Z"),
  };
  assert.deepEqual(comoReferencia(parcial).pagamento, {
    situacao: "expirado", recebidoMinor: 40_000n, faltaMinor: 60_000n, tentarAte: "2026-12-03T13:30:00.000Z",
  });
});

test("NOT_FOUND, sem ir a base: o actor que nao e o agente e o identificador que nao e UUID", async () => {
  for (const kind of ["dono", "sistema", "ops"] as const) {
    const { l, pedidos } = leitura({ ...AGENTE, actor: { kind, id: "x" } }, [LINHA]);
    assert.deepEqual(await referenciaDaEncomenda(l, ORDEM), { tipo: "erro", erro: "NOT_FOUND" }, kind);
    assert.equal(pedidos.length, 0, kind);
  }
  const { l, pedidos } = leitura(AGENTE, [LINHA]);
  assert.deepEqual(await referenciaDaEncomenda(l, "nao-e-uuid"), { tipo: "erro", erro: "NOT_FOUND" });
  assert.equal(pedidos.length, 0);
});

test("zero linhas (a de outro tenant pela RLS, ou a que nao existe) e NOT_FOUND", async () => {
  const { l } = leitura(AGENTE, []);
  assert.deepEqual(await referenciaDaEncomenda(l, ORDEM), { tipo: "erro", erro: "NOT_FOUND" });
});

test("o SQL so le a cobranca emitida com referencia (ou a manual), e a entidade da conta dessa cobranca", () => {
  const sql = SQL_REFERENCIA_DA_ENCOMENDA.replace(/\s+/g, " ");
  assert.match(sql, /c\.estado = 'emitida' AND \(c\.referencia IS NOT NULL OR c\.provider = 'manual'\)/);
  assert.match(sql, /a\.manual_instrucoes AS instrucoes/);
  assert.match(sql, /a\.tenant_id = c\.tenant_id AND a\.id = c\.account_id/);
  assert.match(sql, /o\.tenant_id = \$1 AND o\.id = \$2/);
  assert.doesNotMatch(sql, /phone|telefone|endpoint/i);
});

test("KAM-400: depois de paga, sai o que se recebeu, mesmo sem cobranca por pagar", () => {
  const paga = comoReferencia({ ...LINHA, estado: "paga", charge_id: null, pago_minor: "2450000" });
  assert.equal(paga.cobranca, null);
  assert.deepEqual(paga.pago, { valorMinor: 2_450_000n, currency: "AOA" });
});
