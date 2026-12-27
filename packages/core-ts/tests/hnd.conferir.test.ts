/** O HND pergunta ao AGR se o texto de uma passagem ainda é verdade (KAM-476). */

import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { it } from "node:test";

import { CAMINHO_DA_CONFERENCIA, ConferenciaIndisponivelError, clienteDaConferencia } from "../src/hnd/index.ts";

const PEDIDO = {
  tenantId: "11111111-1111-4111-8111-111111111111",
  eventId: "44444444-4444-4444-8444-444444444444",
  mensagem: "Falta um artigo do seu pedido.",
};

function agr(responder: () => Response) {
  const pedidos: { url: string; opcoes: RequestInit }[] = [];
  const conferir = clienteDaConferencia({
    agr: "http://agr",
    credencial: () => "interna",
    buscar: (async (url: string, opcoes: RequestInit) => {
      pedidos.push({ url, opcoes });
      return responder();
    }) as typeof fetch,
  });
  return { pedidos, conferir };
}

it("**vai o resumo do texto, e nunca o texto**", async () => {
  const a = agr(() => new Response(JSON.stringify({ vale: true }), { status: 200 }));
  assert.equal(await a.conferir(PEDIDO), true);
  const { url, opcoes } = a.pedidos[0]!;
  assert.equal(url, `http://agr${CAMINHO_DA_CONFERENCIA}`);
  assert.equal((opcoes.headers as Record<string, string>)["x-kamba-interno"], "interna");
  assert.ok(opcoes.signal instanceof AbortSignal, "o pedido tem prazo");
  assert.deepEqual(JSON.parse(String(opcoes.body)), {
    tenant_id: PEDIDO.tenantId,
    event_id: PEDIDO.eventId,
    mensagem_sha256: createHash("sha256").update(PEDIDO.mensagem).digest("hex"),
  });
});

it("so um 200 com a resposta conta; o resto levanta", async () => {
  assert.equal(await agr(() => new Response('{"vale":false}', { status: 200 })).conferir(PEDIDO), false);
  for (const resposta of [
    () => new Response('{"vale":true}', { status: 503 }),
    () => new Response("{}", { status: 200 }),
    () => new Response("ola", { status: 200 }),
    () => { throw new DOMException("prazo", "TimeoutError"); },
  ]) {
    await assert.rejects(agr(resposta).conferir(PEDIDO), ConferenciaIndisponivelError);
  }
});
