/** O aviso antes de uma loja esgotar o tecto de gasto do modelo (KAM-571). */

import assert from "node:assert/strict";
import { test } from "node:test";

import { Logger } from "@kamba/core-ts/logger";
import type { OrcamentoDeUmaLoja } from "@kamba/core-ts/offboarding";
import { EnvSecretProvider } from "@kamba/core-ts/secrets";

import { LiteLlmFalso } from "../../../packages/core-ts/tests/litellm.apoio.ts";
import { OrcamentosDasLojas, estadoDoOrcamento, leitorDosOrcamentos } from "../src/lote/orcamentos.ts";

const A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const loja = (tenantId: string, gasto: number): OrcamentoDeUmaLoja => ({ tenantId, gasto, tecto: 7.35 });

function registo() {
  const linhas: string[] = [];
  const log = new Logger("onboarding-lote", { destino: { write: (l: string) => linhas.push(l) }, estrito: true });
  const ditas = () => linhas.splice(0).map((l) => {
    const { outcome, error_code, tenant_id } = JSON.parse(l) as Record<string, string | undefined>;
    return [outcome, error_code, tenant_id].filter((x) => x !== undefined).join(" ");
  });
  return { log, ditas };
}

const series = (m: OrcamentosDasLojas) => m.exposicao().split("\n").filter((l) => l !== "" && !l.startsWith("#"));

test("avisa aos 80 %, e é esgotado quando a conversa pára, antes do tecto", () => {
  assert.deepEqual([0, 7.9, 8, 9.4, 9.5, 10, 11].map((gasto) => estadoDoOrcamento({ gasto, tecto: 10 })),
    [null, null, "perto", "perto", "esgotado", "esgotado", "esgotado"]);
});

test("a métrica conta por estado e o registo diz a loja, quando muda e uma vez por dia", async () => {
  const m = new OrcamentosDasLojas();
  const r = registo();
  assert.deepEqual(series(m), [], "sem leitura não há série");
  await m.ler(async () => [loja(A, 6), loja(B, 1)], r.log);
  assert.deepEqual(series(m), ['llm_orcamento_lojas{estado="perto"} 1', 'llm_orcamento_lojas{estado="esgotado"} 0']);
  assert.deepEqual(r.ditas(), [`orcamento_do_modelo_perto ${A}`]);
  await m.ler(async () => [loja(A, 6.5), loja(B, 1)], r.log);
  assert.deepEqual(r.ditas(), []);
  await m.ler(async () => [loja(A, 7.4), loja(B, 1)], r.log);
  assert.deepEqual(r.ditas(), [`orcamento_do_modelo_esgotado ${A}`]);
  assert.deepEqual(series(m), ['llm_orcamento_lojas{estado="perto"} 0', 'llm_orcamento_lojas{estado="esgotado"} 1']);
  // O alerta dura semanas: no dia seguinte a loja volta ao registo, e uma vez só.
  const amanha = new Date(Date.now() + 86_400_000);
  await m.ler(async () => [loja(A, 7.4)], r.log, amanha);
  await m.ler(async () => [loja(A, 7.4)], r.log, amanha);
  assert.deepEqual(r.ditas(), [`orcamento_do_modelo_esgotado ${A}`]);
  // O ciclo recomeça, e o seguinte volta a avisar.
  await m.ler(async () => [loja(A, 0), loja(B, 1)], r.log);
  await m.ler(async () => [loja(A, 6), loja(B, 1)], r.log);
  assert.deepEqual(r.ditas(), [`orcamento_do_modelo_perto ${A}`]);
});

test("uma leitura que falha tira a série, não cita o proxy e não repete o aviso ao voltar", async () => {
  const m = new OrcamentosDasLojas();
  const r = registo();
  await m.ler(async () => [loja(A, 6)], r.log);
  r.ditas();
  await m.ler(async () => Promise.reject(new TypeError("fetch failed http://litellm")), r.log);
  assert.deepEqual(series(m), []);
  assert.deepEqual(r.ditas(), ["orcamentos_por_ler TypeError"]);
  await m.ler(async () => [loja(A, 6)], r.log);
  assert.deepEqual(r.ditas(), []);
});

test("do ambiente ao proxy: só as lojas com tecto, e um valor ilegível lança", async () => {
  const p = new LiteLlmFalso();
  p.chaves.push(
    { key_alias: `tenant-${A}`, max_budget: 7.35, spend: 6 },
    { key_alias: `tenant-${B}`, max_budget: 0, spend: 0 },
    { key_alias: "plataforma-screening", max_budget: 5, spend: 5 },
    { key_alias: "tenant-a-mao", max_budget: 5, spend: 5 },
    { key_alias: null, max_budget: 5, spend: 5 },
  );
  const env: Record<string, string> = { KAMBA_LLM_PROXY_URL: "http://litellm:4000", KAMBA_SECRET_LITELLM_MASTER_KEY: "m1" };
  const chaves: string[] = [];
  const buscar = (async (url: string, o: RequestInit) => {
    chaves.push(String((o.headers as Record<string, string>)["authorization"]));
    assert.ok(o.signal instanceof AbortSignal, "o pedido tem limite de tempo");
    return p.buscar(url, o);
  }) as typeof fetch;
  const ler = leitorDosOrcamentos({ cofre: new EnvSecretProvider({ ambiente: "prod", env }), env, buscar });
  assert.deepEqual(await ler(), [{ tenantId: A, gasto: 6, tecto: 7.35 }]);
  assert.deepEqual(chaves, ["Bearer m1"]);
  for (const mau of [{ spend: undefined }, { max_budget: "7.35" }]) {
    const boa = { ...p.chaves[0]! };
    Object.assign(p.chaves[0]!, mau);
    await assert.rejects(ler(), /ilegível/);
    const r = registo();
    await new OrcamentosDasLojas().ler(ler, r.log);
    assert.deepEqual(r.ditas(), ["orcamentos_por_ler litellm_200"]);
    p.chaves[0] = boa;
  }
  await assert.rejects(leitorDosOrcamentos({ cofre: new EnvSecretProvider({ ambiente: "prod", env }), env: {}, buscar })(), /KAMBA_LLM_PROXY_URL/);
});
