/**
 * A fila do espelho do HND sobre o BullMQ (KAM-333): uma carga sem `tenant_id`
 * recusa-se antes de tocar no Redis (a bateria J-01 do gate 6 conta com isso).
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import { criarFilaDoEspelho, idDoBullmq } from "../src/hnd/fila_bullmq.ts";

test("uma carga sem tenant_id nao entra na fila", async () => {
  // Uma porta onde ninguém escuta: a recusa tem de vir antes de qualquer ligação.
  const fila = criarFilaDoEspelho("redis://127.0.0.1:1");
  try {
    for (const carga of [{}, { tenant_id: "" }, { tenant_id: 7 }]) {
      await assert.rejects(fila.enfileirar("abertura:x", carga), TypeError);
    }
  } finally {
    await fila.fechar().catch(() => {});
  }
});

test("o jobId que vai ao BullMQ nao leva `:`, que o BullMQ recusa (KAM-333)", () => {
  assert.equal(idDoBullmq("abertura:h_abc"), "abertura/h_abc");
  assert.equal(idDoBullmq("espelho:wamid.HBgM"), "espelho/wamid.HBgM");
  assert.notEqual(idDoBullmq("abertura:x"), idDoBullmq("espelho:x"));
});
