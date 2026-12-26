/** A fila `med-recuperar` (KAM-402): so identificadores, e nada entra sem tenant. */

import assert from "node:assert/strict";
import { test } from "node:test";

import { criarFilaDeRecuperar, pedidoDaCarga } from "../src/med/fila_bullmq.ts";

const CARGA = { tenant_id: "t", contact_id: "c", conversation_id: "v", wamid: "wamid.1", media_id: "9", wa_type: "document" };

test("a carga le-se como um pedido do cliente, e uma sem um campo recusa-se", () => {
  assert.deepEqual(pedidoDaCarga(CARGA), {
    tenantId: "t",
    contactId: "c",
    conversationId: "v",
    wamid: "wamid.1",
    mediaId: "9",
    waType: "document",
    doCliente: true,
    insiste: true,
  });
  for (const campo of Object.keys(CARGA)) assert.throws(() => pedidoDaCarga({ ...CARGA, [campo]: "" }), TypeError, campo);
  assert.throws(() => pedidoDaCarga(undefined), TypeError);
});

test("sem tenant nao entra, e a recusa vem antes de qualquer ligacao", async () => {
  // Uma porta onde ninguem escuta.
  const fila = criarFilaDeRecuperar("redis://127.0.0.1:1");
  try {
    await assert.rejects(fila.enfileirar("a", { ...pedidoDaCarga(CARGA), tenantId: "" }), TypeError);
  } finally {
    await fila.fechar().catch(() => {});
  }
});
