/**
 * A `FilaDoEspelho` sobre o BullMQ (KAM-333): a primeira implementação real.
 *
 * O `Handoff` enfileira aqui a abertura de uma passagem que degradou
 * (`abertura:<handoff_id>`) e o espelho das mensagens (`espelho:<wamid>`). O
 * `jobId` é a idempotência: um segundo `add` com o mesmo `jobId` não cria
 * *job* nenhum, e é por isso que o `enfileirar` diz se o *job* é novo.
 *
 * **Quem drena esta fila ainda não existe.** O KAM-333 liga o anfitrião do HND
 * em *staging*; o trabalhador que reabre as passagens degradadas e espelha as
 * mensagens é o credor do §14 (reconciliação). Os *jobs* ficam em Redis, à
 * espera dele, em vez de se perderem.
 *
 * **Falha depressa, e é o contrário do `criarFilaDoAgr`.** Esta fila é chamada
 * dentro do pedido do AGR (`POST /internal/handoff`), que tem tecto; com a
 * ligação que espera, um Redis em baixo pendurava o pedido até o AGR desistir.
 * Aqui um Redis em baixo é um erro do pedido, e o AGR degrada.
 */

import { Queue } from "bullmq";

import { opcoesDaUrl } from "../eventos/filas_bullmq.ts";
import type { FilaDoEspelho } from "./provedor.ts";

/** O nome da fila. *Proposta*: nenhum consumidor a lê ainda. */
export const FILA_DO_ESPELHO = "hnd-espelho";

/** O nome de cada *job* desta fila. */
export const JOB_DO_ESPELHO = "hnd";

/** Quantos *jobs* acabados ficam, para a idempotência sobreviver. *Proposta*. */
const GUARDADOS = 10_000;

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
    async enfileirar(jobId, carga) {
      // O trabalhador que a drenar decide o contexto pelo `tenant_id` da carga
      // (a bateria J-01 do gate 6): um *job* sem ele não tem de quem ser.
      if (typeof carga.tenant_id !== "string" || carga.tenant_id === "") {
        throw new TypeError(`hnd-espelho: o job ${jobId} nao leva tenant_id`);
      }
      const id = idDoBullmq(jobId);
      if ((await fila.getJob(id)) !== undefined) return false;
      await fila.add(JOB_DO_ESPELHO, carga, { jobId: id, removeOnComplete: GUARDADOS, removeOnFail: GUARDADOS });
      return true;
    },
    pendentes: () => fila.getWaitingCount(),
    fechar: () => fila.close(),
  };
}
