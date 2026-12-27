/**
 * O cancelamento das encomendas sem referência (KAM-289, 2A), com um duplo da
 * base que lê o predicado das instruções que importam.
 *
 * O que só a base prova — a leitura atravessa tenants e não vê as que têm
 * cobrança, e a tranca serializa o cancelamento com o `INSERT` da cobrança, nas
 * duas ordens — está no `db/tests_encomendas/test_sem_referencia.py` e no
 * `db/tests_pagamentos/test_servico_pay.py`. Aqui mede-se a ordem (a tranca
 * antes de tudo), o que se decide com cada leitura e a volta.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import {
  MOTIVO_SEM_REFERENCIA,
  FOLGA_DA_EXPIRACAO_MS,
  SQL_TRANCAR_COBRANCA_DA_ENCOMENDA,
} from "@kamba/core-ts/pagamentos";

import {
  SQL_COBRANCA_DA_ENCOMENDA_EXISTE,
  SQL_EMITIR,
  SQL_ENCOMENDAS_SEM_REFERENCIA,
  SQL_GRAFO,
  SQL_LER,
  SQL_TRANSITAR,
} from "../src/orders/consultas.ts";
import {
  LOTE_SEM_REFERENCIA,
  LibertacaoSemReferenciaFalhou,
  cancelarSemReferencia,
  ctxSemReferencia,
  varrerSemReferencia,
  type DesfechoSemReferencia,
  type PortaSemReferencia,
  type SemReferencia,
} from "../src/orders/sem_referencia.ts";
import type { Encomendas } from "../src/orders/transition.ts";
import { repoBase } from "../src/repo-base/index.ts";
import { SQL_DEVOLVER_STOCK, SQL_LIBERTAR, SQL_TRANCAR_PARA_LIBERTAR } from "../src/reservations/consultas.ts";

const AGORA = new Date("2026-12-03T10:15:00.000Z");
const TENANT = "11111111-1111-4111-8111-111111111111";
const ORDEM = "33333333-3333-4333-8333-333333333333";

interface Inicial {
  estado?: string;
  confirmacaoDono?: string;
  comCobranca?: boolean;
  conflito?: boolean;
  criadoAt?: Date;
  prazoReservaMin?: number | null;
  /** O contador de reservados já não chega: o `SQL_DEVOLVER_STOCK` casa zero. */
  stockDivergente?: boolean;
}

function encomendas(inicial: Inicial = {}) {
  const vistas: { sql: string; valores: readonly unknown[] }[] = [];
  let estado = inicial.estado ?? "criada";
  let version = 1;
  const reservas = [{ id: "r-0", line_no: 0, sku: "arroz-5kg", qty: 2, estado: "ativa", motivo: null as string | null }];
  const registos: (readonly unknown[])[] = [];
  const emitidos: (readonly unknown[])[] = [];
  const linha = () => ({
    id: ORDEM,
    numero_publico: "K-1",
    estado,
    version,
    total_minor: "150000",
    currency: "AOA",
    expira_at: null,
    paga_via: null,
    entrega_confirmada_por: null,
    confirmacao_dono: inicial.confirmacaoDono ?? "nao_aplicavel",
    criado_at: inicial.criadoAt ?? new Date(AGORA.getTime() - 48 * 60 * 60_000),
    prazo_reserva_min: inicial.prazoReservaMin ?? null,
  });
  const cliente = {
    async query(sql: string, valores: readonly unknown[] = []) {
      vistas.push({ sql, valores });
      if (sql === SQL_TRANCAR_COBRANCA_DA_ENCOMENDA) return { rows: [{}], rowCount: 1 };
      if (sql === SQL_COBRANCA_DA_ENCOMENDA_EXISTE) {
        return inicial.comCobranca ? { rows: [{ id: "c-1" }], rowCount: 1 } : { rows: [], rowCount: 0 };
      }
      if (sql === SQL_LER) return { rows: [linha()], rowCount: 1 };
      if (sql === SQL_GRAFO) {
        return { rows: [{ de: "criada", para: "cancelada", flag: null }], rowCount: 1 };
      }
      if (sql === SQL_TRANSITAR) {
        const [, , v, de, para] = valores;
        if (inicial.conflito || v !== version || de !== estado) return { rows: [], rowCount: 0 };
        estado = String(para);
        version += 1;
        return { rows: [linha()], rowCount: 1 };
      }
      if (/^\s*INSERT INTO platform\.order_state_log\b/.test(sql)) {
        registos.push(valores);
        return { rows: [], rowCount: 1 };
      }
      if (sql === SQL_EMITIR) {
        emitidos.push(valores);
        return { rows: [{ event_id: "e" }], rowCount: 1 };
      }
      if (sql === SQL_TRANCAR_PARA_LIBERTAR) return { rows: [], rowCount: 0 };
      if (sql === SQL_LIBERTAR) {
        const mudadas = reservas.filter((r) => r.estado === "ativa");
        for (const r of mudadas) {
          r.estado = "libertada";
          r.motivo = String(valores[2]);
        }
        return { rows: mudadas.map((r) => ({ ...r, expira_at: "x", confirmada_at: null, version: 2 })), rowCount: mudadas.length };
      }
      if (sql === SQL_DEVOLVER_STOCK) {
        return inicial.stockDivergente ? { rows: [], rowCount: 0 } : { rows: [{ sku: valores[1] }], rowCount: 1 };
      }
      throw new Error(`o duplo nao conhece esta instrucao: ${sql.slice(0, 100)}`);
    },
  };
  const e: Encomendas = {
    ctx: ctxSemReferencia({ orderId: ORDEM, tenantId: TENANT }),
    repo: repoBase(cliente as never, TENANT, "m"),
    emitir: cliente as never,
    agora: () => AGORA,
  };
  return {
    e,
    vistas,
    reservas,
    registos,
    emitidos,
    get estado() {
      return estado;
    },
  };
}

