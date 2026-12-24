/**
 * Os dados do cliente, sem base (KAM-394): a flag e a forma de cada campo. O que se guarda e
 * quem o lê mede-se em `db/tests_entrada/test_dados_do_cliente.py`, com a cifra verdadeira.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import { CAMPOS, identificacaoLigada, normalizar, type Campo } from "../src/clientes/contrato.ts";

test("nasce desligada, e só «ligada» a liga", () => {
  for (const valor of [undefined, "", "1", "sim", "desligada"]) {
    assert.equal(identificacaoLigada({ KAMBA_IDENTIFICACAO_DO_CLIENTE: valor }), false, String(valor));
  }
  assert.equal(identificacaoLigada({ KAMBA_IDENTIFICACAO_DO_CLIENTE: " ligada " }), true);
});

test("cada campo aceita a sua forma, e guarda-se numa só escrita", () => {
  const casos: readonly (readonly [Campo, string, string | null])[] = [
    ["nome", "  Zuleica\n  Ndembo ", "Zuleica Ndembo"],
    ["nome", "Conceição d'Almeida", "Conceição d'Almeida"],
    ["nome", "12345", null],
    ["nome", "A", null],
    ["nome", "zuleica@exemplo.ao", null],
    ["nome", "x".repeat(121), null],
    ["numero", "999 111 222", "244999111222"],
    ["numero", "+244 999-111-222", "244999111222"],
    ["numero", "00351 912 345 678", "351912345678"],
    ["numero", "12", null],
    ["numero", "222 111 222", "244222111222"],
    ["numero", "244999111222", "244999111222"],
    ["numero", "5417032198", null],
    ["numero", "1234567890", null],
    ["nome", "Ana\u202eoiR", "AnaoiR"],
    ["segundo_contacto", "999111222", "244999111222"],
    ["nif", "5417 032 198", "5417032198"],
    ["nif", "005417032la041", "005417032LA041"],
    ["nif", "541703219", null],
    ["nif", "54170321987", null],
    ["nif", "005417032L041", null],
    ["email", "zuleica@exemplo.ao", "zuleica@exemplo.ao"],
    ["email", "zuleica@exemplo", null],
    ["email", "zuleica@exemplo.ao, outro@exemplo.ao", null],
    ["observacoes", "tocar à campainha", "tocar à campainha"],
    ["observacoes", " ", null],
    ["observacoes", "x".repeat(501), null],
  ];
  for (const [campo, bruto, espera] of casos) {
    assert.equal(normalizar(campo, bruto), espera, `${campo}: ${bruto.slice(0, 30)}`);
    // Guardar o que já se guardou não o muda.
    if (espera !== null && espera !== "351912345678") assert.equal(normalizar(campo, espera), espera);
  }
  assert.deepEqual([...new Set(casos.map(([campo]) => campo))].sort(), [...CAMPOS].sort());
});
