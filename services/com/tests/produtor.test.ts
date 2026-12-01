/**
 * O `produtor` dos eventos do COM (KAM-266).
 *
 * O `evt_emitir` toma o `application_name` da ligação por omissão (revisão
 * `0004`), e o `lerEnvelope` recusa um `produtor` vazio. Um `Pool` do `server.ts`
 * sem ele bloqueia em silêncio todos os eventos do COM. O `server.ts` liga-se ao
 * importar, e por isso lê-se o texto.
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const SERVIDOR = readFileSync(new URL("../src/server.ts", import.meta.url), "utf8");

test("KAM-266: cada Pool do server.ts diz o application_name", () => {
  const pools = [...SERVIDOR.matchAll(/new Pool\(\{([^}]*)\}\)/g)].map((m) => m[1] ?? "");
  assert.equal(pools.length, 2);
  assert.equal(SERVIDOR.split("new Pool(").length - 1, pools.length);
  for (const opcoes of pools) assert.match(opcoes, /application_name: "com[a-z:]*"/);
});
