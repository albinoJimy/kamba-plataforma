/**
 * O «Falar com a loja» do `ConsentGate` abre uma passagem no HND (KAM-333,
 * critério 8), e recai na porta antiga quando o HND não abre.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import { modoPeloHnd } from "../src/entrada.ts";

const T = "11111111-1111-4111-8111-111111111111";
const V = "33333333-3333-4333-8333-333333333333";
const ABERTA = JSON.stringify({ external_id: "cw-1", estado: "waiting" });
const ORIGEM = { contactId: "22222222-2222-4222-8222-222222222222", wamid: "wamid.X" };

function montar(resposta: () => Promise<Response>) {
  const pedidos: { url: string; init: RequestInit }[] = [];
  const porta: unknown[] = [];
  const modo = modoPeloHnd({
    hnd: "http://hnd.invalid",
    credencial: async () => "certa",
    porta: async (...a) => {
      porta.push(a.slice(0, 3));
    },
    buscar: (async (url: string, init: RequestInit) => {
      pedidos.push({ url, init });
      return resposta();
    }) as typeof fetch,
  });
  return { modo, pedidos, porta };
}

test("com o HND a abrir, a porta antiga nao corre", async () => {
  const { modo, pedidos, porta } = montar(async () => new Response(ABERTA, { status: 200 }));
  await modo(T, V, "humano", ORIGEM);
  assert.deepEqual(porta, []);
  assert.equal(pedidos.length, 1);
  assert.equal(pedidos[0]!.url, "http://hnd.invalid/internal/handoff");
  assert.equal((pedidos[0]!.init.headers as Record<string, string>)["x-kamba-interno"], "certa");
  const corpo = JSON.parse(pedidos[0]!.init.body as string) as Record<string, string>;
  assert.equal(corpo.contact_id, ORIGEM.contactId);
  assert.equal(corpo.conversation_id, V);
  assert.match(corpo.handoff_id!, /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-8[0-9a-f]{3}-[0-9a-f]{12}$/);
});

test("a mesma mensagem da a mesma passagem, outra mensagem outra", async () => {
  const { modo, pedidos } = montar(async () => new Response(ABERTA, { status: 200 }));
  await modo(T, V, "humano", ORIGEM);
  await modo(T, V, "humano", ORIGEM);
  await modo(T, V, "humano", { ...ORIGEM, wamid: "wamid.Y" });
  const ids = pedidos.map((p) => (JSON.parse(p.init.body as string) as { handoff_id: string }).handoff_id);
  assert.equal(ids[0], ids[1]);
  assert.notEqual(ids[0], ids[2]);
});

for (const [nome, resposta] of [
  ["degradada", async () => new Response("{}", { status: 503 })],
  // Uma repeticao cuja primeira tentativa nunca abriu no Chatwoot: 200, sem conversa.
  ["repetida sem conversa", async () => new Response(JSON.stringify({ external_id: "", estado: "waiting" }), { status: 200 })],
  ["recusada", async () => new Response("{}", { status: 401 })],
  ["sem resposta", async () => Promise.reject(new TypeError("rede"))],
] as const) {
  test(`com o HND ${nome}, recai na porta antiga`, async () => {
    const { modo, porta } = montar(resposta);
    await modo(T, V, "humano", ORIGEM);
    assert.deepEqual(porta, [[T, V, "humano"]]);
  });
}

test("a pausa nao passa pelo HND", async () => {
  const { modo, pedidos, porta } = montar(async () => new Response(ABERTA, { status: 200 }));
  await modo(T, V, "pausada", ORIGEM);
  assert.equal(pedidos.length, 0);
  assert.deepEqual(porta, [[T, V, "pausada"]]);
});
