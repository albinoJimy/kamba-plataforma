/**
 * O processo do *webhook* não alcança o que liga o número (KAM-515).
 *
 * Percorre os `import` a partir do `server.ts`, que recebe a Internet. **Os pacotes são uma
 * lista fechada**: um novo reprova, e quem o acrescentar confirma antes que não traz a base
 * nem o módulo que cifra e guarda os *tokens*. Um módulo carregado por outra forma que não um
 * nome escrito por extenso reprova também, porque o percurso não o segue.
 * As variáveis de cada processo lê-as o `tools/compose_prod/tests/test_webhook_sem_chaves.py`.
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { basename, dirname, join, resolve } from "node:path";
import { describe, it } from "node:test";

const SRC = resolve(import.meta.dirname, "../src");

/** `from "x"`, `import "x"` e `import("x")`. */
const IMPORTS = /(?:\bfrom\s*|\bimport\s*\(?\s*)["']([^"']+)["']/g;

/** O que carrega código sem o percurso o ver: `import(` sem literal, e as portas do Node. */
const ESCONDIDOS = /\bimport\s*\(\s*(?!["'])|\bcreateRequire\b|node:(?:child_process|worker_threads|vm)\b/;
/** Lê a versão do `package.json`, e mais nada. */
const COM_REQUIRE = new Set(["meta.ts"]);

/** Os ficheiros do serviço e os pacotes de fora que uma entrada alcança. */
function alcance(entrada: string, ler = (f: string) => readFileSync(f, "utf8")) {
  const ficheiros = new Set<string>();
  const pacotes = new Set<string>();
  const escondidos = new Set<string>();
  const porVer = [join(SRC, entrada)];
  for (let f = porVer.pop(); f !== undefined; f = porVer.pop()) {
    if (ficheiros.has(f)) continue;
    ficheiros.add(f);
    const texto = ler(f).replace(/\/\*[\s\S]*?\*\/|^\s*\/\/.*$/gm, "");
    if (ESCONDIDOS.test(texto) && !COM_REQUIRE.has(basename(f))) escondidos.add(basename(f));
    for (const [, alvo] of texto.matchAll(IMPORTS)) {
      if (alvo!.startsWith(".")) porVer.push(resolve(dirname(f), alvo!));
      else pacotes.add(alvo!);
    }
  }
  return { ficheiros: [...ficheiros].map((f) => basename(f)), pacotes: [...pacotes].sort(), escondidos: [...escondidos] };
}

const DOS_CANAIS = ["canais.ts", "canais_internos.ts", "canais_servidor.ts"];
/** Tudo o que o processo do *webhook* importa de fora. */
const DO_WEBHOOK = [
  "@hono/node-server",
  "@kamba/contracts",
  "@kamba/core-ts",
  "@kamba/core-ts/entrada",
  "@kamba/core-ts/eventos",
  "@kamba/core-ts/eventos/filas_bullmq",
  "@kamba/core-ts/logger",
  "@kamba/core-ts/secrets",
  "hono",
  "node:crypto",
  "node:module",
];
const DE_QUEM_LIGA = ["pg", "@kamba/core-ts/onboarding"];

describe("a fronteira entre os dois processos (KAM-515)", () => {
  it("o webhook não alcança os canais, nem a base", () => {
    const { ficheiros, pacotes, escondidos } = alcance("server.ts");
    assert.ok(ficheiros.includes("webhook.ts"), "o percurso não chegou ao webhook");
    assert.deepEqual(ficheiros.filter((f) => DOS_CANAIS.includes(f)), []);
    assert.deepEqual(pacotes, DO_WEBHOOK);
    assert.deepEqual(escondidos, []);
  });

  it("os canais não alcançam o webhook", () => {
    const { ficheiros, pacotes } = alcance("canais_servidor.ts");
    assert.deepEqual(ficheiros.filter((f) => ["server.ts", "app.ts", "webhook.ts"].includes(f)), []);
    // O controlo: quem liga o número alcança mesmo a base, e o percurso vê-o.
    for (const p of DE_QUEM_LIGA) assert.ok(pacotes.includes(p), p);
  });

  it("canário: a volta de um import, directo ou por outro ficheiro, é vista", () => {
    for (const [onde, linha] of [
      ["server.ts", 'import { montarCanaisInternos } from "./canais_internos.ts";'],
      ["app.ts", 'import { montarCanais } from "./canais.ts";'],
      ["webhook.ts", 'const m = await import("./canais_internos.ts");'],
    ] as const) {
      const { ficheiros } = alcance("server.ts", (f) => readFileSync(f, "utf8") + (basename(f) === onde ? `\n${linha}` : ""));
      assert.notDeepEqual(ficheiros.filter((f) => DOS_CANAIS.includes(f)), [], onde);
    }
  });

  it("canário: os caminhos de lado também são vistos", () => {
    for (const linha of [
      'import pg from "pg/lib/index.js";',
      'import * as g from "@kamba/core-ts/guia";',
      "const m = await import(`./canais_internos.ts`);",
      'const m = createRequire(import.meta.url)("pg");',
      'import { Worker } from "node:worker_threads";',
    ]) {
      const { pacotes, escondidos } = alcance("server.ts", (f) => readFileSync(f, "utf8") + (basename(f) === "webhook.ts" ? `\n${linha}` : ""));
      assert.ok(escondidos.length > 0 || pacotes.some((p) => !DO_WEBHOOK.includes(p)), linha);
    }
  });
});
