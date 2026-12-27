/**
 * As rotas da API interna do COM sobre o stock por ponto da loja (KAM-391).
 *
 * O caminho de cada uma está na tabela `TRATADORES` do `interna.ts`, que é também quem
 * autentica e responde. Ver o `comum.ts`.
 */

import type { GravacaoDePontoDeStock, Reparticao } from "../stock/index.ts";
import { CORPO_INVALIDO, type Tratador } from "./comum.ts";

/** `POST /internal/stock-points` */
export const listarPontos: Tratador = async (ctx, corpo, deps) => {
  if (deps.stock === undefined) return { tipo: "erro", erro: "NOT_IMPLEMENTED" };
  const { sku = null } = corpo;
  return sku === null || typeof sku === "string" ? await deps.stock.listar(ctx, sku) : CORPO_INVALIDO;
};

/** O ponto que o corpo descreve, ou `null`. Só a forma: os limites são da operação. */
function pontoDoCorpo(corpo: Record<string, unknown>): GravacaoDePontoDeStock | null {
  const { id = null, versao, nome, activo } = corpo;
  const levantamentoPontoId = corpo["levantamento_ponto_id"] ?? null;
  if (id !== null && typeof id !== "string") return null;
  if (levantamentoPontoId !== null && typeof levantamentoPontoId !== "string") return null;
  if (typeof versao !== "number" || !Number.isInteger(versao)) return null;
  if (typeof nome !== "string" || typeof activo !== "boolean") return null;
  return { id, versao, nome, levantamentoPontoId, activo };
}

/** `POST /internal/save-stock-point` */
export const gravarPonto: Tratador = async (ctx, corpo, deps) => {
  if (deps.stock === undefined) return { tipo: "erro", erro: "NOT_IMPLEMENTED" };
  const ponto = pontoDoCorpo(corpo);
  return ponto === null ? CORPO_INVALIDO : await deps.stock.gravar(ctx, ponto);
};

/** A repartição que o corpo descreve, ou `null`. Só a forma, como no `pontoDoCorpo`. */
function reparticaoDoCorpo(corpo: Record<string, unknown>): Reparticao | null {
  const { sku, versao, pontos } = corpo;
  if (typeof sku !== "string" || typeof versao !== "string" || !Array.isArray(pontos)) return null;
  const lidos: { id: string; quantidade: number }[] = [];
  for (const bruto of pontos as unknown[]) {
    const { id, quantidade } = (bruto ?? {}) as Record<string, unknown>;
    if (typeof id !== "string" || typeof quantidade !== "number") return null;
    lidos.push({ id, quantidade });
  }
  return { sku, versao, pontos: lidos };
}

/** `POST /internal/split-stock` */
export const repartir: Tratador = async (ctx, corpo, deps) => {
  if (deps.stock === undefined) return { tipo: "erro", erro: "NOT_IMPLEMENTED" };
  const reparticao = reparticaoDoCorpo(corpo);
  return reparticao === null ? CORPO_INVALIDO : await deps.stock.repartir(ctx, reparticao);
};
