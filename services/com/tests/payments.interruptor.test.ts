/** O `com-reembolsos` com e sem a ordem de ligar (KAM-592), no processo verdadeiro. */

import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { VARIAVEL_DOS_REEMBOLSOS, consome, criarApp } from "../src/payments/arranque.ts";

const ENTRADA = fileURLToPath(new URL("../src/payments/consumidor.ts", import.meta.url));
const REEMBOLSOS = { PATH: process.env["PATH"] ?? "", COM_PAGAMENTOS_MODO: "reembolsos", COM_PAGAMENTOS_PORT: "38742" };

test("só `ligada` liga os reembolsos, e os pagamentos não têm interruptor", () => {
  assert.equal(consome("reembolsos", { [VARIAVEL_DOS_REEMBOLSOS]: "ligada" }), true);
  for (const valor of [undefined, "", "desligada", "LIGADA", "sim"]) {
    assert.equal(consome("reembolsos", { [VARIAVEL_DOS_REEMBOLSOS]: valor }), false, String(valor));
    assert.equal(consome("pagamentos", { [VARIAVEL_DOS_REEMBOLSOS]: valor }), true, String(valor));
  }
});

test("desligado, fica de pé sem base nem fila, e di-lo", async () => {
  const p = spawn(process.execPath, [ENTRADA], { env: REEMBOLSOS });
  try {
    let saida = "";
    await new Promise<void>((resolver, rejeitar) => {
      const ler = (b: Buffer): void => {
        saida += b.toString("utf8");
        if (saida.includes("service_started")) resolver();
      };
      p.stdout.on("data", ler);
      p.stderr.on("data", ler);
      p.once("exit", () => rejeitar(new Error(saida)));
    });
    assert.match(saida, /reembolsos_desligados/);
    // O `service_started` sai antes de a porta abrir.
    let estado = 0;
    for (let i = 0; i < 100 && estado === 0; i += 1) {
      estado = await fetch("http://127.0.0.1:38742/healthz").then((r) => r.status, () => 0);
      if (estado === 0) await new Promise((r) => setTimeout(r, 50));
    }
    assert.equal(estado, 200);
  } finally {
    p.kill("SIGKILL");
  }
});

test("ligado sem configuração, não arranca e diz o nome que falta", () => {
  const r = spawnSync(process.execPath, [ENTRADA], { env: { ...REEMBOLSOS, KAMBA_REEMBOLSOS: "ligada" }, encoding: "utf8", timeout: 30_000 });
  assert.notEqual(r.status, 0);
  assert.match(r.stdout + r.stderr, /KAMBA_COM_PAGAMENTOS_CONSUMER/);
});

test("os pedidos que esperam saem no `/metrics`, e sem os contar a série falta em vez de dizer zero", async () => {
  const servido = async (quantos: number | null): Promise<string> => (await criarApp(() => quantos).request("/metrics")).text();
  assert.match(await servido(3), /^com_reembolsos_por_ler 3$/m);
  assert.doesNotMatch(await servido(null), /com_reembolsos_por_ler/);
});
