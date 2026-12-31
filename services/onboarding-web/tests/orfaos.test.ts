/** A comparação nocturna do que ficou sem loja, no `onboarding-lote` (KAM-537). De quem é cada recurso prova-se em `tests_bd/orfaos.bd.test.ts`. */

import assert from "node:assert/strict";
import { test } from "node:test";

import { Logger } from "@kamba/core-ts/logger";
import { SQL_CONTAS_CONHECIDAS } from "@kamba/core-ts/provisioning";
import { EnvSecretProvider } from "@kamba/core-ts/secrets";

import { ChatwootFalso, ProjectoFalso, nomesDaLoja } from "../../../packages/core-ts/tests/atendimento.apoio.ts";
import { LiteLlmFalso } from "../../../packages/core-ts/tests/litellm.apoio.ts";
import { LINHAS_POR_RECURSO, MetricaDosOrfaos } from "../src/lote/orfaos.ts";
import { portasDoProvisionamento } from "../src/lote/provisionamento.ts";

const LOJAS = [1, 2, 3].map((n) => `${String(n).repeat(8)}-1111-4111-8111-111111111111`);
const SOLTA = "99999999-1111-4111-8111-111111111111";
const DAS_TRES = Date.UTC(2027, 0, 5, 3, 0);

/** Três lojas com tudo, e uma chave, uma conta e um segredo que ficaram. */
async function montar() {
  const [llm, chatwoot, chaves, atendimento] = [new LiteLlmFalso(), new ChatwootFalso(), new ProjectoFalso(), new ProjectoFalso()];
  const linhas: string[] = [];
  const log = new Logger("onboarding-lote", { destino: { write: (l: string) => linhas.push(l) }, estrito: true });
  for (const [i, t] of [...LOJAS, SOLTA].entries()) {
    llm.chaves.push({ key_alias: `tenant-${t}`, token: `resumo-${i}` });
    chatwoot.contas.push({ id: i + 1, name: `kamba-${t}`, utilizadores: [] });
    chaves.segredos[`KAMBA_SECRET_LITELLM_VIRTUAL_KEY__${t.replaceAll("-", "_").toUpperCase()}`] = "valor-secreto";
    for (const n of nomesDaLoja(t)) atendimento.segredos[`KAMBA_SECRET_${n}`] = "valor-secreto";
  }
  // Nada disto é de uma loja, e nada disto se conta.
  llm.chaves.push({ key_alias: "plataforma-screening", token: "x" });
  Object.assign(chaves.segredos, { DOPPLER_CONFIG: "stg", KAMBA_SECRET_LITELLM_SCREENING_KEY: "valor-secreto" });

  const buscarAntes = globalThis.fetch;
  globalThis.fetch = (async (url: string | URL, o: RequestInit = {}) => {
    const { hostname, href } = new URL(String(url));
    if (hostname === "litellm") return llm.buscar(href, o);
    if (hostname === "chatwoot") return chatwoot.buscar(href, o);
    const r = await chaves.ler({ url: href } as never);
    return new Response(r.corpo, { status: r.status });
  }) as typeof fetch;
  const env = {
    KAMBA_PROVISIONAMENTO: "ligado",
    KAMBA_LLM_PROXY_URL: "http://litellm:4000",
    KAMBA_CHATWOOT_URL: "http://chatwoot:3000",
    KAMBA_HND_CALLBACK_URL: "http://worker-canal-hnd:3017",
    KAMBA_LLM_MENSALIDADE_USD_FREE: "7.35",
    KAMBA_SECRET_LITELLM_MASTER_KEY: "mestra",
    KAMBA_SECRET_CHATWOOT_PLATFORM_TOKEN: "plataforma",
    KAMBA_SECRET_DOPPLER_LLM_CHAVES_ESCRITA: "chave",
  };
  const portas = await portasDoProvisionamento({
    base: new EnvSecretProvider({ ambiente: "prod", env }), env, atendimento: await atendimento.cofre(), log: { info() {}, warn() {} } as never,
  });
  assert.ok(typeof portas === "object");
  let voltas = 0;
  let papel = true;
  const sql = {
    query: async (texto: string) => {
      if (texto === SQL_CONTAS_CONHECIDAS) return { rows: [{ conta: "1" }] };
      voltas += 1;
      return {
        rows: LOJAS.map((tenant_id, i) => ({
          atravessa: papel, tenant_id, conta: String(i + 1), tem_chave: true, tem_atendimento: true, criou_chave: true, criou_conta: true,
        })),
      };
    },
  } as never;
  const metrica = new MetricaDosOrfaos();
  return {
    llm, chatwoot, chaves, atendimento, linhas, metrica,
    semPapel: () => void (papel = false),
    voltas: () => voltas,
    correr: (em = DAS_TRES) => metrica.volta(sql, portas.fontesDosOrfaos, log, () => em),
    repor: () => void (globalThis.fetch = buscarAntes),
  };
}

