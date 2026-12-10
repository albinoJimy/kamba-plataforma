// KAM-322, critério 6: o arranque com a base em baixo sai com desfecho próprio.
//
// Medido em `staging` a 2026-12-10: substituído o Pod do Postgres, os contentores
// que o `sairQuandoCair` fez sair voltaram a arrancar com a base ainda em baixo, e
// o `entrada` e o `consumidor` saíram pela `excepcao_nao_tratada:Error`, porque o
// `await principal()` de topo não apanhava o `connect` recusado. O `publicador` já
// saía com `arranque_falhou`. Cada processo arranca aqui de verdade.

import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { type AddressInfo, createServer } from "node:net";
import { describe, it } from "node:test";
import { fileURLToPath } from "node:url";

/**
 * Uma «base» que aceita a ligação e a fecha logo, como um Postgres a ir abaixo.
 * Conta as ligações: o registo só leva a classe do erro, e uma variável em falta
 * também sai `arranque_falhou:Error`; a contagem prova que o processo chegou ao `connect`.
 */
async function baseQueCai(): Promise<{ url: string; ligacoes: () => number; fechar: () => void }> {
  let ligacoes = 0;
  const servidor = createServer((socket) => {
    ligacoes += 1;
    socket.destroy();
  });
  servidor.listen(0, "127.0.0.1");
  await once(servidor, "listening");
  const { port } = servidor.address() as AddressInfo;
  return {
    url: `postgres://ensaio:ensaio@127.0.0.1:${port}/ensaio`,
    ligacoes: () => ligacoes,
    fechar: () => servidor.close(),
  };
}

const FILA_FECHADA = "redis://127.0.0.1:1";

const PROCESSOS: ReadonlyArray<readonly [string, (base: string) => Record<string, string>]> = [
  [
    "entrada",
    (base) => ({
      KAMBA_ENTRADA_DB_URL: base,
      KAMBA_CHR_RESOLVER_DB_URL: base,
      KAMBA_CHR_IDENTITY_DB_URL: base,
      KAMBA_QUEUE_URL: FILA_FECHADA,
    }),
  ],
  [
    "consumidor",
    (base) => ({
      KAMBA_CONSUMER: "ensaio",
      KAMBA_CONSUMIDOR_DB_URL: base,
      KAMBA_CONSUMIDOR_OPS_DB_URL: base,
      KAMBA_CONSUMIDOR_IDENTITY_DB_URL: base,
      KAMBA_QUEUE_URL: FILA_FECHADA,
    }),
  ],
  ["publicador", (base) => ({ KAMBA_PUBLICADOR_DB_URL: base, KAMBA_QUEUE_URL: FILA_FECHADA })],
];

describe("o arranque com a base em baixo (KAM-322, critério 6)", () => {
  for (const [nome, ambiente] of PROCESSOS) {
    it(`o ${nome} sai com 1 e com arranque_falhou, e não pela excepcao_nao_tratada`, async () => {
      const base = await baseQueCai();
      try {
        // `spawn`, e não `spawnSync`: a base falsa vive neste processo e tem de aceitar.
        const filho = spawn(process.execPath, [fileURLToPath(new URL(`../src/${nome}.ts`, import.meta.url))], {
          env: { PATH: process.env["PATH"], ...ambiente(base.url) },
          // Largo: num volume montado lento, só o import do `bullmq` leva minutos.
          timeout: 600_000,
        });
        let saida = "";
        filho.stdout.on("data", (b: Buffer) => (saida += b.toString()));
        filho.stderr.on("data", (b: Buffer) => (saida += b.toString()));
        const [codigo] = (await once(filho, "close")) as [number | null];
        assert.equal(codigo, 1, saida);
        assert.ok(base.ligacoes() >= 1, `o ${nome} não chegou ao connect: ${saida}`);
        assert.match(saida, /"error_code":"arranque_falhou:/, saida);
        assert.doesNotMatch(saida, /excepcao_nao_tratada/, saida);
      } finally {
        base.fechar();
      }
    });
  }
});
