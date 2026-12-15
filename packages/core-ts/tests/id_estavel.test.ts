/**
 * KAM-352: a gémea TypeScript do `id_estavel` (P1), com o vector do ensaio Python.
 */
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { idEstavel } from "../src/id_estavel/index.ts";

describe("idEstavel", () => {
  it("dá o mesmo valor que o Python para o mesmo domínio e semente", () => {
    // `hashlib.sha256(b"handoff:t:c:wamid.1").hexdigest()`, o vector de `test_id_estavel.py`.
    assert.equal(
      idEstavel("handoff", "t:c:wamid.1"),
      "f473c49bc196b11975b29cad8e868c24a6aba576143f3e842205c631fe26d194",
    );
  });

  it("separa as sementes e os domínios", () => {
    assert.equal(idEstavel("handoff", "m1"), idEstavel("handoff", "m1"));
    assert.notEqual(idEstavel("handoff", "m1"), idEstavel("handoff", "m2"));
    assert.notEqual(idEstavel("handoff", "m1"), idEstavel("draft", "m1"));
  });

  it("recusa contador, vazio e domínio com separador", () => {
    for (const [dominio, semente] of [["handoff", 0], ["handoff", ""], ["", "m1"], ["a:b", "m1"]] as const) {
      assert.throws(() => idEstavel(dominio, semente as unknown as string));
    }
  });
});