const valores = (exposicao: string) =>
  Object.fromEntries([...exposicao.matchAll(/^recursos_orfaos\{recurso="(\w+)"\} (\d+)$/gm)].map((m) => [m[1], Number(m[2])]));

test("só o que não tem loja se conta, nada se apaga, e o registo não leva nomes nem valores", async (t) => {
  const m = await montar();
  t.after(m.repor);
  assert.match(m.metrica.exposicao(), /^recursos_orfaos_ligado 0$/m);
  assert.deepEqual(valores(m.metrica.exposicao()), {}, "antes da primeira leitura não há zero nenhum");
  await m.correr();
  assert.deepEqual(valores(m.metrica.exposicao()), { chave_llm: 1, conta_atendimento: 1, segredo_llm: 1, segredo_atendimento: 3 });
  assert.match(m.metrica.exposicao(), new RegExp(`^recursos_orfaos_lido_timestamp_seconds\\{recurso="chave_llm"\\} ${DAS_TRES / 1000}$`, "m"));
  assert.match(m.metrica.exposicao(), /^recursos_orfaos_ligado 1$/m);
  const registo = m.linhas.join("");
  assert.equal(m.linhas.filter((l) => l.includes(SOLTA)).length, 6);
  for (const l of LOJAS) assert.ok(!registo.includes(l));
  assert.doesNotMatch(registo, /valor-secreto|KAMBA_SECRET|mestra|resumo-/);
  assert.deepEqual([m.llm.pedidos, m.chatwoot.pedidos], [["/key/list"], ["GET /accounts"]]);
  assert.deepEqual([m.chaves.escritas, m.atendimento.escritas], [[], []]);
});

test("com a criação ligada e por configurar, o alerta vê que ninguém lê", async () => {
  const [metrica, linhas]: [MetricaDosOrfaos, unknown[]] = [new MetricaDosOrfaos(), []];
  await metrica.volta({} as never, null, { info() {}, warn() {}, error: (l: unknown) => void linhas.push(l) } as never);
  assert.match(metrica.exposicao(), /^recursos_orfaos_ligado 1$/m);
  assert.match(metrica.exposicao(), /lido_timestamp_seconds\{recurso="chave_llm"\} 0\n/);
  assert.deepEqual(linhas, [{ outcome: "orfaos_por_ler", error_code: "sem_configuracao" }]);
});

test("corre uma vez por noite, e no arranque", async (t) => {
  const m = await montar();
  t.after(m.repor);
  await m.correr(DAS_TRES - 3_600_000);
  await m.correr(DAS_TRES - 1);
  assert.equal(m.voltas(), 1);
  await m.correr(DAS_TRES);
  await m.correr(DAS_TRES + 23 * 3_600_000);
  assert.equal(m.voltas(), 2);
});

test("uma lista que falha tira a contagem dela, deixa a hora antiga, e repete-se na mesma noite", async (t) => {
  const m = await montar();
  t.after(m.repor);
  await m.correr();
  m.llm.falhaEm = "/key/list";
  const amanha = DAS_TRES + 24 * 3_600_000;
  await m.correr(amanha);
  assert.deepEqual(valores(m.metrica.exposicao()), { conta_atendimento: 1, segredo_llm: 1, segredo_atendimento: 3 });
  assert.match(m.metrica.exposicao(), new RegExp(`lido_timestamp_seconds\\{recurso="chave_llm"\\} ${DAS_TRES / 1000}\n`));
  assert.match(m.linhas.join(""), /orfaos_por_ler_chave_llm/);
  m.llm.falhaEm = null;
  await m.correr(amanha + 3_600_000);
  assert.equal(valores(m.metrica.exposicao())["chave_llm"], 1);
});

test("com as lojas por ver, não há contagem nenhuma", async (t) => {
  const m = await montar();
  t.after(m.repor);
  m.semPapel();
  await m.correr();
  assert.deepEqual(valores(m.metrica.exposicao()), {});
  assert.match(m.metrica.exposicao(), /lido_timestamp_seconds\{recurso="segredo_llm"\} 0\n/, "nunca lida é hora 0, e o alerta vê-a");
  assert.match(m.linhas.join(""), /sem_papel_de_lote/);
});

test("muitos não enchem o registo, e a métrica diz quantos são", async (t) => {
  const m = await montar();
  t.after(m.repor);
  for (let i = 0; i < 50; i += 1) m.llm.chaves.push({ key_alias: `a-mao-${i}`, token: "x" });
  await m.correr();
  assert.equal(valores(m.metrica.exposicao())["chave_llm"], 51);
  assert.equal(m.linhas.filter((l) => l.includes("orfao_chave_llm")).length, LINHAS_POR_RECURSO);
});
