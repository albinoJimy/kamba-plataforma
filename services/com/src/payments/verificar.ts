/**
 * O ponto de entrada das duas tarefas que verificam os pagamentos (KAM-533): uma volta, e sai.
 *
 *     node services/com/src/payments/verificar.ts registo             a do dia
 *     node services/com/src/payments/verificar.ts anomalias           a de quinze em quinze minutos
 *     node services/com/src/payments/verificar.ts <qual> --contar     só diz quantas anomalias acendia; corre com a flag desligada
 *
 * ```text
 * KAMBA_VERIFICACAO_DOS_PAGAMENTOS  `ligada`, ou a volta não lê nem escreve nada
 * KAMBA_COM_OPS_DB_URL              kamba_batch
 * ```
 *
 * Saída: **0** a volta correu, mesmo que tenha encontrado anomalias; **1** falhou alguma leitura, alguma loja, ou a volta
 * não chegou a correr. O `CronJob` não repete: a volta seguinte lê tudo outra vez, menos o que só a última hora mostrava.
 */

import { sairQuandoCair } from "@kamba/core-ts";
import { instalar } from "@kamba/core-ts/logger";
import { comBatch } from "@kamba/core-ts/tenant_guard";
import type { ClienteSql as ClienteDaGuarda } from "@kamba/core-ts/tenant_guard";
import { Client } from "pg";

import { SERVICE } from "../meta.ts";
import type { ClienteDeLeitura } from "./anomalias.ts";
import { procurarAnomalias, VERIFICACOES, verificarRegisto, type NoLote, type OpcoesDaVolta, type Verificacao } from "./verificacao.ts";

const log = instalar(SERVICE);

async function principal(argumentos: readonly string[]): Promise<number> {
  const [pedida, modo] = argumentos;
  const qual = VERIFICACOES.find((v): v is Verificacao => v === pedida);
  if (qual === undefined || (modo !== undefined && modo !== "--contar")) {
    throw new Error(`pede-se assim: verificar.ts <${VERIFICACOES.join("|")}> [--contar]`);
  }
  const contar = modo === "--contar";
  if (!contar && process.env["KAMBA_VERIFICACAO_DOS_PAGAMENTOS"]?.trim() !== "ligada") {
    log.info({ outcome: "verificacao_dos_pagamentos_desligada" });
    return 0;
  }
  const url = process.env["KAMBA_COM_OPS_DB_URL"]?.trim();
  if (!url) throw new Error("falta a variavel KAMBA_COM_OPS_DB_URL");
  const job = `pagamentos_${qual}`;
  const inicio = Date.now();
  const cliente = new Client({ connectionString: url, application_name: `com:${job}` });
  sairQuandoCair(cliente, "ligacao_do_job_caiu", log);
  try {
    // Dentro do `try`: uma ligação aberta que não se fecha mantém o processo vivo.
    await cliente.connect();
    const noLote: NoLote = (trabalho) =>
      comBatch(cliente as unknown as ClienteDaGuarda, job, () => trabalho(cliente as unknown as ClienteDeLeitura));
    const opcoes: OpcoesDaVolta = {
      contar,
      // O SQLSTATE, que a classe do erro não diz: distingue um privilégio que falta de um prazo que acabou.
      falhou: (erro, tenantId) => {
        const outcome = "verificacao_dos_pagamentos_incompleta";
        const error_code = (erro as { code?: string }).code ?? (erro as Error).name;
        if (tenantId === null) log.error({ outcome, error_code });
        else log.error({ outcome, error_code, tenant_id: tenantId });
      },
    };
    const { vistas, falhas } =
      qual === "registo" ? await verificarRegisto(noLote, opcoes) : await procurarAnomalias(noLote, new Date(), opcoes);
    // Sem loja nem cobrança: isso lê-se na consola.
    for (const [tipo, quantas] of vistas) log.warn({ outcome: `${contar ? "contadas" : "vistas"}_${tipo}_${quantas}` });
    log.info({ outcome: falhas > 0 ? `${qual}_com_falhas` : `${qual}_ok`, latency_ms: Date.now() - inicio });
    return falhas > 0 ? 1 : 0;
  } finally {
    await cliente.end().catch(() => {});
  }
}

if (import.meta.main) {
  let codigo = 1;
  try {
    codigo = await principal(process.argv.slice(2));
  } catch (erro) {
    log.excepcao(erro, "verificacao_dos_pagamentos_falhou");
  }
  // Explícito: um *socket* pendurado não pode decidir quando o `Job` acaba.
  process.exit(codigo);
}
