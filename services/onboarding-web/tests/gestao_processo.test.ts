/** Os dois processos da página dos gestores (KAM-652, KAM-654): nascem desligados, e mal configurados ficam desligados. */

import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";

/** Cada processo, a variável da base dele, e o que responde fechado a quem não é a sonda. */
const PROCESSOS = [
  { ficheiro: "gestao.ts", papel: "kamba_gestao", base: "KAMBA_GESTAO_DB_URL", caminhos: ["/", "/entrar", "/inscrever"], recusa: 403 },
  { ficheiro: "gestao-porteiro.ts", papel: "kamba_gestao_porteiro", base: "KAMBA_GESTAO_PORTEIRO_DB_URL", caminhos: ["/", "/numero", "/decidir"], recusa: 404 },
] as const;
const livre = (): Promise<number> => new Promise((pronto) => {
  const s = createServer().listen(0, "127.0.0.1", () => {
    const { port } = s.address() as { port: number };
    s.close(() => pronto(port));
  });
});

/** Corre o processo até dizer `ate`, ou até acabar. */
async function correr(ficheiro: string, env: Record<string, string>, ate: string) {
  const filho = spawn(process.execPath, [join(import.meta.dirname, "../src", ficheiro)], { env: { PATH: process.env["PATH"] ?? "", ...env } });
  let dito = "";
  const acabou = new Promise<number | null>((pronto) => filho.once("close", pronto));
  await new Promise<void>((pronto) => {
    for (const saida of [filho.stdout, filho.stderr]) saida.on("data", (d: Buffer) => ((dito += d.toString()).includes(ate) ? pronto() : undefined));
    void acabou.then(() => pronto());
  });
  return { dito: () => dito, parar: () => (filho.kill("SIGTERM"), acabou), acabou };
}

for (const { ficheiro, papel, base, caminhos, recusa } of PROCESSOS) {
test(`${ficheiro}: sem a KAMBA_GESTAO responde à sonda e recusa o resto`, async () => {
  const porta = await livre();
  const p = await correr(ficheiro, { GESTAO_PORT: String(porta) }, "service_started");
  try {
    assert.match(p.dito(), /gestao_desligada/);
    const estados = [];
    for (const caminho of ["/healthz", ...caminhos]) estados.push((await fetch(`http://127.0.0.1:${porta}${caminho}`)).status);
    assert.deepEqual(estados, [200, recusa, recusa, recusa]);
  } finally {
    assert.equal(await p.parar(), 0);
  }
});

test(`${ficheiro}: ligado e mal configurado responde à sonda, recusa o resto e diz o nome do que falta`, async () => {
  const pasta = mkdtempSync(join(tmpdir(), "gestao-"));
  const lista = join(pasta, "pessoas");
  writeFileSync(lista, "ana pagamentos\n");
  try {
    const casos: [Record<string, string>, RegExp][] = [
      [{}, /KAMBA_GESTAO_PESSOAS/],
      [{ KAMBA_GESTAO_PESSOAS: lista }, /lista_sem_cinco_campos_linha_1/],
      [{ KAMBA_GESTAO_PESSOAS: join(pasta, "nao-ha") }, /gestao_sem_lista_de_pessoas[\s\S]*KAMBA_GESTAO_ENDERECO/],
      [{ KAMBA_GESTAO_PESSOAS: join(pasta, "nao-ha"), KAMBA_GESTAO_ENDERECO: "https://g.test" }, new RegExp(base)],
      [{ KAMBA_GESTAO_PESSOAS: join(pasta, "nao-ha"), KAMBA_GESTAO_ENDERECO: "https://g.test",
        [base]: `postgresql://${papel}@127.0.0.1:${await livre()}/x` }, /ECONNREFUSED|ligacao/i],
    ];
    await Promise.all(casos.map(async ([env, esperado]) => {
      // Se saísse, a instalação da pilha ficava à espera dela e desfazia-se (KAM-653).
      const porta = await livre();
      const p = await correr(ficheiro, { KAMBA_GESTAO: "1", GESTAO_PORT: String(porta), ...env }, "service_started");
      try {
        assert.match(p.dito(), /gestao_nao_arranca/);
        assert.match(p.dito(), esperado);
        const estados = [];
        for (const caminho of ["/healthz", ...caminhos]) estados.push((await fetch(`http://127.0.0.1:${porta}${caminho}`)).status);
        assert.deepEqual(estados, [200, recusa, recusa, recusa]);
      } finally {
        assert.equal(await p.parar(), 0);
      }
    }));
  } finally {
    rmSync(pasta, { recursive: true, force: true });
  }
});
}
