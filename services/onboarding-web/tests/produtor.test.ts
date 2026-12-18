/**
 * KAM-369: cada ligacao ao Postgres do onboarding-web tem um `application_name` nao vazio.
 *
 * O `platform.evt_emitir` poe o `application_name` no `produtor` do envelope, e o `lerEnvelope`
 * do publicador recusa um `produtor` vazio: o evento fica preso no outbox para sempre. Foi o que
 * a volta das 24 h do G2 (`tests/apoio/volta_dos_modos.ts`, que corre no Pod do lote em
 * `staging`) fez a 28 `conversation.mode_changed` desde 2026-12-16. Por isso o varrimento inclui
 * os `tests/apoio`, que correm em Pods, e nao so o `src`.
 */
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";

const RAIZ = new URL("..", import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, "$1");
const PASTAS = ["src", join("tests", "apoio")];
const CONSTRUTOR = /new (?:pg\.)?(?:Client|Pool)\(/g;
/** Um nome nao vazio, ou as opcoes do lote, que o poem (`opcoesDoConjunto`). */
const COM_NOME = /application_name:\s*(?:"[^"]+"|`[^`]+`|'[^']+')|opcoesDoConjunto\(/;

function ficheiros(pasta: string): string[] {
  return readdirSync(pasta, { withFileTypes: true }).flatMap((e) =>
    e.isDirectory() ? ficheiros(join(pasta, e.name)) : e.name.endsWith(".ts") ? [join(pasta, e.name)] : [],
  );
}

/** Os argumentos da chamada que abre em `inicio`, ate ao parentese que a fecha. */
function argumentos(texto: string, inicio: number): string {
  let fundo = 0;
  for (let i = inicio; i < texto.length; i += 1) {
    if (texto[i] === "(") fundo += 1;
    else if (texto[i] === ")" && --fundo === 0) return texto.slice(inicio, i + 1);
  }
  throw new Error("parentese por fechar");
}

test("cada ligacao ao Postgres, no src e nos apoios que correm em Pods, tem application_name", () => {
  const semNome: string[] = [];
  let vistas = 0;
  for (const pasta of PASTAS) {
    for (const ficheiro of ficheiros(join(RAIZ, pasta))) {
      const texto = readFileSync(ficheiro, "utf8");
      for (const m of texto.matchAll(CONSTRUTOR)) {
        vistas += 1;
        const args = argumentos(texto, (m.index ?? 0) + m[0].length - 1);
        if (!COM_NOME.test(args)) semNome.push(`${ficheiro}: ${args.slice(0, 80)}`);
      }
    }
  }
  assert.ok(vistas >= 10, `o varrimento deixou de ver as ligacoes (${vistas})`);
  assert.deepEqual(semNome, []);
});
