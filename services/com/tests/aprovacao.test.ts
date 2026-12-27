/**
 * A resposta da loja a uma encomenda (KAM-432), com um duplo da base que lê o predicado das
 * instruções que importam.
 *
 * O que só a base prova (duas respostas ao mesmo tempo, os eventos no *outbox*, o isolamento) corre
 * em `db/tests_entrada/test_aprovacao.py`.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import { SQL_LER_DEFINICOES } from "@kamba/core-ts/definicoes";
import { SQL_TRANCAR_COBRANCA_DA_ENCOMENDA } from "@kamba/core-ts/pagamentos";

import * as api from "../src/api/aprovacao.ts";
import { CORPO_INVALIDO, type DependenciasDaApi } from "../src/api/comum.ts";
import {
  aprovacaoLigada,
  AprovacaoPorFazer,
  decidir,
  type MotivoDaRecusa,
  operacoesDaAprovacao,
  prazoDaAprovacao,
  SQL_ACEITAR,
  SQL_E_O_DONO,
  SQL_ENCOMENDA_A_APROVAR,
  SQL_POR_APROVAR,
} from "../src/aprovacao/index.ts";
import {
  SQL_ABRIR_CRIACAO,
  SQL_CONFIRMACAO_DO_DONO,
  SQL_DESFAZER_CRIACAO,
  SQL_EMITIR,
  SQL_FECHAR_CRIACAO,
  SQL_GRAFO,
  SQL_LER,
  SQL_TRANSITAR,
} from "../src/orders/consultas.ts";
import type { Encomendas } from "../src/orders/transition.ts";
import { repoBase } from "../src/repo-base/index.ts";
import {
  SQL_LER_OFERTA,
  SQL_LIBERTAR,
  SQL_LIVRES_POR_PONTO,
  SQL_RESERVAR,
  SQL_TRANCAR_PARA_LIBERTAR,
} from "../src/reservations/consultas.ts";

const TENANT = "11111111-1111-4111-8111-111111111111";
const DONO = "22222222-2222-4222-8222-222222222222";
const ORDEM = "33333333-3333-4333-8333-333333333333";
const AGORA = new Date("2026-12-27T10:00:00Z");

interface Inicial {
  estado?: string;
  confirmacao?: string;
  causa?: string | null;
  stock?: number;
  existe?: boolean;
}

function montar(inicial: Inicial = {}) {
  let estado = inicial.estado ?? "criada";
  let confirmacao = inicial.confirmacao ?? "pendente";
  let version = 1;
  let causa: unknown = inicial.causa ?? null;
  const stock = inicial.stock ?? 10;
  const vistas: string[] = [];
  const emitidos: { tipo: string; payload: Record<string, unknown> }[] = [];
  const auditadas: (readonly unknown[])[] = [];
  let reservas = 0;
  const linha = () => ({
    id: ORDEM,
    numero_publico: "ABCD2345",
    estado,
    version,
    confirmacao_dono: confirmacao,
    lines_snapshot: [{ sku: "arroz", nome: "Arroz", qty: 2, preco_minor: "75000" }],
    prazo_reserva_min: null,
    total_minor: "150000",
    currency: "AOA",
    causa,
  });
  const uma = (r: Record<string, unknown> | null) => ({ rows: r === null ? [] : [r], rowCount: r === null ? 0 : 1 });
  const cliente = {
    async query(sql: string, valores: readonly unknown[] = []) {
      vistas.push(sql);
      switch (sql) {
        case SQL_TRANCAR_COBRANCA_DA_ENCOMENDA:
        case SQL_ABRIR_CRIACAO:
        case SQL_DESFAZER_CRIACAO:
        case SQL_FECHAR_CRIACAO:
          return uma({});
        case SQL_ENCOMENDA_A_APROVAR:
          return uma(inicial.existe === false ? null : linha());
        case SQL_LER:
          return uma(linha());
        case SQL_ACEITAR:
          if (confirmacao !== "pendente") return uma(null);
          confirmacao = "confirmada";
          return uma({ id: ORDEM });
        case SQL_CONFIRMACAO_DO_DONO:
          if (confirmacao !== valores[3]) return uma(null);
          confirmacao = String(valores[2]);
          return uma(linha());
        case SQL_GRAFO:
          return { rows: [{ de: "criada", para: "cancelada", flag: null }], rowCount: 1 };
        case SQL_TRANSITAR:
          estado = String(valores[4]);
          version += 1;
          return uma(linha());
        case SQL_LER_OFERTA:
          return uma({ sku: "arroz", stock_modo: "exacto", stock_quantidade: stock });
        case SQL_RESERVAR:
          return uma(
            Number(valores[2]) <= stock
              ? { sku: "arroz", stock_modo: "exacto", stock_quantidade: stock, stock_reservada: 2 }
              : null,
          );
        case SQL_TRANCAR_PARA_LIBERTAR:
        case SQL_LIBERTAR:
          return uma(null);
        case SQL_EMITIR:
          emitidos.push({ tipo: `${valores[0]}@${valores[1]}`, payload: JSON.parse(String(valores[5])) });
          return uma({ event_id: "e" });
      }
      if (/^\s*INSERT INTO platform\.order_state_log\b/.test(sql)) {
        causa = valores.find((v) => typeof v === "string" && /dono_recusa|aceite_sem_stock/.test(v));
        return uma(null);
      }
      if (/platform\.audit_append\(/.test(sql)) {
        auditadas.push(valores);
        return uma(null);
      }
      if (/^\s*INSERT INTO platform\.stock_reservations\b/.test(sql)) {
        reservas += 1;
        return uma({ id: "r", line_no: 0, sku: "arroz", qty: 2, estado: "activa", expira_at: "x", version: 1 });
      }
      if (sql === SQL_LIVRES_POR_PONTO) return uma(null);
      throw new Error(`o duplo nao conhece esta instrucao: ${sql.slice(0, 160)}`);
    },
  };
  const e: Encomendas = {
    ctx: { tenantId: TENANT, actor: { kind: "dono", id: DONO }, traceId: "t" },
    repo: repoBase(cliente as never, TENANT, "m"),
    emitir: cliente as never,
    agora: () => AGORA,
  };
  return { e, cliente, vistas, emitidos, auditadas, estado: () => estado, confirmacao: () => confirmacao, reservas: () => reservas };
}

test("aceitar: fica confirmada, reserva e pede a cobranca uma so vez", async () => {
  const b = montar();
  assert.deepEqual(await decidir(b.e, ORDEM, { recusa: null }, true), {
    numeroPublico: "ABCD2345",
    desfecho: "aceite",
    mudou: true,
  });
  assert.equal(b.vistas[0], SQL_TRANCAR_COBRANCA_DA_ENCOMENDA, "a tranca da cobranca vem primeiro");
  assert.deepEqual([b.estado(), b.confirmacao(), b.reservas()], ["criada", "confirmada", 1]);
  assert.deepEqual(b.emitidos, [{ tipo: "order.owner_confirmed@1", payload: { order_id: ORDEM } }]);
  assert.equal(b.auditadas.length, 1);
  // O mesmo botao outra vez, e o «nao» que chega depois do «sim»: ficou a primeira.
  for (const recusa of [null, "outro"] as const) {
    assert.deepEqual(await decidir(b.e, ORDEM, { recusa }, true), {
      numeroPublico: "ABCD2345",
      desfecho: "aceite",
      mudou: false,
    });
  }
  assert.deepEqual([b.emitidos.length, b.reservas(), b.auditadas.length], [1, 1, 1]);
});

test("aceitar sem stock: cancela com a razao, e nao se cobra", async () => {
  const b = montar({ stock: 1 });
  assert.equal((await decidir(b.e, ORDEM, { recusa: null }, true))?.desfecho, "sem_stock");
  assert.equal(b.estado(), "cancelada");
  assert.ok(b.vistas.includes(SQL_DESFAZER_CRIACAO), "as linhas ja reservadas desfazem-se");
  assert.deepEqual(b.emitidos, [
    { tipo: "order.cancelled@1", payload: { order_id: ORDEM, motivo: "aceite_sem_stock" } },
  ]);
  assert.deepEqual(await decidir(b.e, ORDEM, { recusa: null }, true), {
    numeroPublico: "ABCD2345",
    desfecho: "sem_stock",
    mudou: false,
  });
});

test("recusar: cancela com a causa de cada motivo", async () => {
  for (const [recusa, motivo] of [
    ["sem_stock", "dono_recusa_sem_stock"],
    ["loja_fechada", "dono_recusa_loja_fechada"],
    ["entrega", "dono_recusa_entrega"],
    ["outro", "dono_recusa"],
  ] as const satisfies readonly (readonly [MotivoDaRecusa, string])[]) {
    const b = montar();
    assert.equal((await decidir(b.e, ORDEM, { recusa }, true))?.desfecho, "recusada");
    assert.deepEqual([b.estado(), b.confirmacao(), b.reservas()], ["cancelada", "recusada", 0]);
    assert.deepEqual(b.emitidos, [{ tipo: "order.cancelled@1", payload: { order_id: ORDEM, motivo } }]);
  }
});

test("a que ja nao espera diz como ficou e nao muda; a que nunca esperou nao existe", async () => {
  for (const [inicial, desfecho] of [
    [{ estado: "aguarda_pagamento", confirmacao: "confirmada" }, "aceite"],
    [{ estado: "cancelada", confirmacao: "confirmada", causa: "cliente_desiste" }, "cancelada"],
    [{ estado: "expirada", confirmacao: "confirmada", causa: "ttl" }, "cancelada"],
    [{ estado: "cancelada", confirmacao: "expirada", causa: "ttl" }, "expirada"],
    [{ estado: "cancelada", confirmacao: "pendente", causa: "cliente_desiste" }, "cancelada"],
  ] as const) {
    const b = montar(inicial);
    assert.deepEqual(await decidir(b.e, ORDEM, { recusa: null }, true), {
      numeroPublico: "ABCD2345",
      desfecho,
      mudou: false,
    });
    assert.deepEqual(b.emitidos, []);
  }
  assert.equal(await decidir(montar({ confirmacao: "nao_aplicavel" }).e, ORDEM, { recusa: null }, true), null);
  assert.equal(await decidir(montar({ existe: false }).e, ORDEM, { recusa: null }, true), null);
});

test("o que nao se consegue gravar desfaz tudo", async () => {
  const b = montar();
  const repo = { ...b.e.repo, noTenant: async (sql: string, v: readonly unknown[]) => (sql === SQL_ACEITAR ? [] : b.e.repo.noTenant(sql, v)) };
  await assert.rejects(decidir({ ...b.e, repo: repo as never }, ORDEM, { recusa: null }, true), AprovacaoPorFazer);
});

test("so o dono responde: o assistente so em nome de quem o e agora", async () => {
  const chamadas: unknown[] = [];
  const comTenant = async (_t: string, trabalho: (c: never) => Promise<unknown>) =>
    await trabalho({
      query: async (sql: string, valores: readonly unknown[]) => {
        if (sql === SQL_E_O_DONO) return { rows: valores[1] === DONO ? [{ contact_id: DONO }] : [], rowCount: 1 };
        if (sql === SQL_POR_APROVAR) {
          chamadas.push(valores);
          return {
            rows: [
              {
                id: ORDEM,
                numero_publico: "ABCD2345",
                total_minor: "150000",
                currency: "AOA",
                entrega_modo: "levantamento",
                lines_snapshot: [{ sku: "arroz", nome: "Arroz", qty: 2, preco_minor: "75000" }],
                criado_at: AGORA,
                confirmacao_dono_ate: new Date("2026-12-27T22:00:00Z"),
              },
            ],
            rowCount: 1,
          };
        }
        return { rows: [{ medusa_merchant_id: "m", medusa_publishable_key_id: "k", id: "m" }], rowCount: 1 };
      },
    } as never);
  const ops = operacoesDaAprovacao(comTenant as never);
  const ctx = (kind: string) => ({ tenantId: TENANT, actor: { kind, id: "x" }, traceId: "t" }) as never;
  for (const [quem, contacto, tipo] of [
    ["dono", undefined, "ok"],
    ["ops", undefined, "ok"],
    ["agente", DONO, "ok"],
    ["agente", ORDEM, "NOT_FOUND"],
    ["agente", undefined, "VALIDATION_ERROR"],
    ["agente", "nao-e-uuid", "VALIDATION_ERROR"],
    ["sistema", DONO, "VALIDATION_ERROR"],
  ] as const) {
    const r = await ops.porAprovar(ctx(quem), contacto);
    assert.equal(r.tipo === "erro" ? r.erro : r.tipo, tipo, `${quem} ${contacto}`);
  }
  const r = await ops.porAprovar(ctx("dono"));
  assert.equal(r.tipo, "ok");
  assert.deepEqual(r.tipo === "ok" ? r.valor : null, [
    {
      orderId: ORDEM,
      numeroPublico: "ABCD2345",
      totalMinor: 150_000n,
      currency: "AOA",
      entregaModo: "levantamento",
      linhas: [{ nome: "Arroz", qty: 2 }],
      criadoAt: "2026-12-27T10:00:00.000Z",
      ate: "2026-12-27T22:00:00.000Z",
    },
  ]);
});

test("o prazo: so espera a loja que escolheu aceitar, ou a encomenda com artigo a confirmar", async () => {
  const com = (definicoes: Record<string, unknown>) =>
    ({
      ctx: { tenantId: TENANT },
      // Pelo repo-base: a porta do `emitir` recusa leituras, e a criação inteira caía com 500.
      repo: {
        noTenant: async (sql: string) => {
          assert.equal(sql, SQL_LER_DEFINICOES);
          return Object.entries(definicoes).map(([chave, valor]) => ({ chave, valor, versao: 1 }));
        },
      },
    }) as never;
  const aos = (m: number) => new Date(AGORA.getTime() + m * 60_000);
  assert.equal(await prazoDaAprovacao(com({}), false, AGORA), null);
  assert.equal(await prazoDaAprovacao(com({ "encomendas.aprovacao_prazo_min": 60 }), false, AGORA), null);
  assert.deepEqual(await prazoDaAprovacao(com({}), true, AGORA), aos(720));
  assert.deepEqual(
    await prazoDaAprovacao(com({ "encomendas.aprovar": true, "encomendas.aprovacao_prazo_min": 60 }), false, AGORA),
    aos(60),
  );
});

test("as rotas validam o corpo, e a flag so decide as que nascem", async () => {
  const pedidos: unknown[] = [];
  const deps = {
    aprovacao: {
      porAprovar: async (_c: unknown, contacto: unknown) => {
        pedidos.push(["porAprovar", contacto]);
        return { tipo: "ok", valor: [] };
      },
      decidir: async (_c: unknown, ...resto: unknown[]) => void pedidos.push(resto),
    },
  } as unknown as DependenciasDaApi;
  const ctx = {} as never;
  assert.deepEqual(await api.porAprovar(ctx, { contact_id: DONO }, deps), { tipo: "ok", valor: { itens: [] } });
  await api.decidir(ctx, { order_id: ORDEM, aceite: true }, deps);
  await api.decidir(ctx, { order_id: ORDEM, aceite: false }, deps);
  await api.decidir(ctx, { order_id: ORDEM, aceite: false, motivo: "entrega", contact_id: DONO }, deps);
  assert.deepEqual(pedidos, [
    ["porAprovar", DONO],
    [ORDEM, null, undefined],
    [ORDEM, "outro", undefined],
    [ORDEM, "entrega", DONO],
  ]);
  for (const mau of [{}, { order_id: ORDEM }, { order_id: ORDEM, aceite: "sim" }, { order_id: ORDEM, aceite: false, motivo: "x" }]) {
    assert.equal(await api.decidir(ctx, mau, deps), CORPO_INVALIDO);
  }
  assert.equal(await api.porAprovar(ctx, { contact_id: 1 }, deps), CORPO_INVALIDO);
  for (const rota of [api.porAprovar, api.decidir]) {
    assert.deepEqual(await rota(ctx, { order_id: ORDEM, aceite: true }, {} as DependenciasDaApi), {
      tipo: "erro",
      erro: "NOT_IMPLEMENTED",
    });
  }
  assert.deepEqual(["1", " 1 ", "true", undefined].map((v) => aprovacaoLigada({ COM_APROVACAO_DO_DONO: v })), [true, true, false, false]);
});
