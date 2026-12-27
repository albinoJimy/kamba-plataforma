/** KAM-459, KAM-521: numa troca de Pod o servidor atende mais um pouco, acaba o que está a meio e sai. */

import assert from "node:assert/strict";
import { once } from "node:events";
import { Agent, createServer, get, type Server } from "node:http";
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

test("depois do sinal, quem reutiliza a ligação larga-a na primeira resposta (KAM-521)", async () => {
  const { servidor } = await escutar(0, () => undefined);
  const { port } = servidor.address() as AddressInfo;
  const agent = new Agent({ keepAlive: true });
  const pedir = (): Promise<[string | undefined, boolean]> =>
    new Promise((sim, nao) => {
      const pedido = get({ host: "127.0.0.1", port, agent }, (r) => {
        r.resume();
        r.on("end", () => sim([r.headers.connection, pedido.reusedSocket]));
      }).on("error", nao);
    });
  await pedir();
  assert.deepEqual(await pedir(), ["keep-alive", true]);
  const fim = new Promise<void>((feito) => pararSemCortar(servidor, feito, 100));
  assert.deepEqual(await pedir(), ["close", true]);
  assert.deepEqual(await pedir(), ["close", false], "a seguinte abre outra, e resolve o nome outra vez");
  await fim;
  agent.destroy();
});

test("a espera deixa pelo menos metade do prazo do orquestrador para o último pedido", () => {
  assert.ok(ATENDER_DEPOIS_DO_SINAL_MS >= 5_000);
  assert.ok(ATENDER_DEPOIS_DO_SINAL_MS <= PRAZO_DO_ORQUESTRADOR_MS / 2);
});
