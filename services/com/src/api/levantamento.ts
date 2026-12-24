/**
 * As rotas da API interna do COM sobre os pontos de levantamento da loja (KAM-397).
 *
 * O caminho de cada uma está na tabela `TRATADORES` do `interna.ts`, que é também quem
 * autentica e responde. Ver o `comum.ts`.
 */

import type { GravacaoDePonto, MarcacaoDeDias } from "../levantamento/index.ts";
import { CORPO_INVALIDO, type Tratador } from "./comum.ts";

/** O ponto que o corpo descreve, ou `null`. Só a forma: os limites são da operação. */
function pontoDoCorpo(corpo: Record<string, unknown>): GravacaoDePonto | null {
  const { id = null, versao, nome, endereco, contacto_publico: contactoPublico = null, horario, activo } = corpo;
  const preparacaoMin = corpo["preparacao_min"];
  if (id !== null && typeof id !== "string") return null;
  if (typeof versao !== "number" || !Number.isInteger(versao)) return null;
  if (typeof nome !== "string" || typeof endereco !== "string") return null;
  if (contactoPublico !== null && typeof contactoPublico !== "string") return null;
  if (!Array.isArray(horario) || !horario.every((d) => typeof d === "string")) return null;
  if (typeof preparacaoMin !== "number" || typeof activo !== "boolean") return null;
  return { id, versao, nome, endereco, contactoPublico, horario, preparacaoMin, activo };
}

/** `POST /internal/pickup-points` */
export const listarPontos: Tratador = async (ctx, corpo, deps) => {
  if (deps.pontos === undefined) return { tipo: "erro", erro: "NOT_IMPLEMENTED" };
  const { todos = false } = corpo;
  return typeof todos === "boolean" ? await deps.pontos.listar(ctx, { todos }) : CORPO_INVALIDO;
};

/** `POST /internal/save-pickup-point` */
export const gravarPonto: Tratador = async (ctx, corpo, deps) => {
  if (deps.pontos === undefined) return { tipo: "erro", erro: "NOT_IMPLEMENTED" };
  const ponto = pontoDoCorpo(corpo);
  return ponto === null ? CORPO_INVALIDO : await deps.pontos.gravar(ctx, ponto);
};

/** Os dias que o corpo marca, ou `null`. Só a forma, como no `pontoDoCorpo`. */
function marcacaoDoCorpo(corpo: Record<string, unknown>): MarcacaoDeDias | null {
  const { pontos, de, ate, horas } = corpo;
  if (!Array.isArray(pontos) || !pontos.every((p) => typeof p === "string")) return null;
  if (typeof de !== "string" || typeof ate !== "string") return null;
  // Sem `horas` não se adivinha: desmarcar pede o `null` escrito.
  return horas === null || typeof horas === "string" ? { pontos, de, ate, horas } : null;
}

/** `POST /internal/mark-pickup-days` */
export const marcarDias: Tratador = async (ctx, corpo, deps) => {
  if (deps.pontos === undefined) return { tipo: "erro", erro: "NOT_IMPLEMENTED" };
  const marcacao = marcacaoDoCorpo(corpo);
  return marcacao === null ? CORPO_INVALIDO : await deps.pontos.marcar(ctx, marcacao);
};
