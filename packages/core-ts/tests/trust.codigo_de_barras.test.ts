/** O codigo de barras (KAM-385). O `CHECK` da `0149` mede-se em `db/tests/test_codigo_de_barras_schema.py`. */

import assert from "node:assert/strict";
import { test } from "node:test";

import { codigoComparavel, lerCodigoDeBarras } from "../src/trust/index.ts";

test("KAM-385: le os quatro comprimentos, com espacos e hifenes", () => {
  for (const [texto, codigo] of [
    ["96385074", "96385074"],
    ["036000291452", "036000291452"],
    [" 4 006381-333931 ", "4006381333931"],
    ["10614141000415", "10614141000415"],
  ] as const) {
    assert.equal(lerCodigoDeBarras(texto), codigo);
  }
});

test("KAM-385: recusa o que nao e um codigo", () => {
  for (const texto of ["", "4006381333930", "36000291452", "0000000000000", "CAM-001", "4,00638E+12", "+4006381333931"]) {
    assert.equal(lerCodigoDeBarras(texto), null, texto);
  }
});

test("KAM-385: doze algarismos e treze com um zero a frente sao o mesmo", () => {
  assert.equal(codigoComparavel("036000291452"), codigoComparavel("0036000291452"));
});
