/**
 * O processo do anfitrião do HND (KAM-333, critério 9): uma ligação por
 * pedido, devolvida mesmo quando o pedido falha, e o tecto de uma abertura no
 * Chatwoot abaixo do `TIMEOUT_DO_HND_S` do AGR.
 *
 * O tecto do AGR lê-se do `servico.py` e não de uma constante daqui: o oráculo
 * fica fora do alvo. E mede-se pela ligação, não pela constante — um Chatwoot
 * que nunca responde tem de devolver a passagem `degraded` antes desse tecto.
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { afterEach, test } from "node:test";

import { MetricasDoHnd } from "@kamba/core-ts/hnd";
import type pg from "pg";

import { ESPERA_POR_CHAMADA_MS, type Portas, montagem } from "../src/hnd_servidor.ts";

const T = "11111111-1111-4111-8111-111111111111";
const V = "33333333-3333-4333-8333-333333333333";
const PEDIDO = {
  tenantId: T,
  contactId: "22222222-2222-4222-8222-222222222222",
  conversationId: V,
  handoffId: "44444444-4444-4444-8444-444444444444",
  motivo: "m",
  resumo: "r",
};

/** O `TIMEOUT_DO_HND_S` do AGR, lido do código dele. */
function tectoDoAgrMs(): number {
  const fonte = readFileSync(new URL("../../agr/src/kamba_agr/handoff/servico.py", import.meta.url), "utf8");
  const m = /^TIMEOUT_DO_HND_S: Final = ([\d.]+)$/m.exec(fonte);
  assert.ok(m, "TIMEOUT_DO_HND_S nao encontrado no servico.py do AGR");
  return Number(m[1]) * 1000;
}

/** Uma ligação que responde ao `openHandoff` com uma linha nova e uma conta. */
function ligacao(falhar = false) {
  const estado = { libertada: 0, sql: [] as string[] };
  const cliente = {
    async query(texto: string) {
      estado.sql.push(texto);
      if (falhar && !/^(BEGIN|ROLLBACK)$/.test(texto.trim())) throw new Error("base em baixo");
      if (texto.includes("INSERT INTO platform.handoffs")) return { rows: [{ handoff_id: PEDIDO.handoffId, status: "waiting" }] };
      if (texto.includes("FROM platform.handoff_accounts")) {
        return {
          rows: [
            {
              tenant_id: T,
              provedor: "chatwoot",
              account_id: "1",
              inbox_id: "2",
              bot_id: "3",
              provider_user_id: "4",
              token_ref: `chatwoot_bot_token/${T}`,
              user_token_ref: `chatwoot_user_token/${T}`,
            },
          ],
        };
      }
      return { rows: [] };
    },
    release() {
      estado.libertada += 1;
    },
  };
  return { cliente: cliente as unknown as pg.PoolClient, estado };
}

function portas() {
  const enfileirados: string[] = [];
  const p: Portas = {
    cofre: { get: async () => "valor-do-cofre" },
    chatwoot: "http://chatwoot.invalid",
    agr: "http://agr.invalid",
    saida: (t) => `http://hnd.invalid/hnd/callback/${t}`,
    fila: {
      enfileirar: async (id: string) => {
        enfileirados.push(id);
        return true;
      },
      pendentes: async () => enfileirados.length,
      fechar: async () => {},
    } as unknown as Portas["fila"],
    metricas: new MetricasDoHnd(),
  };
  return { p, enfileirados };
}

const fetchOriginal = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = fetchOriginal;
});

test("as tres chamadas de uma abertura cabem no tecto do AGR", () => {
  assert.ok(3 * ESPERA_POR_CHAMADA_MS < tectoDoAgrMs());
});

test("um Chatwoot que nao responde degrada a passagem antes do tecto do AGR", async () => {
  // Um `fetch` que só termina quando o cliente o corta.
  globalThis.fetch = ((_url: unknown, init?: RequestInit) =>
    new Promise((_ok, falhar) => {
      init?.signal?.addEventListener("abort", () => falhar(new DOMException("cortado", "AbortError")));
    })) as typeof fetch;
  const { cliente, estado } = ligacao();
  const { p, enfileirados } = portas();
  const inicio = performance.now();
  const r = await montagem({ connect: async () => cliente }, p).passagem.abrir(PEDIDO);
  const decorrido = performance.now() - inicio;

  assert.equal(r.aberto.estado, "degraded");
  assert.equal(r.modo, null);
  assert.deepEqual(enfileirados, [`abertura:${PEDIDO.handoffId}`]);
  assert.ok(decorrido < tectoDoAgrMs(), `${decorrido} ms`);
  assert.ok(decorrido >= ESPERA_POR_CHAMADA_MS - 50, `${decorrido} ms: o tecto nao chegou ao cliente`);
  assert.equal(estado.libertada, 1);
});

test("cada pedido tira a sua ligacao e devolve-a, mesmo a falhar", async () => {
  const ligacoes = [ligacao(true), ligacao(true)];
  let tiradas = 0;
  const pool = { connect: async () => ligacoes[tiradas++]!.cliente };
  const m = montagem(pool, portas().p);
  const alvo = { tenantId: T, conversationId: V };
  const r = await Promise.allSettled([m.maquina.disparar(alvo, "handoff_pedido"), m.passagem.abrir(PEDIDO)]);

  assert.deepEqual(
    r.map((x) => x.status),
    ["rejected", "rejected"],
  );
  assert.equal(tiradas, 2);
  assert.deepEqual(
    ligacoes.map((l) => l.estado.libertada),
    [1, 1],
  );
});
