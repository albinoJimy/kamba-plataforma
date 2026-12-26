/**
 * O ponto de entrada do *job* `reanalise-do-screening` (KAM-499): uma volta da releitura, e sai.
 *
 *     node services/com/src/releitura/varrer.ts
 *
 * ```text
 * KAMBA_COM_DB_URL                  kamba_app: as decisões, os eventos e a transacção por produto
 * KAMBA_COM_OPS_DB_URL              kamba_batch: o catálogo por ler e o gasto, que atravessam lojas
 * KAMBA_AGR_URL                     o AGR, que tem o classificador
 * KAMBA_SECRET_AGR_SCREENING_TOKEN  a credencial da rota dele
 * ```
 *
 * O que a volta faz está em `packages/core-ts/src/screening/releitura.ts`.
 *
 * Saída: **0** a volta fez o que lhe cabia, mesmo que fique trabalho para a seguinte; **1** o classificador não
 * respondeu, ou a volta não chegou ao fim. O `CronJob` não repete: a volta seguinte continua.
 */

import { sairQuandoCair } from "@kamba/core-ts";
import { instalar } from "@kamba/core-ts/logger";
import {
  classificadorPeloAgr,
  darVoltaDaReleitura,
  politicaCorrente,
  type ClienteSql,
} from "@kamba/core-ts/screening";
import { EnvSecretProvider } from "@kamba/core-ts/secrets";
import { comBatch, type ClienteSql as ClienteDaGuarda } from "@kamba/core-ts/tenant_guard";
import { Client } from "pg";

import { SERVICE } from "../meta.ts";

/** Com `_`: o `comBatch` não aceita hífenes, e o nome do `CronJob` não aceita outra coisa. */
const JOB = "reanalise_do_screening";
const log = instalar(SERVICE);

function variavel(nome: string): string {
  const valor = process.env[nome]?.trim();
  if (!valor) throw new Error(`falta a variavel ${nome}`);
  return valor;
}

async function principal(): Promise<number> {
  const ambiente = variavel("KAMBA_ENV");
  if (ambiente !== "dev" && ambiente !== "staging" && ambiente !== "prod") throw new Error("KAMBA_ENV desconhecido");
  const segredos = new EnvSecretProvider({ ambiente });
  const classificador = classificadorPeloAgr({
    url: variavel("KAMBA_AGR_URL").replace(/\/+$/, ""),
    credencial: () => segredos.get("agr_screening_token"),
    fetch: globalThis.fetch,
  });
  const inicio = Date.now();
  const app = new Client({ connectionString: variavel("KAMBA_COM_DB_URL"), application_name: `com:${JOB}` });
  const batch = new Client({ connectionString: variavel("KAMBA_COM_OPS_DB_URL"), application_name: `com:${JOB}` });
  sairQuandoCair(app, "ligacao_do_job_caiu", log);
  sairQuandoCair(batch, "ligacao_do_job_caiu", log);
  const noLote: ClienteSql = {
    query: (texto, valores) =>
      comBatch(batch as unknown as ClienteDaGuarda, JOB, () => (batch as unknown as ClienteSql).query(texto, valores)),
  };
  try {
    // Dentro do `try`: uma ligação aberta que não se fecha mantém o processo vivo.
    await app.connect();
    await batch.connect();
    const r = await darVoltaDaReleitura({
      app: app as unknown as ClienteSql,
      batch: noLote,
      politica: politicaCorrente(),
      classificador,
    });
    const linha = { outcome: `releitura_${r.parou ?? "em_dia"}`, latency_ms: Date.now() - inicio };
    if (r.ilegiveis > 0) log.warn({ outcome: "releitura_com_ilegiveis" });
    if (r.parou === "classificador_em_baixo") {
      log.error({ ...linha, error_code: "classificador_em_baixo" });
      return 1;
    }
    if (r.parou === "gasto" || r.parou === "com_textos_por_ler") log.warn(linha);
    else log.info(linha);
    return 0;
  } finally {
    await Promise.allSettled([app.end(), batch.end()]);
  }
}

if (import.meta.main) {
  let codigo = 1;
  try {
    codigo = await principal();
  } catch (erro) {
    log.excepcao(erro, "releitura_falhou");
  }
  // Explícito: um *socket* pendurado não pode decidir quando o `Job` acaba.
  process.exit(codigo);
}
