/**
 * A fila `med-recuperar` sobre o BullMQ (KAM-402): o ficheiro que um cliente mandou como
 * comprovativo e que a Meta, ou o armazenamento, não deixou guardar à primeira.
 *
 * A entrada trata uma mensagem de cada vez, de todas as lojas, e por isso vai à Meta uma vez só
 * (KAM-384). O que falhou por uma razão passageira volta aqui, fora dela. O cliente não espera: o
 * comprovativo já ficou junto à cobrança, e só falta o ficheiro. A carga leva identificadores, e
 * mais nada. O *worker* escreve no tenant da carga, e uma carga sem `tenant_id` não entra.
 *
 * Importa-se pelo caminho (`@kamba/core-ts/med/fila_bullmq`), como a `eventos/filas_bullmq`: quem
 * só lê a media não traz um cliente de Redis.
 */

import { Queue, Worker } from "bullmq";
import { Redis } from "ioredis";

import { LIGACAO_QUE_ESPERA, opcoesDaUrl } from "../eventos/filas_bullmq.ts";
import type { PedidoDeMidia } from "./contrato.ts";

/** O nome da fila. *Proposta*. */
export const FILA_DE_RECUPERAR = "med-recuperar";

/** O nome de cada *job* desta fila. */
export const JOB_DE_RECUPERAR = "ficheiro";

/** 30 s, 1, 2, 4 … min: cerca de uma hora ao todo (*proposta*). O `media_id` da Meta vive mais do que isso. */
export const TENTATIVAS_DE_RECUPERAR = 8;
export const RECUO_DE_RECUPERAR_MS = 30_000;

/** Quanto fica um *job* acabado, em segundos. */
const GUARDADO_S = 3_600;
const FALHADO_S = 86_400;

type Carga = Readonly<Record<"tenant_id" | "contact_id" | "conversation_id" | "wamid" | "media_id" | "wa_type", string>>;

export interface FilaDeRecuperar {
  /** Um `asset_id` entra uma vez: a reentrega da mesma mensagem não repete o trabalho. */
  enfileirar(assetId: string, pedido: PedidoDeMidia): Promise<void>;
  fechar(): Promise<void>;
}

export function criarFilaDeRecuperar(url: string): FilaDeRecuperar {
  // Falha depressa: quem enfileira é a entrada, e um Redis em baixo não a pode prender.
  const fila = new Queue(FILA_DE_RECUPERAR, {
    connection: { ...opcoesDaUrl(url), maxRetriesPerRequest: 1, connectTimeout: 2_000, enableOfflineQueue: false },
  });
  // Sem ouvinte, um erro de ligação do `ioredis` derruba o processo.
  fila.on("error", () => {});
  return {
    async enfileirar(assetId, pedido) {
      if (pedido.tenantId === "") throw new TypeError("med-recuperar: o job nao leva tenant_id");
      const carga: Carga = {
        tenant_id: pedido.tenantId,
        contact_id: pedido.contactId,
        conversation_id: pedido.conversationId,
        wamid: pedido.wamid,
        media_id: pedido.mediaId,
        wa_type: pedido.waType,
      };
      await fila.add(JOB_DE_RECUPERAR, carga, {
        jobId: assetId,
        delay: RECUO_DE_RECUPERAR_MS,
        attempts: TENTATIVAS_DE_RECUPERAR,
        backoff: { type: "exponential", delay: RECUO_DE_RECUPERAR_MS },
        removeOnComplete: { age: GUARDADO_S },
        removeOnFail: { age: FALHADO_S },
      });
    },
    fechar: () => fila.close(),
  };
}

/** O pedido de uma carga. Uma sem um dos campos é um defeito nosso, e levanta. */
export function pedidoDaCarga(carga: unknown): PedidoDeMidia {
  const lida = (carga ?? {}) as Record<string, unknown>;
  const campo = (nome: keyof Carga): string => {
    const valor = lida[nome];
    if (typeof valor !== "string" || valor === "") throw new TypeError(`med-recuperar: o job nao leva ${nome}`);
    return valor;
  };
  return {
    tenantId: campo("tenant_id"),
    contactId: campo("contact_id"),
    conversationId: campo("conversation_id"),
    wamid: campo("wamid"),
    mediaId: campo("media_id"),
    waType: campo("wa_type"),
    doCliente: true,
    insiste: true,
  };
}

/** Trata um ficheiro. Levantar é tentar outra vez; na `ultima` não há outra. */
export type Recuperar = (pedido: PedidoDeMidia, ultima: boolean) => Promise<void>;

export function criarTrabalhadorDeRecuperar(
  url: string,
  recuperar: Recuperar,
  aoFalhar: (erro: Error, tentativa: number) => void,
): { fechar(): Promise<void> } {
  const ligacao = new Redis({ ...opcoesDaUrl(url), ...LIGACAO_QUE_ESPERA });
  ligacao.on("error", () => {});
  const trabalhador = new Worker(
    FILA_DE_RECUPERAR,
    async (job) => recuperar(pedidoDaCarga(job.data), job.attemptsMade + 1 >= (job.opts.attempts ?? 1)),
    // Um de cada vez: usa uma ligação à base, e nada espera por ele.
    { connection: ligacao, concurrency: 1 },
  );
  trabalhador.on("error", () => {});
  trabalhador.on("failed", (job, erro) => aoFalhar(erro, job?.attemptsMade ?? 0));
  return {
    async fechar() {
      await trabalhador.close();
      ligacao.disconnect();
    },
  };
}
