/**
 * O processo do *webhook* não alcança o que liga o número (KAM-515).
 *
 * Percorre os `import` a partir do `server.ts`, que recebe a Internet. Se um deles voltar
 * a chegar ao `pg`, aos canais ou ao módulo que cifra e guarda os *tokens*, reprova aqui.
 * As variáveis de cada processo lê-as o `tools/compose_prod/tests/test_staging.py`.
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { basename, dirname, join, resolve } from "node:path";
import { describe, it } from "node:test";

const SRC = resolve(import.meta.dirname, "../src");

/** `from "x"`, `import "x"` e `import("x")`. */
const IMPORTS = /(?:\bfrom\s*|\bimport\s*\(?\s*)["']([^"']+)["']/g;

/** Os ficheiros do serviço e os pacotes de fora que uma entrada alcança. */
function alcance(entrada: string, ler = (f: string) => readFileSync(f, "utf8")) {
  const ficheiros = new Set<string>();
  const pacotes = new Set<string>();
  const porVer = [join(SRC, entrada)];
  for (let f = porVer.pop(); f !== undefined; f = porVer.pop()) {
    if (ficheiros.has(f)) continue;
    ficheiros.add(f);
    for (const [, alvo] of ler(f).matchAll(IMPORTS)) {
      if (alvo!.startsWith(".")) porVer.push(resolve(dirname(f), alvo!));
      else pacotes.add(alvo!);
    }
  }
  return { ficheiros: [...ficheiros].map((f) => basename(f)), pacotes: [...pacotes] };
}

const DOS_CANAIS = ["canais.ts", "canais_internos.ts", "canais_servidor.ts"];
const DE_QUEM_LIGA = ["pg", "@kamba/core-ts/onboarding"];

describe("a fronteira entre os dois processos (KAM-515)", () => {
  it("o webhook não alcança os canais, nem a base", () => {
    const { ficheiros, pacotes } = alcance("server.ts");
    assert.ok(ficheiros.includes("webhook.ts"), "o percurso não chegou ao webhook");
    assert.deepEqual(ficheiros.filter((f) => DOS_CANAIS.includes(f)), []);
    assert.deepEqual(pacotes.filter((p) => DE_QUEM_LIGA.includes(p)), []);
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
});
