/**
 * A ligação do STO no `server.ts` do painel (KAM-252), lida no texto.
 *
 * O ensaio contra o SeaweedFS real (`storage.painel.s3real.test.ts`, no
 * `core-ts`) mede a recusa do servidor com o par do painel, montado como aqui.
 * Não mede **que** o `server.ts` o monta assim: sem o `credenciais:`, o
 * `criarStorageS3` voltava à omissão, o par do `StorageProvider`, e nenhum
 * ensaio de arranque o via, porque o arranque não faz pedidos ao STO (nota da
 * revisão adversarial). Pela forma do `idempotencia.test.ts` (KAM-240): o texto
 * da ligação, e uma ligação só.
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";

const SERVIDOR = readFileSync(new URL("../src/server.ts", import.meta.url), "utf8");

describe("o STO do painel no server.ts (KAM-252)", () => {
  it("o criarStorageS3 do painel assina com o par do painel, e há um só", () => {
    assert.equal(SERVIDOR.match(/\bcriarStorageS3\(/g)?.length, 1, "um só criarStorageS3 no painel");
    assert.match(
      SERVIDOR,
      new RegExp(
        [
          "\\n {2}return criarStorageS3\\(\\{\\n",
          " {4}config,\\n",
          " {4}secrets,\\n",
          " {4}credenciais: async \\(\\) => \\(\\{\\n",
          ' {6}accessKeyId: await secrets\\.get\\("storage_painel_access_key_id"\\),\\n',
          ' {6}secretAccessKey: await secrets\\.get\\("storage_painel_secret_access_key"\\),\\n',
          " {4}\\}\\),\\n",
          " {2}\\}\\);\\n",
        ].join(""),
      ),
    );
  });

  it("o par do StorageProvider não aparece no server.ts", () => {
    assert.doesNotMatch(SERVIDOR, /"storage_access_key_id"|"storage_secret_access_key"/);
  });

  it("o arranque pede o par do painel", () => {
    assert.match(
      SERVIDOR,
      /\nconst SEGREDOS_DO_STO = \["storage_painel_access_key_id", "storage_painel_secret_access_key"\] as const;\n/,
    );
  });
});
