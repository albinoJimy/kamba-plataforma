/**
 * As rotas da API interna do COM sobre a loja: o estado do canal e as definições
 * (KAM-431).
 *
 * O caminho de cada uma está na tabela `TRATADORES` do `interna.ts`, que é também
 * quem autentica e responde. Ver o `comum.ts`.
 */

import type { AlteracaoDeDefinicao } from "../definicoes/index.ts";
import { CORPO_INVALIDO, type Tratador } from "./comum.ts";

/**
 * A alteração de uma definição que o corpo descreve, ou `null` (KAM-425).
 *
 * Só a forma: a chave e os limites são do catálogo, que a operação confere. O
 * `valor` tem de **vir**, porque o `null` repõe a omissão e uma ausência não é isso.
 */
function alteracaoDeDefinicaoDoCorpo(corpo: Record<string, unknown>): AlteracaoDeDefinicao | null {
  const { chave, valor, versao } = corpo;
  if (typeof chave !== "string" || typeof versao !== "number" || !Number.isInteger(versao) || versao < 0) return null;
  if (valor !== null && typeof valor !== "boolean" && typeof valor !== "number" && typeof valor !== "string") return null;
  return { chave, valor, versao };
}

/** `POST /internal/channel-view` */
export const verCanal: Tratador = async (ctx, _corpo, deps) => {
  return await deps.operacoes.vistaDoCanal(ctx);
};

/** `POST /internal/store-settings` */
export const listarDefinicoes: Tratador = async (ctx, _corpo, deps) => {
  if (deps.definicoes === undefined) return { tipo: "erro", erro: "NOT_IMPLEMENTED" };
  return await deps.definicoes.listar(ctx);
};

/** `POST /internal/update-store-setting` */
export const alterarDefinicao: Tratador = async (ctx, corpo, deps) => {
  if (deps.definicoes === undefined) return { tipo: "erro", erro: "NOT_IMPLEMENTED" };
  const alteracao = alteracaoDeDefinicaoDoCorpo(corpo);
  if (alteracao === null) {
    return CORPO_INVALIDO;
  }
  return await deps.definicoes.alterar(ctx, alteracao);
};
