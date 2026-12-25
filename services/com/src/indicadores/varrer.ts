/**
 * O ponto de entrada do *job* `indicadores` (KAM-412): as contas de cada loja até ontem, e sai.
 *
 *     node services/com/src/indicadores/varrer.ts
 *
 * ```text
 * KAMBA_INDICADORES        `ligada`, ou a volta não lê nem escreve nada
 * KAMBA_CARRINHO_GUARDADO  `ligada`, ou os carrinhos ficam «sem dados»
 * KAMBA_COM_DB_URL         kamba_app
 * KAMBA_COM_OPS_DB_URL     kamba_batch
 * ```
 *
 * **Uma ligação de cada vez**, sem *pool*, e uma loja de cada vez. As fichas fundidas leem-se antes, como `kamba_app`:
 * o `kamba_batch` não lê a `contacts`, e o `kamba_app` não lê a `tool_audit`.
 *
 * Saída: **0** as contas fizeram-se; **1** as de alguma loja falharam, ou a volta não chegou a correr. O
 * `CronJob` não repete: a volta seguinte refaz os trinta dias.
 */

import { sairQuandoCair } from "@kamba/core-ts";
import { instalar } from "@kamba/core-ts/logger";
import { comBatch, comTenant } from "@kamba/core-ts/tenant_guard";
import type { ClienteSql as ClienteDaGuarda } from "@kamba/core-ts/tenant_guard";
import { Client } from "pg";

import { VARIAVEL_DO_CARRINHO_GUARDADO } from "../carrinhos/contrato.ts";
import { SERVICE } from "../meta.ts";
import type { ClienteSql } from "../orders/contrato.ts";
import { darVolta, diaDeLuanda, indicadoresLigados, lerPessoas, listarLojas, type Pessoas } from "./index.ts";

const JOB = "indicadores";
const log = instalar(SERVICE);

function cadeia(variavel: string): string {
  const url = process.env[variavel]?.trim();
  if (!url) throw new Error(`falta a variavel ${variavel}`);
  return url;
}

/** Abre, usa e fecha uma ligação: a seguinte só abre depois. */
async function comLigacao<T>(url: string, trabalho: (c: Client) => Promise<T>): Promise<T> {
  const cliente = new Client({ connectionString: url, application_name: `com:${JOB}` });
  sairQuandoCair(cliente, "ligacao_do_job_caiu", log);
  try {
    // Dentro do `try`: uma ligação aberta que não se fecha mantém o processo vivo.
    await cliente.connect();
    return await trabalho(cliente);
  } finally {
    await cliente.end().catch(() => {});
  }
}

const noLote = <T>(c: Client, trabalho: (c: ClienteSql) => Promise<T>): Promise<T> =>
  comBatch(c as unknown as ClienteDaGuarda, JOB, () => trabalho(c as unknown as ClienteSql));

async function principal(): Promise<number> {
  if (!indicadoresLigados(process.env)) {
    log.info({ outcome: "indicadores_desligados" });
    return 0;
  }
  const daApp = cadeia("KAMBA_COM_DB_URL");
  const doLote = cadeia("KAMBA_COM_OPS_DB_URL");
  const inicio = Date.now();
  const falhou = (tenantId: string, erro: unknown): void => log.excepcao(erro, "indicadores_da_loja_falharam", { tenant_id: tenantId });
  const lojas = await comLigacao(doLote, (c) => noLote(c, listarLojas));
  const pessoas = new Map<string, Pessoas>();
  await comLigacao(daApp, async (c) => {
    for (const loja of lojas) {
      try {
        pessoas.set(loja, await comTenant(c as unknown as ClienteDaGuarda, loja, () => lerPessoas(c as unknown as ClienteSql, loja)));
      } catch (erro) {
        falhou(loja, erro);
      }
    }
  });
  const r = await comLigacao(doLote, (c) =>
    darVolta((trabalho) => noLote(c, trabalho), pessoas, {
      hoje: diaDeLuanda(new Date()),
      carrinhoLigado: process.env[VARIAVEL_DO_CARRINHO_GUARDADO]?.trim() === "ligada",
      falhou,
    }),
  );
  const falhadas = r.falhadas + lojas.length - pessoas.size;
  log.info({ outcome: falhadas > 0 ? "indicadores_com_falhas" : "indicadores_ok", latency_ms: Date.now() - inicio });
  return falhadas > 0 ? 1 : 0;
}

if (import.meta.main) {
  let codigo = 1;
  try {
    codigo = await principal();
  } catch (erro) {
    log.excepcao(erro, "indicadores_falhou");
  }
  // Explícito: um *socket* pendurado não pode decidir quando o `Job` acaba.
  process.exit(codigo);
}
