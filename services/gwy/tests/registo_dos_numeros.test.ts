/** A volta do registo no `gwy-canais` (KAM-548): uma de cada vez, sem parar por uma falha, e acaba antes de sair. */

import assert from "node:assert/strict";
import { test } from "node:test";

import { Logger } from "@kamba/core-ts/logger";

import { repetirRegisto } from "../src/registo_dos_numeros.ts";

test("repete-se depois de uma falha, nunca duas ao mesmo tempo, e o parar espera pela que corre", async () => {
  let registo = "";
  const log = new Logger("gwy", { destino: { write: (t: string) => ((registo += t), true) } });
  let [voltas, aCorrer, juntas] = [0, 0, 0];
  let largar = (): void => {};
  let chegou = (): void => {};
  const presa = new Promise<void>((resolver) => (chegou = resolver));
  const volta = repetirRegisto(async () => {
    voltas += 1;
    juntas = Math.max(juntas, ++aCorrer);
    try {
      if (voltas === 1) throw new Error("a base nao respondeu");
      if (voltas === 3) await new Promise<void>((resolver) => ((largar = resolver), chegou()));
    } finally {
      aCorrer -= 1;
    }
  }, log, 1);
  await presa;
  let parou = false;
  const fim = volta.parar().then(() => (parou = true));
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(parou, false);
  largar();
  await fim;
  assert.deepEqual([voltas, juntas], [3, 1]);
  assert.match(registo, /registo_dos_numeros_falhou/);
});

test("o parar não espera pela hora da volta seguinte", async () => {
  const volta = repetirRegisto(async () => {}, new Logger("gwy", { destino: { write: () => true } }), 3_600_000);
  await new Promise((r) => setTimeout(r, 5));
  await volta.parar();
});
