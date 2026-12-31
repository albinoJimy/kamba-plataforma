/**
 * O ponto de entrada do *job* `reconciliacao-de-encomendas` (critério 7 do KAM-044): uma volta por todas as lojas, e sai.
 *
 *     node services/com/src/orders/varrer_reconciliacao.ts
 *
 * ```text
 * KAMBA_RECONCILIACAO_DAS_ENCOMENDAS   `ligada`, ou a volta não lê nem escreve nada
 * KAMBA_COM_OPS_DB_URL                 kamba_batch   a lista das lojas, e a hora da última volta sem falhas
 * KAMBA_COM_DB_URL                     kamba_app     uma transacção por loja, e outra por correcção
 * ```
 *
 * **Uma ligação de cada vez.** Só casca: o que se procura e o que se corrige está no `./reconcile.ts`.
 *
 * Saída: **0** a volta correu, mesmo que fique uma divergência aberta (é o alerta que a diz); **1** uma loja não se leu,
 * uma correcção rebentou, ou a volta não chegou a correr. O `CronJob` não repete: a seguinte é daí a 5 minutos.
 */

import { sairQuandoCair } from "@kamba/core-ts";
import { instalar } from "@kamba/core-ts/logger";
import { comBatch, comTenant, type ClienteSql as ClienteDaGuarda } from "@kamba/core-ts/tenant_guard";
import { Client } from "pg";

import { SERVICE } from "../meta.ts";
import type { ClienteSql } from "../port/contrato.ts";
import { exigirTenant, repoBase } from "../repo-base/index.ts";
import type { ClienteSql as ClienteDasEncomendas } from "./contrato.ts";
import { SQL_MARCAR_VOLTA } from "../payments/verificacao.ts";
import { SQL_LOJAS_A_RECONCILIAR, darVolta } from "./reconcile.ts";

export const VARIAVEL_DA_RECONCILIACAO = "KAMBA_RECONCILIACAO_DAS_ENCOMENDAS";

/** Com `_`: o `comBatch` não aceita hífenes, e o nome do `CronJob` não aceita outra coisa. */
const JOB = "reconciliacao_de_encomendas";
const log = instalar(SERVICE);

/** Abre, usa e fecha uma ligação: a seguinte só abre depois. */
async function comLigacao<T>(variavel: string, trabalho: (c: Client) => Promise<T>): Promise<T> {
  const url = process.env[variavel]?.trim();
  if (!url) throw new Error(`falta a variavel ${variavel}`);
  const cliente = new Client({ connectionString: url, application_name: `com:${JOB}`, lock_timeout: 10_000 });
  sairQuandoCair(cliente, "ligacao_do_job_caiu", log);
  try {
    // Dentro do `try`: uma ligação aberta que não se fecha mantém o processo vivo.
    await cliente.connect();
    return await trabalho(cliente);
  } finally {
    await cliente.end().catch(() => {});
  }
}

async function principal(): Promise<number> {
  if (process.env[VARIAVEL_DA_RECONCILIACAO]?.trim() !== "ligada") {
    log.info({ outcome: "reconciliacao_desligada" });
    return 0;
  }
  const inicio = Date.now();
  const lojas = await comLigacao("KAMBA_COM_OPS_DB_URL", (c) =>
    comBatch(c as unknown as ClienteDaGuarda, JOB, async () =>
      (await c.query<{ id: string }>(SQL_LOJAS_A_RECONCILIAR)).rows.map((l) => l.id),
    ),
  );
  const r = await comLigacao("KAMBA_COM_DB_URL", (c) => {
    const bd = c as unknown as ClienteSql;
    return darVolta(lojas, {
      noTenant: (tenantId, trabalho) =>
        comTenant(bd as ClienteDaGuarda, tenantId, async () => {
          await exigirTenant(bd, tenantId);
          return trabalho({
            ctx: { tenantId, actor: { kind: "sistema", id: JOB }, traceId: `${JOB}:${tenantId}` },
            repo: repoBase(bd, tenantId),
            emitir: c as unknown as ClienteDasEncomendas,
          });
        }),
      observar: (tenantId, d, desfecho) => log.info({ tenant_id: tenantId, outcome: `reconciliacao_${d.tipo}_${desfecho}` }),
      falhou: (tenantId, erro) => log.excepcao(erro, "reconciliacao_da_loja_falhou", { tenant_id: tenantId }),
    });
  });
  // É por aqui que se sabe que a tarefa parou (`com_reconciliacao_por_correr_age_seconds`).
  await comLigacao("KAMBA_COM_OPS_DB_URL", (c) =>
    comBatch(c as unknown as ClienteDaGuarda, JOB, () => c.query(SQL_MARCAR_VOLTA, ["encomendas", r.falhadas === 0])),
  );
  log.info({ outcome: r.falhadas > 0 ? "reconciliacao_com_falhas" : "reconciliacao_ok", latency_ms: Date.now() - inicio });
  return r.falhadas > 0 ? 1 : 0;
}

if (import.meta.main) {
  let codigo = 1;
  try {
    codigo = await principal();
  } catch (erro) {
    log.excepcao(erro, "reconciliacao_falhou");
  }
  // Explícito: um *socket* pendurado não pode decidir quando o `Job` acaba.
  process.exit(codigo);
}
