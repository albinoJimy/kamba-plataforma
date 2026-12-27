/** O que a criação de lojas pede ao ambiente, e o que conta para o alerta (KAM-530). */

import assert from "node:assert/strict";
import { test } from "node:test";

import { Logger } from "@kamba/core-ts/logger";
import { EnvSecretProvider } from "@kamba/core-ts/secrets";

import { ProjectoFalso } from "../../../packages/core-ts/tests/atendimento.apoio.ts";
import { LojasParadas, portasDoProvisionamento, registarVoltaDoProvisionamento } from "../src/lote/provisionamento.ts";

const LOJA = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const TUDO: Record<string, string> = {
  KAMBA_PROVISIONAMENTO: "ligado",
  KAMBA_LLM_PROXY_URL: "http://litellm:4000",
  KAMBA_CHATWOOT_URL: "http://chatwoot:3000",
  KAMBA_HND_CALLBACK_URL: "http://hnd",
  KAMBA_LLM_MENSALIDADE_USD_FREE: "49",
  KAMBA_SECRET_LITELLM_MASTER_KEY: "mestra-de-ensaio",
  KAMBA_SECRET_CHATWOOT_PLATFORM_TOKEN: "plataforma-de-ensaio",
  KAMBA_SECRET_DOPPLER_LLM_CHAVES_ESCRITA: "escrita-de-ensaio",
};

function registo() {
  const linhas: string[] = [];
  // O *logger* verdadeiro e estrito: um campo que ele recusasse levantava aqui.
  const log = new Logger("onboarding-lote", { destino: { write: (l: string) => linhas.push(l) }, estrito: true });
  const ditas = () => linhas.map((l) => {
    const { outcome, error_code, tenant_id } = JSON.parse(l) as Record<string, string | undefined>;
    return [outcome, error_code, tenant_id].filter((x) => x !== undefined).join(" ");
  });
  return { log, linhas, ditas };
}

async function pedir(env: Record<string, string | undefined>, comAtendimento = true) {
  const r = registo();
  const limpo = Object.fromEntries(Object.entries(env).filter(([, v]) => v !== undefined)) as Record<string, string>;
  const portas = await portasDoProvisionamento({
    base: new EnvSecretProvider({ ambiente: "prod", env: limpo }),
    env: limpo,
    atendimento: comAtendimento ? await new ProjectoFalso().cofre() : null,
    log: r.log,
  });
  return { portas, ditas: r.ditas(), linhas: r.linhas };
}

test("só «ligado» liga, e desligado não se lê segredo nenhum", async () => {
  for (const valor of [undefined, "", "desligado", "true", "Ligado"]) {
    const r = await pedir({ KAMBA_PROVISIONAMENTO: valor });
    assert.equal(r.portas, "desligado", String(valor));
    assert.deepEqual(r.ditas, ["provisionamento_desligado"]);
  }
});

test("com tudo há portas, com o orçamento do plano, e nenhum valor vai ao registo", async () => {
  const r = await pedir(TUDO);
  assert.ok(typeof r.portas === "object");
  assert.equal(r.portas.orcamento, 7.35);
  assert.deepEqual(r.ditas, ["provisionamento_ligado"]);
  assert.ok(!r.linhas.join("").includes("de-ensaio"));
});

test("cada falta, sozinha, impede de começar e diz-se pelo nome", async () => {
  const faltas: [string, string][] = [
    ["KAMBA_LLM_PROXY_URL", "kamba_llm_proxy_url"],
    ["KAMBA_CHATWOOT_URL", "kamba_chatwoot_url"],
    ["KAMBA_HND_CALLBACK_URL", "kamba_hnd_callback_url"],
    ["KAMBA_LLM_MENSALIDADE_USD_FREE", "kamba_llm_mensalidade_usd_free"],
    ["KAMBA_SECRET_LITELLM_MASTER_KEY", "litellm_master_key"],
    ["KAMBA_SECRET_CHATWOOT_PLATFORM_TOKEN", "chatwoot_platform_token"],
    ["KAMBA_SECRET_DOPPLER_LLM_CHAVES_ESCRITA", "doppler_llm_chaves_escrita"],
  ];
  for (const [variavel, dita] of faltas) {
    const r = await pedir({ ...TUDO, [variavel]: undefined });
    assert.equal(r.portas, "sem_configuracao", variavel);
    assert.deepEqual(r.ditas, [`provisionamento_sem_configuracao ${dita}`]);
  }
  const r = await pedir(TUDO, false);
  assert.equal(r.portas, "sem_configuracao");
  assert.deepEqual(r.ditas, ["provisionamento_sem_configuracao doppler_atendimento_escrita"]);
});

test("a volta conta as paradas por motivo, e uma contagem que falhou tira a série", () => {
  const metrica = new LojasParadas();
  const { log, ditas } = registo();
  const volta = { criadas: 1, desfeitas: 0, escaladas: [{ tenantId: LOJA, passo: "chave_llm" }], falhas: [{ tenantId: null, codigo: "sql_42501" }] };
  registarVoltaDoProvisionamento(log, { ...volta, paradas: { escalada: 2, atrasada: 0, por_desfazer: 0, sem_configuracao: 1, desligado: 0 } } as never, metrica);
  assert.match(metrica.exposicao(), /saga_lojas_paradas\{motivo="escalada"\} 2\n/);
  assert.match(metrica.exposicao(), /motivo="sem_configuracao"\} 1\n/);
  assert.deepEqual(ditas(), [`loja_por_nascer_escalada chave_llm ${LOJA}`, "provisionamento_falhou sql_42501", "lojas_criadas"]);
  registarVoltaDoProvisionamento(log, { criadas: 0, desfeitas: 0, escaladas: [], falhas: [], paradas: null } as never, metrica);
  assert.doesNotMatch(metrica.exposicao(), /motivo=/);
});
