/** KAM-459: numa troca de Pod o COM atende mais um pouco, acaba o que está a meio e sai. */

import assert from "node:assert/strict";
import { once } from "node:events";
import { createServer, get, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { test } from "node:test";

import { ATENDER_DEPOIS_DO_SINAL_MS, pararSemCortar } from "../src/paragem.ts";

const PRAZO_DO_ORQUESTRADOR_MS = 30_000;

async function escutar(demora: number, respondeu: () => void): Promise<{ servidor: Server; pedir: () => Promise<number> }> {
  const servidor = createServer((_pedido, resposta) => {
    resposta.on("finish", respondeu);
    setTimeout(() => resposta.end("ok"), demora);
  });
  servidor.listen(0, "127.0.0.1");
  await once(servidor, "listening");
  const { port } = servidor.address() as AddressInfo;
  const pedir = (): Promise<number> =>
    new Promise((sim, nao) => {
      get({ host: "127.0.0.1", port, agent: false }, (r) => {
        r.resume();
        r.on("end", () => sim(r.statusCode ?? 0));
      }).on("error", nao);
    });
  return { servidor, pedir };
}

test("depois do sinal ainda atende, e só sai com o último pedido respondido", async () => {
  const ordem: string[] = [];
  const { servidor, pedir } = await escutar(150, () => ordem.push("respondeu"));
  const fim = new Promise<void>((feito) => {
    pararSemCortar(servidor, () => { ordem.push("saiu"); feito(); }, 100);
  });
  // Chega depois do sinal e acaba depois de o servidor deixar de aceitar.
  assert.equal(await pedir(), 200);
  await fim;
  assert.deepEqual(ordem, ["respondeu", "saiu"]);
  await assert.rejects(pedir(), { code: "ECONNREFUSED" });
});

test("a espera deixa pelo menos metade do prazo do orquestrador para o último pedido", () => {
  assert.ok(ATENDER_DEPOIS_DO_SINAL_MS >= 5_000);
  assert.ok(ATENDER_DEPOIS_DO_SINAL_MS <= PRAZO_DO_ORQUESTRADOR_MS / 2);
});
