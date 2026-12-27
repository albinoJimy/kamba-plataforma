/**
 * A `FilaDoEspelho` sobre o BullMQ (KAM-333): a primeira implementação real.
 *
 * O `Handoff` enfileira aqui a abertura de uma passagem que degradou
 * (`abertura:<handoff_id>`) e o espelho das mensagens (`espelho:<wamid>`). O
 * `jobId` é a idempotência: um segundo `add` com o mesmo `jobId` não cria
 * *job* nenhum, e é por isso que o `enfileirar` diz se o *job* é novo.
 *
 * **Quem drena esta fila é o anfitrião do HND** (KAM-343, `criarConsumidorDoEspelho`):
 * espelha as mensagens do cliente na conversa do Chatwoot e reabre as passagens
 * degradadas. Cada *job* tenta `TENTATIVAS` vezes com recuo exponencial, porque o caso
 * normal de uma falha é o Chatwoot em baixo.
 *
 * **Falha depressa, e é o contrário do `criarFilaDoAgr`.** Esta fila é chamada
 * dentro do pedido do AGR (`POST /internal/handoff`), que tem tecto; com a
 * ligação que espera, um Redis em baixo pendurava o pedido até o AGR desistir.
 * Aqui um Redis em baixo é um erro do pedido, e o AGR degrada.
 */

import { Queue, Worker } from "bullmq";
import { Redis } from "ioredis";

import { LIGACAO_QUE_ESPERA, opcoesDaUrl } from "../eventos/filas_bullmq.ts";
import type { FilaDoEspelho } from "./provedor.ts";

/** O nome da fila. *Proposta*. */
export const FILA_DO_ESPELHO = "hnd-espelho";

/** O nome de cada *job* desta fila. */
export const JOB_DO_ESPELHO = "hnd";

/**
 * Quanto tempo fica um *job* acabado. A carga leva o texto do cliente e o resumo: guarda-se
 * o mínimo. A de-duplicação do espelho é do Chatwoot (o `wamid` no `source_id`). *Proposta*.
 */
const GUARDADO_S = 3_600;
const FALHADO_S = 86_400;

/**
 * Tentativas de um *job*, com recuo exponencial a partir de `RECUO_MS`. *Proposta*
 * (KAM-343, decisão 4 do fundador por tomar): 30 s, 1, 2, 4 … min, cerca de 64 min ao todo.
 */
export const TENTATIVAS = 8;
export const RECUO_MS = 30_000;

/**
 * As tentativas do pedido que o HND não recebeu (KAM-343, critério 10, achado 2 da revisão da
 * fase 4): com o mesmo recuo, a 12.ª chega perto das 34 h, para lá das 23 h da passagem. Com
 * as oito da fila o pedido morria ao fim de uma hora de HND em baixo, e a conversa ficava em
 * `humano` sem passagem que nenhuma volta apanha. *Proposta*.
 */
export const TENTATIVAS_DA_PASSAGEM = 12;

/**
 * O `jobId` como o BullMQ o aceita: sem `:` (`Custom Id cannot contain :`, CONFIRMADO no
 * BullMQ 6 de *staging* a 2026-12-11, KAM-333). O separador lógico passa a `/`; nem o
 * `handoff_id` nem o `wamid` levam `:`, por isso dois ids diferentes não colidem.
 */
export function idDoBullmq(jobId: string): string {
  return jobId.replaceAll(":", "/");
}

export interface FilaDoEspelhoBullmq extends FilaDoEspelho {
  fechar(): Promise<void>;
}

export function criarFilaDoEspelho(url: string): FilaDoEspelhoBullmq {
  const fila = new Queue(FILA_DO_ESPELHO, {
    connection: { ...opcoesDaUrl(url), maxRetriesPerRequest: 1, connectTimeout: 2_000, enableOfflineQueue: false },
  });
  // Sem ouvinte, um erro de ligação do `ioredis` derruba o processo (a linha do `criarFilaDoAgr`).
  fila.on("error", () => {});
  return {
    async enfileirar(jobId, carga, opcoes) {
      // O trabalhador que a drenar decide o contexto pelo `tenant_id` da carga
      // (a bateria J-01 do gate 6): um *job* sem ele não tem de quem ser.
      if (typeof carga.tenant_id !== "string" || carga.tenant_id === "") {
        throw new TypeError(`hnd-espelho: o job ${jobId} nao leva tenant_id`);
      }
      const id = idDoBullmq(jobId);
      if ((await fila.getJob(id)) !== undefined) return false;
      await fila.add(JOB_DO_ESPELHO, carga, {
        jobId: id,
        removeOnComplete: { age: GUARDADO_S },
        removeOnFail: { age: FALHADO_S },
        attempts: opcoes?.tentativas ?? TENTATIVAS,
        backoff:
          opcoes?.recuoFixoMs === undefined
            ? { type: "exponential", delay: RECUO_MS }
            : { type: "fixed", delay: opcoes.recuoFixoMs },
        ...(opcoes?.atrasoMs === undefined ? {} : { delay: opcoes.atrasoMs }),
      });
      return true;
    },
    pendentes: () => fila.getWaitingCount(),
    fechar: () => fila.close(),
  };
}

/** Trata um *job*: o `jobId` lógico (com `:`) e a carga. Levantar é tentar outra vez. */
export type TratarDoEspelho = (jobId: string, carga: Readonly<Record<string, unknown>>) => Promise<void>;

/**
 * O consumidor da fila (KAM-343). O `jobId` é o do BullMQ (`espelho/<wamid>`,
 * `abertura/<handoff_id>`, `passagem/<handoff_id>`, `repeticao/<k>/<chave>`): o prefixo diz o tipo, e o `wamid` pode levar `/`, pelo que não se desfaz.
 */
export function criarConsumidorDoEspelho(
  url: string,
  tratar: TratarDoEspelho,
  aoFalhar?: (jobId: string, tentativas: number, erro: Error, tenantId?: string) => void,
): { fechar(): Promise<void> } {
  const ligacao = new Redis({ ...opcoesDaUrl(url), ...LIGACAO_QUE_ESPERA });
  ligacao.on("error", () => {});
  const trabalhador = new Worker(
    FILA_DO_ESPELHO,
    async (job) => tratar(job.id ?? "", (job.data ?? {}) as Record<string, unknown>),
    { connection: ligacao, concurrency: 4 },
  );
  trabalhador.on("error", () => {});
  if (aoFalhar !== undefined) {
    trabalhador.on("failed", (job, erro) => {
      const t: unknown = (job?.data as { tenant_id?: unknown } | undefined)?.tenant_id;
      aoFalhar(job?.id ?? "", job?.attemptsMade ?? 0, erro, typeof t === "string" ? t : undefined);
    });
  }
  return {
    async fechar() {
      await trabalhador.close();
      ligacao.disconnect();
    },
  };
}
