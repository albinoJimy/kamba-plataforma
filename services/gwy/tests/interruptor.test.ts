/** O `gwy-canais` com e sem a ordem de ligar (KAM-592), no processo verdadeiro. */

import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import { createServer } from "node:net";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const ENTRADA = fileURLToPath(new URL("../src/canais_servidor.ts", import.meta.url));
const PATH = process.env.PATH ?? "";

function portaLivre(): Promise<number> {
  return new Promise((resolver) => {
    const s = createServer().listen(0, "127.0.0.1", () => {
      const { port } = s.address() as { port: number };
      s.close(() => resolver(port));
    });
  });
}

/** O `service_started` sai antes de a porta abrir. */
async function sonda(porta: number): Promise<number> {
  for (let i = 0; i < 100; i += 1) {
    const r = await fetch(`http://127.0.0.1:${porta}/healthz`).catch(() => null);
    if (r !== null) return r.status;
    await new Promise((r2) => setTimeout(r2, 50));
  }
  return 0;
}

for (const valor of [undefined, "desligada", "LIGADA", "sim"]) {
  test(`com a KAMBA_LIGAR_NUMERO a ${valor ?? "faltar"}, em prod e sem segredo nenhum, fica de pé e a rota dá 404`, async () => {
    const porta = await portaLivre();
    const p = spawn(process.execPath, [ENTRADA], {
      env: { PATH, KAMBA_AMBIENTE: "prod", GWY_CANAIS_PORT: String(porta), ...(valor === undefined ? {} : { KAMBA_LIGAR_NUMERO: valor }) },
    });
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
      assert.match(saida, /ligar_numero_desligado/);
      assert.equal(await sonda(porta), 200);
      const r = await fetch(`http://127.0.0.1:${porta}/internal/channels`, { method: "POST", body: "{}" });
      assert.equal(r.status, 404);
    } finally {
      p.kill("SIGKILL");
    }
  });
}

test("ligado em prod sem o que precisa, sai com 1 e diz o que falta", () => {
  const completo = {
    PATH,
    KAMBA_AMBIENTE: "prod",
    KAMBA_LIGAR_NUMERO: "ligada",
    KAMBA_SECRET_META_APP_SECRET: "ensaio",
    KAMBA_SECRET_GWY_CANAIS_TOKEN: "ensaio",
    KAMBA_GWY_CANAIS_DB_URL: "postgres://kamba_batch@base.invalid/kamba",
  };
  const correr = (env: Record<string, string>) => {
    const r = spawnSync(process.execPath, [ENTRADA], { env, encoding: "utf8", timeout: 30_000 });
    return { status: r.status, saida: r.stdout + r.stderr };
  };
  const semCredencial = correr({ ...completo, KAMBA_SECRET_GWY_CANAIS_TOKEN: "" });
  assert.equal(semCredencial.status, 1);
  assert.match(semCredencial.saida, /sem_credencial/);
  // Sem a app da Meta a rota montava-se e dava 503 a cada dono: em `staging` serve, em `prod` não se liga assim.
  const semMeta = correr(completo);
  assert.equal(semMeta.status, 1);
  assert.match(semMeta.saida, /canais_internos_sem_meta/);
});
