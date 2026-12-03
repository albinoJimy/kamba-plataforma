/**
 * O varrimento do prazo do dono (KAM-280), com as duas portas fingidas.
 *
 * O que só a base prova — a leitura atravessa tenants e só vê as `pendente`
 * vencidas — está no `db/tests_encomendas/test_prazo_do_dono.py`. Aqui mede-se a
 * volta: o limite que se pede à leitura, a classificação do que a expiração
 * devolve, que uma falha não pára as outras, e que a segunda volta não faz nada.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import {
  SQL_CONFIRMACAO_DO_DONO,
  SQL_PRAZOS_DO_DONO_VENCIDOS,
} from "../src/orders/consultas.ts";
import { MINUTOS_PARA_O_DONO } from "../src/orders/owner_confirmation.ts";
import type { CancelamentoPeloDono } from "../src/orders/owner_confirmation.ts";
import {
  JOB_DO_PRAZO_DO_DONO,
  LOTE_DO_PRAZO_DO_DONO,
  TransicaoDoPrazoFalhou,
  ctxDoPrazo,
  desfecho,
  varrerPrazosDoDono,
  type Desfecho,
  type PortaDoPrazo,
  type PrazoVencido,
} from "../src/orders/prazo_do_dono.ts";

const AGORA = new Date("2026-12-02T10:00:00.000Z");
const T1 = "11111111-1111-4111-8111-111111111111";
const T2 = "22222222-2222-4222-8222-222222222222";
const ID = "33333333-3333-4333-8333-333333333333";

function linha(id: string, tenant: string, minutosAtras: number) {
  return {
    id,
    tenant_id: tenant,
    version: 1,
    atualizado_at: new Date(AGORA.getTime() - minutosAtras * 60_000).toISOString(),
  };
}

/**
 * Encomendas em que o CAS da coluna ganha e a transicao nao encontra a
 * encomenda: o caso em que a coluna mudou e o estado nao.
 */
const ENCOMENDAS_QUE_NAO_TRANSITAM = {
  ctx: { tenantId: T1, actor: { kind: "sistema", id: "x" }, traceId: "t" },
  repo: {
    noTenant: async (sql: string) =>
      sql === SQL_CONFIRMACAO_DO_DONO
        ? [{ id: ID, numero_publico: "K-1", confirmacao_dono: "expirada", version: 1 }]
        : [],
  },
  emitir: { query: async () => ({ rows: [], rowCount: 0 }) },
};

const OK: CancelamentoPeloDono = {
  confirmacao: { tipo: "ok", orderId: "x", numeroPublico: "K-1", confirmacaoDono: "expirada", version: 1 },
  transicao: { tipo: "ok", estado: "cancelada" as never },
};

/** Uma base fingida: o que está `pendente` sai da leitura quando expira. */
function porta(
  linhas: Record<string, unknown>[],
  resposta: (p: PrazoVencido) => CancelamentoPeloDono | Error = () => OK,
) {
  const pedidos: { sql: string; params: readonly unknown[] }[] = [];
  const observados: [string, Desfecho][] = [];
  const pendentes = new Map(linhas.map((l) => [String(l["id"]), l]));
  const p: PortaDoPrazo = {
    semTenant: async (sql, params) => {
      pedidos.push({ sql, params });
      const limite = new Date(String(params[0])).getTime();
      return [...pendentes.values()].filter(
        (l) => new Date(String(l["atualizado_at"])).getTime() <= limite,
      );
    },
    noTenant: async <T>(v: PrazoVencido) => {
      const r = resposta(v);
      if (r instanceof Error) throw r;
      if (desfecho(r) === "expirada") pendentes.delete(v.orderId);
      return r as unknown as T;
    },
    agora: () => AGORA,
    observar: (v, d) => observados.push([v.orderId, d]),
  };
  return { p, pedidos, observados };
}

test("a leitura pede as vencidas há quinze minutos, com o lote", async () => {
  const { p, pedidos } = porta([]);
  await varrerPrazosDoDono(p);
  assert.equal(pedidos.length, 1);
  assert.equal(pedidos[0]?.sql, SQL_PRAZOS_DO_DONO_VENCIDOS);
  assert.deepEqual(pedidos[0]?.params, [
    new Date(AGORA.getTime() - MINUTOS_PARA_O_DONO * 60_000).toISOString(),
    LOTE_DO_PRAZO_DO_DONO,
  ]);
});

test("expira as vencidas de dois tenants e não toca na que ainda espera", async () => {
  const { p, observados } = porta([linha("a", T1, 20), linha("b", T2, 15), linha("c", T1, 14)]);
  const r = await varrerPrazosDoDono(p);
  assert.deepEqual(r, { lidas: 2, expiradas: 2, conflitos: 0, falhadas: 0 });
  assert.deepEqual(observados, [["a", "expirada"], ["b", "expirada"]]);
});

test("a segunda volta não faz nada", async () => {
  const { p } = porta([linha("a", T1, 20)]);
  assert.equal((await varrerPrazosDoDono(p)).expiradas, 1);
  assert.deepEqual(await varrerPrazosDoDono(p), { lidas: 0, expiradas: 0, conflitos: 0, falhadas: 0 });
});

test("uma falha conta e não pára as outras", async () => {
  const { p } = porta([linha("a", T1, 20), linha("b", T1, 30)], (v) =>
    v.orderId === "a" ? new Error("ligacao caiu") : OK,
  );
  assert.deepEqual(await varrerPrazosDoDono(p), { lidas: 2, expiradas: 1, conflitos: 0, falhadas: 1 });
});

test("a transição que falha depois da coluna lança dentro da transacção", async () => {
  let lancou = false;
  const p: PortaDoPrazo = {
    semTenant: async () => [linha(ID, T1, 20)],
    noTenant: async <T>(_v: PrazoVencido, trabalho: (e: never) => Promise<T>) => {
      try {
        return await trabalho(ENCOMENDAS_QUE_NAO_TRANSITAM as never);
      } catch (erro) {
        lancou = erro instanceof TransicaoDoPrazoFalhou;
        throw erro;
      }
    },
    agora: () => AGORA,
  };
  assert.deepEqual(await varrerPrazosDoDono(p), { lidas: 1, expiradas: 0, conflitos: 0, falhadas: 1 });
  assert.equal(lancou, true);
});

test("o desfecho distingue a expiração, o conflito e a falha", () => {
  assert.equal(desfecho(OK), "expirada");
  assert.equal(
    desfecho({ confirmacao: { tipo: "conflito", confirmacaoDono: "confirmada" }, transicao: null }),
    "conflito",
  );
  assert.equal(
    desfecho({ confirmacao: { tipo: "erro", erro: "NOT_FOUND" }, transicao: null }),
    "falhada",
  );
  assert.equal(desfecho({ ...OK, transicao: null }), "falhada");
  // Depois de a coluna ganhar o CAS, o conflito da transicao e uma anomalia.
  assert.equal(
    desfecho({ ...OK, transicao: { tipo: "conflito", estado: "cancelada" as never } }),
    "falhada",
  );
  assert.equal(
    desfecho({ ...OK, transicao: { tipo: "erro", erro: "NOT_FOUND" as never } }),
    "falhada",
  );
});

test("o registo diz que foi o sistema, por este job", () => {
  const ctx = ctxDoPrazo({ orderId: "a", tenantId: T1, version: 1, pedidoEm: AGORA });
  assert.deepEqual(ctx, {
    tenantId: T1,
    actor: { kind: "sistema", id: JOB_DO_PRAZO_DO_DONO },
    traceId: `${JOB_DO_PRAZO_DO_DONO}:a`,
  });
});
