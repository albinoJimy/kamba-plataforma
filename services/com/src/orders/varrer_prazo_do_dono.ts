/**
 * O ponto de entrada do varrimento do prazo do dono (KAM-280): uma volta, e sai.
 *
 *     node services/com/src/orders/varrer_prazo_do_dono.ts
 *
 * Quem o chama a horas é o `CronJob` `prazo-do-dono` de `staging`
 * (`infra/k3s/staging/jobs.yaml`). **Só casca**, como o `payments/consumidor.ts`:
 * a volta vive no `./prazo_do_dono.ts` e mede-se lá; aqui há duas ligações e o
 * código de saída.
 *
 * ```text
 * KAMBA_COM_OPS_DB_URL   kamba_batch   a leitura das vencidas, sem tenant
 * KAMBA_COM_DB_URL       kamba_app     a expiração, uma transacção por encomenda e tenant
 * ```
 *
 * Saída: **0** a volta correu e nenhuma encomenda falhou; **1** alguma falhou, ou
 * a volta não chegou a correr. O `CronJob` não repete (`backoffLimit: 0`): a
 * volta seguinte é a de cinco minutos depois.
 */

import { instalar } from "@kamba/core-ts/logger";
import { comBatch, comTenant } from "@kamba/core-ts/tenant_guard";
import type { ClienteSql as ClienteDaGuarda } from "@kamba/core-ts/tenant_guard";
import { Client } from "pg";

import { SERVICE } from "../meta.ts";
import type { ClienteSql } from "../port/contrato.ts";
import type { ClienteSql as ClienteDasEncomendas } from "./contrato.ts";
import { idsDoRegisto, repoBase } from "../repo-base/index.ts";
import {
  JOB_DO_PRAZO_DO_DONO,
  ctxDoPrazo,
  varrerPrazosDoDono,
  type PortaDoPrazo,
} from "./prazo_do_dono.ts";

const log = instalar(SERVICE);

function exigir(nome: string): string {
  const valor = process.env[nome]?.trim();
  if (!valor) throw new Error(`falta a variavel ${nome}`);
  return valor;
}

async function principal(): Promise<number> {
  const lote = new Client({
    connectionString: exigir("KAMBA_COM_OPS_DB_URL"),
    application_name: `com:${JOB_DO_PRAZO_DO_DONO}`,
  });
  const app = new Client({
    connectionString: exigir("KAMBA_COM_DB_URL"),
    // O `produtor` do `order.cancelled` que a expiração emite (KAM-266).
    application_name: `com:${JOB_DO_PRAZO_DO_DONO}`,
  });
  try {
    // **Dentro do `try`**: uma ligacao aberta que nao se fecha mantem o processo
    // vivo, e o `Job` morria pelo prazo em vez de sair com 1 (revisao adversarial).
    await lote.connect();
    await app.connect();
    // O `pg` devolve `{ rows }`: e a forma do `ClienteSql` do COM, e a guarda so
    // precisa do `query`. O mesmo molde do `server.ts`.
    const bdLote = lote as unknown as ClienteSql;
    const bdApp = app as unknown as ClienteSql;
    const emitirApp = app as unknown as ClienteDasEncomendas;
    const porta: PortaDoPrazo = {
      semTenant: (sql, params) =>
        comBatch(bdLote as ClienteDaGuarda, JOB_DO_PRAZO_DO_DONO, async () => {
          const r = await bdLote.query(sql, params);
          return r.rows;
        }),
      noTenant: (p, trabalho) =>
        comTenant(bdApp as ClienteDaGuarda, p.tenantId, async () => {
          const ids = await idsDoRegisto(bdApp, p.tenantId);
          return trabalho({
            ctx: ctxDoPrazo(p),
            repo: repoBase(bdApp, p.tenantId, ids.merchantId),
            emitir: emitirApp,
          });
        }),
      agora: () => new Date(),
      observar: (p, d) =>
        log.info({ tenant_id: p.tenantId, outcome: `prazo_do_dono_${d}` }),
    };
    const inicio = Date.now();
    const r = await varrerPrazosDoDono(porta);
    log.info({
      outcome: r.falhadas > 0 ? "prazo_do_dono_com_falhas" : "prazo_do_dono_ok",
      latency_ms: Date.now() - inicio,
    });
    return r.falhadas > 0 ? 1 : 0;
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
    log.excepcao(erro, "prazo_do_dono_falhou");
  }
  // Explicito: um *socket* que ficasse pendurado nao pode decidir quando o `Job` acaba.
  process.exit(codigo);
}
