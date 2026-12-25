/**
 * Os indicadores de vendas (KAM-412), sem base: os dias de Luanda, a flag e a volta por todas as lojas.
 *
 * As contas medem-se contra a base em `db/tests_entrada/test_indicadores.py`.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import { darVolta, diaDeLuanda, indicadoresLigados, SQL_CALCULAR, SQL_LIMPAR, ultimoDiaEsperado } from "../src/indicadores/index.ts";
import type { ClienteSql } from "../src/orders/contrato.ts";

test("o dia é o de Luanda, uma hora à frente do UTC", () => {
  assert.equal(diaDeLuanda(new Date("2026-12-24T22:59:59Z")), "2026-12-24");
  assert.equal(diaDeLuanda(new Date("2026-12-24T23:00:00Z")), "2026-12-25");
});

test("as contas de ontem só faltam três horas depois da meia-noite de Luanda", () => {
  assert.equal(ultimoDiaEsperado(new Date("2026-12-25T01:59:59Z")), "2026-12-23");
  assert.equal(ultimoDiaEsperado(new Date("2026-12-25T02:00:00Z")), "2026-12-24");
  assert.equal(ultimoDiaEsperado(new Date("2026-12-25T22:59:59Z")), "2026-12-24");
});

test("só «ligada» liga", () => {
  assert.equal(indicadoresLigados({ KAMBA_INDICADORES: " ligada " }), true);
  for (const v of [undefined, "", "1", "true", "desligada"]) assert.equal(indicadoresLigados({ KAMBA_INDICADORES: v }), false, v);
});

test("uma loja que falha não pára a volta, e cada loja tem a sua transacção", async () => {
  const pedidos: (readonly [number, string, unknown])[] = [];
  let lote = 0;
  const falhadas: string[] = [];
  const volta = await darVolta(
    async (fn) => {
      const este = ++lote;
      return await fn({
        async query(sql: string, valores?: readonly unknown[]) {
          pedidos.push([este, sql, valores?.[0]]);
          if (sql === SQL_CALCULAR && valores?.[0] === "b") throw new Error("falhou");
          return { rows: [], rowCount: 0 };
        },
      } as unknown as ClienteSql);
    },
    new Map(["a", "b", "c"].map((loja) => [loja, { fundidos: "[]", donos: "[]" }])),
    { hoje: "2026-12-25", carrinhoLigado: true, falhou: (loja) => falhadas.push(loja) },
  );
  assert.deepEqual(falhadas, ["b"]);
  assert.deepEqual(volta, { lojas: 3, falhadas: 1 });
  assert.deepEqual(
    pedidos.filter(([, sql]) => sql === SQL_CALCULAR).map(([l, , loja]) => [l, loja]),
    [[1, "a"], [2, "b"], [3, "c"]],
  );
  assert.equal(pedidos.filter(([, sql]) => sql === SQL_LIMPAR[0]).length, 2);
});
