/**
 * A fila `wa-gestao` (KAM-441): os avisos da Meta sobre o número, tratados fora da entrada das mensagens.
 *
 * A entrada trata um corpo de cada vez, de todas as lojas. Aqui só se põe o aviso na fila, e quem o trata é outro
 * trabalhador do mesmo processo, com a sua ligação à base: um aviso lento, ou uma base trancada num canal, não atrasa
 * uma mensagem de um cliente. A mesma fila leva a volta de hora a hora.
 *
 * Leva também os avisos da sincronização de uma loja (KAM-543), pela mesma razão.
 *
 * Importa-se pelo caminho (`@kamba/core-ts/avisos_meta/fila_bullmq`), como a do MED.
 */

import { Queue, Worker } from "bullmq";
import { Redis } from "ioredis";

import { avisoDeSincronizacao, type AvisoDeSincronizacao } from "../coexistencia/avisos.ts";
import { LIGACAO_QUE_ESPERA, opcoesDaUrl } from "../eventos/filas_bullmq.ts";
import type { AvisoDaMeta } from "./aplicar.ts";
import { eDeGestao } from "./leitura.ts";

/** O nome da fila. *Proposta*. */
export const FILA_DE_GESTAO = "wa-gestao";
export const JOB_DE_AVISO = "aviso";
export const JOB_DA_VOLTA = "volta";
export const JOB_DA_SINCRONIZACAO = "sincronizacao";

/** 10 s, 20 s, 40 s … : cerca de 11 h ao todo (*proposta*), para uma base em baixo durante a noite. */
export const TENTATIVAS_DO_AVISO = 13;
export const RECUO_DO_AVISO_MS = 10_000;
/** De quanto em quanto tempo corre a volta. *Proposta*. */
export const INTERVALO_DA_VOLTA_MS = 3_600_000;

const GUARDADO_S = 3_600;
/** Um aviso que esgotou as tentativas fica sete dias: é o tempo durante o qual a Meta também o repete. */
const FALHADO_S = 7 * 86_400;

export interface FilaDeGestao {
  enfileirar(aviso: AvisoDaMeta): Promise<void>;
  enfileirarSincronizacao(aviso: AvisoDeSincronizacao): Promise<void>;
  /** Marca a volta. Repetir a chamada não marca outra. */
  marcarVolta(): Promise<void>;
  fechar(): Promise<void>;
}

export function criarFilaDeGestao(url: string): FilaDeGestao {
  // Falha depressa: quem enfileira é a entrada, que repete o corpo se isto levantar.
  const fila = new Queue(FILA_DE_GESTAO, {
    connection: { ...opcoesDaUrl(url), maxRetriesPerRequest: 1, connectTimeout: 2_000, enableOfflineQueue: false },
  });
  // Sem ouvinte, um erro de ligação do `ioredis` derruba o processo.
  fila.on("error", () => {});
  const opcoes = {
    attempts: TENTATIVAS_DO_AVISO,
    backoff: { type: "exponential", delay: RECUO_DO_AVISO_MS },
    removeOnComplete: { age: GUARDADO_S },
    removeOnFail: { age: FALHADO_S },
  };
  return {
    async enfileirar(aviso) {
      await fila.add(JOB_DE_AVISO, aviso, opcoes);
    },
    async enfileirarSincronizacao(aviso) {
      await fila.add(JOB_DA_SINCRONIZACAO, aviso, opcoes);
    },
    async marcarVolta() {
      await fila.waitUntilReady();
      await fila.upsertJobScheduler(
        JOB_DA_VOLTA,
        { every: INTERVALO_DA_VOLTA_MS },
        { name: JOB_DA_VOLTA, opts: { removeOnComplete: { age: GUARDADO_S }, removeOnFail: { age: GUARDADO_S } } },
      );
    },
    fechar: () => fila.close(),
  };
}

/** O aviso de uma carga. Uma sem a forma é um defeito nosso, e levanta. */
export function avisoDaCarga(carga: unknown): AvisoDaMeta {
  const c = (carga ?? {}) as Partial<AvisoDaMeta>;
  const inteiro =
    typeof c.kind === "string" && eDeGestao(c.kind) && typeof c.eventKey === "string" && c.eventKey !== "" &&
    typeof c.recebidoEm === "string" && !Number.isNaN(Date.parse(c.recebidoEm)) &&
    typeof c.gestao?.wabaId === "string" && typeof c.gestao.conteudo?.de === "string";
  if (!inteiro) throw new TypeError("wa-gestao: o job nao leva um aviso");
  return c as AvisoDaMeta;
}

export interface TratadoresDaGestao {
  readonly aviso: (aviso: AvisoDaMeta) => Promise<unknown>;
  readonly sincronizacao: (aviso: AvisoDeSincronizacao) => Promise<unknown>;
  readonly volta: () => Promise<void>;
  /** `ultima`: não há outra tentativa. */
  readonly aoFalhar: (erro: Error, carga: unknown, ultima: boolean) => void;
}

export function criarTrabalhadorDeGestao(url: string, t: TratadoresDaGestao): { fechar(): Promise<void> } {
  const ligacao = new Redis({ ...opcoesDaUrl(url), ...LIGACAO_QUE_ESPERA });
  ligacao.on("error", () => {});
  const trabalhador = new Worker(
    FILA_DE_GESTAO,
    async (job) => {
      if (job.name === JOB_DA_VOLTA) await t.volta();
      else if (job.name === JOB_DA_SINCRONIZACAO) await t.sincronizacao(avisoDeSincronizacao(job.data));
      else await t.aviso(avisoDaCarga(job.data));
    },
    // Dois: a volta fala com a Graph, e um aviso não pode esperar por ela.
    { connection: ligacao, concurrency: 2 },
  );
  trabalhador.on("error", () => {});
  trabalhador.on("failed", (job, erro) => t.aoFalhar(erro, job?.data, (job?.attemptsMade ?? 0) >= (job?.opts.attempts ?? 1)));
  return {
    async fechar() {
      await trabalhador.close();
      ligacao.disconnect();
    },
  };
}
