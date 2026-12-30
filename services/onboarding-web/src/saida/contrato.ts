/**
 * A saída de uma loja, entre o painel e o processo de lote (KAM-098): os caminhos da rota interna, e as formas do que
 * passa. O painel pergunta com o tenant da sessão; quem lê e escreve o pedido é o lote, como `kamba_batch`.
 */

import type { CanalDaEntrega, Certificado, VistaDaSaida } from "@kamba/core-ts/offboarding";

export const PREFIXO_DA_SAIDA = "/interno/encerramento";

export const OPERACOES_DA_SAIDA = ["estado", "cancelar", "gerar", "pacote", "certificado", "entregue"] as const;
/** A rota do `onboarding-web` por onde o lote pede que se mande um certificado. Fora da borda pública. */
export const CAMINHO_DO_CERTIFICADO = "/interno/certificado-da-saida";

export type OperacaoDaSaida = (typeof OPERACOES_DA_SAIDA)[number];

/** O lote disse que não: já não se cancela, ou ainda não se gera outra vez. */
export class SaidaRecusadaError extends Error {
  override readonly name = "SaidaRecusadaError";
}

/** O que as páginas do dono pedem. */
export interface Saida {
  estado(tenantId: string): Promise<VistaDaSaida | null>;
  /** Cancela o pedido. @throws {SaidaRecusadaError} se já não se cancela. */
  cancelar(tenantId: string): Promise<void>;
  /** Pede outra geração dos dados. @throws {SaidaRecusadaError} se agora não se pede. */
  gerar(tenantId: string): Promise<void>;
  /** O ZIP, em fluxo: pode ter as imagens todas da loja. `null` se não há nenhum para levar. */
  pacote(tenantId: string): Promise<ReadableStream<Uint8Array> | null>;
  certificado(tenantId: string): Promise<Certificado | null>;
  entregue(tenantId: string, canal: CanalDaEntrega): Promise<void>;
}

/**
 * O tecto do pacote dos dados, até ao último byte, nos dois saltos: do armazenamento ao lote e do lote ao painel. ***Proposta***:
 * os 48 MiB do pacote num telemóvel a 0,5 Mbit/s.
 */
export const TECTO_DO_PACOTE_MS = 900_000;