test("a tranca da encomenda vem antes de qualquer leitura, com o order_id", async () => {
  const b = encomendas();
  await cancelarSemReferencia(b.e, ORDEM);
  assert.equal(b.vistas[0]?.sql, SQL_TRANCAR_COBRANCA_DA_ENCOMENDA);
  assert.deepEqual(b.vistas[0]?.valores, [ORDEM]);
  assert.equal(b.vistas[1]?.sql, SQL_COBRANCA_DA_ENCOMENDA_EXISTE);
});

test("sem cobranca: cancelada com o motivo sem_referencia, e a reserva libertada", async () => {
  const b = encomendas();
  assert.equal(await cancelarSemReferencia(b.e, ORDEM), "cancelada");
  assert.equal(b.estado, "cancelada");
  assert.equal(b.reservas[0]?.estado, "libertada");
  assert.equal(b.reservas[0]?.motivo, "cancelada");
  assert.ok(b.registos[0]?.includes(MOTIVO_SEM_REFERENCIA), "a causa do registo");
  assert.ok(JSON.stringify(b.emitidos).includes(MOTIVO_SEM_REFERENCIA), "o motivo do order.cancelled");
  assert.ok(JSON.stringify(b.emitidos).includes("order.cancelled"));
});

test("com cobranca (o servico de pagamentos ganhou a tranca): nao se toca", async () => {
  const b = encomendas({ comCobranca: true });
  assert.equal(await cancelarSemReferencia(b.e, ORDEM), "com_cobranca");
  assert.equal(b.estado, "criada");
  assert.equal(b.reservas[0]?.estado, "ativa");
  assert.equal(b.vistas.some((v) => v.sql === SQL_TRANSITAR), false);
});

test("ja nao criada, ou a espera do dono: fora", async () => {
  for (const inicial of [{ estado: "cancelada" }, { estado: "aguarda_pagamento" }, { confirmacaoDono: "pendente" }]) {
    const b = encomendas(inicial);
    assert.equal(await cancelarSemReferencia(b.e, ORDEM), "fora", JSON.stringify(inicial));
    assert.equal(b.vistas.some((v) => v.sql === SQL_LIBERTAR), false);
  }
});

test("o prazo que se esticou depois da leitura do lote: fora (KAM-398)", async () => {
  const minutosDesde = (n: number) => new Date(AGORA.getTime() - n * 60_000);
  for (const [prazoReservaMin, idade, desfecho] of [
    [4320, 45, "fora"],
    [30, 44, "fora"],
    [30, 45, "cancelada"],
    [null, 1454, "fora"],
    [null, 1455, "cancelada"],
  ] as const) {
    const b = encomendas({ criadoAt: minutosDesde(idade), prazoReservaMin });
    assert.equal(await cancelarSemReferencia(b.e, ORDEM), desfecho, `${prazoReservaMin} ${idade}`);
  }
});

test("o CAS perde: conflito, e nada se liberta", async () => {
  const b = encomendas({ conflito: true });
  assert.equal(await cancelarSemReferencia(b.e, ORDEM), "conflito");
  assert.equal(b.vistas.some((v) => v.sql === SQL_LIBERTAR), false);
});

test("a reserva que nao volta lanca, para a transaccao desfazer o cancelamento", async () => {
  const b = encomendas({ stockDivergente: true });
  await assert.rejects(cancelarSemReferencia(b.e, ORDEM), LibertacaoSemReferenciaFalhou);
});

function porta(linhas: Record<string, unknown>[], resposta: (p: SemReferencia) => DesfechoSemReferencia | Error) {
  const pedidos: { sql: string; params: readonly unknown[] }[] = [];
  const observados: [string, DesfechoSemReferencia][] = [];
  const p: PortaSemReferencia = {
    semTenant: async (sql, params) => {
      pedidos.push({ sql, params });
      return linhas;
    },
    noTenant: async <T>(v: SemReferencia) => {
      const r = resposta(v);
      if (r instanceof Error) throw r;
      return r as unknown as T;
    },
    agora: () => AGORA,
    observar: (v, d) => observados.push([v.orderId, d]),
  };
  return { p, pedidos, observados };
}

test("a leitura leva a folga, e o prazo de cada encomenda soma-se na base", async () => {
  const { p, pedidos } = porta([], () => "cancelada");
  await varrerSemReferencia(p);
  assert.equal(pedidos[0]?.sql, SQL_ENCOMENDAS_SEM_REFERENCIA);
  assert.deepEqual(pedidos[0]?.params, [
    new Date(AGORA.getTime() - 15 * 60_000).toISOString(),
    LOTE_SEM_REFERENCIA,
  ]);
  assert.equal(FOLGA_DA_EXPIRACAO_MS, 15 * 60_000);
  assert.match(SQL_ENCOMENDAS_SEM_REFERENCIA, /make_interval\(mins => coalesce\(o\.prazo_reserva_min, 1440\)\)/);
});

test("uma falha conta e nao para as outras; os outros desfechos nao sao falhas", async () => {
  const linhas = ["a", "b", "c", "d"].map((id) => ({ id, tenant_id: TENANT }));
  const { p, observados } = porta(linhas, (v) =>
    v.orderId === "a" ? new Error("ligacao caiu") : v.orderId === "b" ? "com_cobranca" : v.orderId === "c" ? "conflito" : "cancelada",
  );
  assert.deepEqual(await varrerSemReferencia(p), { lidas: 4, canceladas: 1, falhadas: 1 });
  assert.deepEqual(observados, [["a", "falhada"], ["b", "com_cobranca"], ["c", "conflito"], ["d", "cancelada"]]);
});
