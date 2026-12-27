/**
 * As duas verificações dos pagamentos (KAM-533): o que uma falha não pode esconder.
 *
 * O caminho inteiro corre em `db/tests_entrada/test_verificacao_dos_pagamentos.py`, contra a base e pelo comando do
 * `CronJob`. Aqui só o que uma base boa não mostra: uma loja que falha no meio das outras, e uma escrita que se recusa.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import type { ClienteDeLeitura } from "../src/payments/anomalias.ts";
import { procurarAnomalias, verificarRegisto, type NoLote } from "../src/payments/verificacao.ts";

const LOJAS = ["1", "2", "3"].map((n) => `00000000-0000-4000-8000-00000000000${n}`);
const AGORA = new Date("2026-12-27T12:00:00.000Z");

function base(responder: (sql: string, valores: readonly unknown[]) => Record<string, unknown>[]) {
  const feitas: { sql: string; valores: readonly unknown[] }[] = [];
  const bd: ClienteDeLeitura = {
    query: async (sql, valores = []) => {
      feitas.push({ sql, valores });
      return { rows: responder(sql, valores) };
    },
  };
  const noLote: NoLote = (trabalho) => trabalho(bd);
  return { feitas, noLote, voltas: () => feitas.filter((f) => /payment_checks/.test(f.sql)).map((f) => f.valores) };
}

test("uma loja que falha não esconde as outras, e a volta não conta como boa", async () => {
  let loja = "";
  const { noLote, voltas } = base((sql, valores) => {
    if (/DISTINCT tenant_id/.test(sql)) return LOJAS.map((tenant_id) => ({ tenant_id }));
    if (/set_config/.test(sql)) loja = String(valores[0]);
    if (/FROM platform\.payment_events/.test(sql)) {
      if (loja === LOJAS[1]) throw Object.assign(new Error("x"), { code: "57014" });
      return [{
        id: "7", tenant_id: loja, charge_id: null, account_id: LOJAS[0], tipo_evento: "pagamento_orfao", sequencia: 1,
        valor_minor: "1000", instante: "2026-12-27T11:00:00.000Z",
      }];
    }
    return /registar_sinal/.test(sql) ? [{ id: "1" }] : [];
  });
  const falharam: unknown[] = [];
  const volta = await procurarAnomalias(noLote, AGORA, { contar: false, falhou: (e) => falharam.push((e as { code: string }).code) });
  assert.deepEqual([...volta.vistas], [["pagamento_orfao", 2]]);
  assert.deepEqual([volta.falhas, falharam], [1, ["57014"]]);
  assert.deepEqual(voltas(), [["anomalias", false]]);
});

test("uma anomalia que não se consegue guardar conta como falha, e as outras guardam-se", async () => {
  const abertas: unknown[] = [];
  const escritas: string[] = [];
  const { noLote, voltas } = base((sql, valores) => {
    escritas.push(sql);
    if (/verify_ledger_chain/.test(sql)) {
      return [["a", 1], ["a", 2], ["b", 3]].map(([charge_id, event_id]) => ({ charge_id, event_id, sequencia: 1, falha: "x" }));
    }
    // Dois elos da mesma cobrança são uma anomalia, com a marca dos dois.
    if (/string_agg/.test(sql)) {
      assert.deepEqual(valores[0], ["1", "2", "3"]);
      return [["a", "aa"], ["b", "bb"]].map(([charge_id, marca]) => ({ charge_id, marca }));
    }
    if (/INSERT INTO platform\.payment_anomalies/.test(sql)) {
      if (valores[4] === "a") throw new Error("x");
      abertas.push(valores[3]);
    }
    return [];
  });
  const volta = await verificarRegisto(noLote, { contar: false, falhou: () => undefined });
  assert.deepEqual([...volta.vistas], [["cadeia_partida", 2]]);
  assert.deepEqual(abertas, ["cadeia_partida:b:bb"]);
  assert.equal(escritas.some((sql) => /passou_at = now/.test(sql)), false);
  assert.equal(volta.falhas, 1);
  assert.deepEqual(voltas(), [["registo", false]]);
});

test("contar não escreve nada", async () => {
  const { feitas, noLote } = base((sql) =>
    /verify_ledger_chain/.test(sql)
      ? [{ charge_id: "a", event_id: 1, sequencia: 1, falha: "x" }]
      : /string_agg/.test(sql) ? [{ charge_id: "a", marca: "aa" }] : [],
  );
  const volta = await verificarRegisto(noLote, { contar: true, falhou: () => undefined });
  assert.deepEqual([...volta.vistas], [["cadeia_partida", 1]]);
  assert.deepEqual(feitas.filter((f) => /INSERT|UPDATE|DELETE|registar_/.test(f.sql)), []);
});
