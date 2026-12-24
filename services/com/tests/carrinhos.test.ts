/**
 * O carrinho guardado, sem base (KAM-393): as horas de silêncio, as flags e os títulos dos
 * botões. O resto mede-se contra a base, em `db/tests_entrada/test_carrinho_guardado.py`.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import { carrinhosGuardados, lembreteDoCarrinhoLigado } from "../src/carrinhos/index.ts";
import { fimDoDia, foraDoSilencio, lembrarCarrinho, TEXTO_DO_LEMBRETE, TITULO_DE_LARGAR, TITULO_DE_VER } from "../src/carrinhos/lembrete.ts";

test("o lembrete sai entre as 08:00 e as 20:00 de Luanda (UTC+1)", () => {
  const casos: readonly (readonly [string, string])[] = [
    ["2026-12-24T07:00:00.000Z", "2026-12-24T07:00:00.000Z"], // 08:00
    ["2026-12-24T18:59:59.999Z", "2026-12-24T18:59:59.999Z"], // 19:59
    ["2026-12-24T19:00:00.000Z", "2026-12-25T07:00:00.000Z"], // 20:00
    ["2026-12-24T23:30:00.000Z", "2026-12-25T07:00:00.000Z"], // 00:30 do dia seguinte
    ["2026-12-31T22:00:00.000Z", "2027-01-01T07:00:00.000Z"],
    ["2026-12-24T06:59:59.999Z", "2026-12-24T07:00:00.000Z"], // 07:59
  ];
  for (const [quando, sai] of casos) assert.equal(foraDoSilencio(new Date(quando)).toISOString(), sai, quando);
});

test("o que não se entregou até às 20:00 de Luanda já não se entrega", () => {
  const casos: readonly (readonly [string, string])[] = [
    ["2026-12-24T07:00:00.000Z", "2026-12-24T19:00:00.000Z"],
    ["2026-12-24T18:59:59.999Z", "2026-12-24T19:00:00.000Z"],
    ["2026-12-31T19:00:00.000Z", "2027-01-01T19:00:00.000Z"],
  ];
  for (const [quando, fim] of casos) assert.equal(fimDoDia(new Date(quando)).toISOString(), fim, quando);
});

test("um lembrete que só podia sair depois da validade não se marca, e o que havia desmarca-se", async () => {
  const pedidos: string[] = [];
  const cliente = {
    query: async (sql: string) => {
      pedidos.push(sql);
      return { rows: [{}] };
    },
  };
  const mexidoAt = new Date("2026-12-24T18:00:00Z");
  const marcar = async (expiraAt: string, lembrar = true): Promise<boolean> => {
    pedidos.length = 0;
    await lembrarCarrinho(
      cliente,
      "t",
      { guardadoId: "g", contactId: "c", mexidoAt, expiraAt: new Date(expiraAt) },
      { guardarDias: 7, lembrar, aposMs: 2 * 3_600_000 },
    );
    return pedidos.some((sql) => sql.includes("INSERT"));
  };
  assert.equal(await marcar("2026-12-31T18:00:00Z"), true);
  assert.equal(pedidos.length, 1, "marcado, e nada desmarcado");
  assert.equal(await marcar("2026-12-25T06:00:00Z"), false);
  assert.ok(pedidos.length > 0, "desmarca");
  assert.equal(await marcar("2026-12-31T18:00:00Z", false), false);
});

test("nascem desligados, e o lembrete pede as duas flags", () => {
  const ambas = { KAMBA_CARRINHO_GUARDADO: "ligada", KAMBA_LEMBRETE_DO_CARRINHO: "ligada" };
  assert.equal(carrinhosGuardados({}), false);
  assert.equal(carrinhosGuardados({ KAMBA_CARRINHO_GUARDADO: "1" }), false);
  assert.equal(lembreteDoCarrinhoLigado({ KAMBA_LEMBRETE_DO_CARRINHO: "ligada" }), false);
  assert.equal(lembreteDoCarrinhoLigado(ambas), true);
});

test("o texto e os botões cabem no que a Meta aceita, e o texto nomeia os dois e o PARAR", () => {
  assert.ok(TEXTO_DO_LEMBRETE.includes("Se responder PARAR, deixa de receber todas as mensagens"));
  assert.ok(TEXTO_DO_LEMBRETE.length <= 1024);
  for (const titulo of [TITULO_DE_VER, TITULO_DE_LARGAR]) {
    assert.ok(titulo.length <= 20, titulo);
    assert.ok(TEXTO_DO_LEMBRETE.includes(`«${titulo}»`), titulo);
  }
});
