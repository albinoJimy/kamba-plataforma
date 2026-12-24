/**
 * O ponto de entrada do *job* `lembretes` (KAM-438): uma volta, e sai.
 *
 *     node services/com/src/lembretes/varrer.ts
 *
 * Só casca, como o `../orders/varrer_prazo_do_dono.ts`: duas ligações, a volta do
 * `./volta.ts` e o código de saída.
 *
 * ```text
 * KAMBA_LEMBRETES        `ligada`, ou a volta não lê nem escreve nada
 * KAMBA_LEMBRETE_DO_CARRINHO, com a KAMBA_CARRINHO_GUARDADO: também os carrinhos (KAM-393)
 * KAMBA_COM_OPS_DB_URL   kamba_batch   a leitura dos vencidos, sem tenant
 * KAMBA_COM_DB_URL       kamba_app     uma transacção por lembrete e tenant
 * ```
 *
 * Saída: **0** a volta correu e nenhum lembrete falhou; **1** algum falhou, ou a
 * volta não chegou a correr. O `CronJob` não repete: a volta seguinte é a próxima.
 */

import { sairQuandoCair } from "@kamba/core-ts";
import { instalar } from "@kamba/core-ts/logger";
import { comBatch, comTenant } from "@kamba/core-ts/tenant_guard";
import type { ClienteSql as ClienteDaGuarda } from "@kamba/core-ts/tenant_guard";
import { Client } from "pg";

import { SERVICE } from "../meta.ts";
import { lembreteDoCarrinhoLigado, tratadorDosCarrinhos } from "../carrinhos/index.ts";
import { lembretesLigados, type ClienteSql } from "./contrato.ts";
import { tratadorDasMarcacoes } from "./marcacoes.ts";
import { darVolta } from "./volta.ts";

const JOB = "lembretes";
const log = instalar(SERVICE);

function exigir(nome: string): string {
  const valor = process.env[nome]?.trim();
  if (!valor) throw new Error(`falta a variavel ${nome}`);
  return valor;
}

async function principal(): Promise<number> {
  if (!lembretesLigados(process.env)) {
    log.info({ outcome: "lembretes_desligados" });
    return 0;
  }
  const lote = new Client({
    connectionString: exigir("KAMBA_COM_OPS_DB_URL"),
    application_name: `com:${JOB}`,
  });
  sairQuandoCair(lote, "ligacao_do_lote_caiu", log);
  const app = new Client({
    connectionString: exigir("KAMBA_COM_DB_URL"),
    // O `produtor` do `agent.replied` que cada lembrete emite (KAM-266).
    application_name: `com:${JOB}`,
  });
  sairQuandoCair(app, "ligacao_da_app_caiu", log);
  try {
    // Dentro do `try`: uma ligação aberta que não se fecha mantém o processo vivo.
    await lote.connect();
    await app.connect();
    const bdLote = lote as unknown as ClienteSql;
    const bdApp = app as unknown as ClienteSql;
    const inicio = Date.now();
    const r = await darVolta({
      semTenant: (sql, params) =>
        comBatch(bdLote as ClienteDaGuarda, JOB, async () => (await bdLote.query(sql, params)).rows),
      noTenant: (tenantId, trabalho) => comTenant(bdApp as ClienteDaGuarda, tenantId, () => trabalho(bdApp)),
      tratadores: {
        marcacao: tratadorDasMarcacoes(process.env),
        ...(lembreteDoCarrinhoLigado(process.env) ? { carrinho: tratadorDosCarrinhos(process.env) } : {}),
      },
      agora: () => new Date(),
      observar: (v, o) => {
        if (o.desfecho === "falhado") {
          log.excepcao(o.erro, "lembrete_falhado", { tenant_id: v.tenantId });
          return;
        }
        log.info({
          tenant_id: v.tenantId,
          outcome: `lembrete_${o.desfecho}`,
          ...(o.motivo === undefined ? {} : { error_code: o.motivo.toLowerCase() }),
          // Num emitido, quanto saiu depois da hora marcada.
          ...(o.atrasoMs === undefined ? {} : { latency_ms: o.atrasoMs }),
        });
      },
    });
    log.info({
      outcome: r.falhados > 0 ? "lembretes_com_falhas" : "lembretes_ok",
      latency_ms: Date.now() - inicio,
    });
    return r.falhados > 0 ? 1 : 0;
  } finally {
    await lote.end().catch(() => {});
    await app.end().catch(() => {});
  }
}

if (import.meta.main) {
  let codigo = 1;
  try {
    codigo = await principal();
  } catch (erro) {
    log.excepcao(erro, "lembretes_falhou");
  }
  // Explícito: um *socket* pendurado não pode decidir quando o `Job` acaba.
  process.exit(codigo);
}
