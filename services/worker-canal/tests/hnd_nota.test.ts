/**
 * A nota privada ao colega que atende, no anfitrião do HND (KAM-475).
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import { CABECALHO_INTERNO, criarAppDoHnd, type PedidoDeNota } from "../src/hnd.ts";

const T = "11111111-1111-4111-8111-111111111111";
const V = "33333333-3333-4333-8333-333333333333";
const CORPO = { tenant_id: T, conversation_id: V, texto: "O pedido K7Q2M9XA está pronto." };

function app(nota?: (p: PedidoDeNota) => Promise<boolean>) {
  const pedidos: PedidoDeNota[] = [];
  const hono = criarAppDoHnd({
    credencial: () => "certa",
    segredoDoBot: () => "s",
    maquina: { disparar: async () => ({}) as never },
    passagem: { abrir: async () => ({}) as never, receber: async () => ({ aceite: true }) },
    ...(nota === undefined
      ? {}
      : {
          nota: async (p) => {
            pedidos.push(p);
            return nota(p);
          },
        }),
  });
  const post = (corpo: unknown, credencial: string | null = "certa") =>
    hono.request("/internal/nota", {
      method: "POST",
      headers: { "content-type": "application/json", ...(credencial === null ? {} : { [CABECALHO_INTERNO]: credencial }) },
      body: JSON.stringify(corpo),
    });
  return { post, pedidos };
}

test("a nota sai na conversa pedida, e a resposta diz se havia um colega", async () => {
  for (const saiu of [true, false]) {
    const a = app(async () => saiu);
    const r = await a.post(CORPO);
    assert.equal(r.status, 200);
    assert.deepEqual(await r.json(), { saiu });
    assert.deepEqual(a.pedidos, [{ tenantId: T, conversationId: V, texto: CORPO.texto }]);
  }
});

test("sem a credencial, 401; corpo mal formado, 400; nada sai", async () => {
  const a = app(async () => true);
  for (const credencial of [null, "errada"]) assert.equal((await a.post(CORPO, credencial)).status, 401);
  for (const mau of [null, { ...CORPO, texto: "" }, { ...CORPO, texto: "x".repeat(4_097) }, { ...CORPO, conversation_id: "7" }]) {
    assert.equal((await a.post(mau)).status, 400);
  }
  assert.deepEqual(a.pedidos, []);
});

test("o Chatwoot em baixo, ou a nota por ligar, dão 503, e o aviso continua guardado", async () => {
  const emBaixo = app(async () => {
    throw new Error("chatwoot em baixo");
  });
  assert.equal((await emBaixo.post(CORPO)).status, 503);
  assert.equal((await app().post(CORPO)).status, 503);
});
