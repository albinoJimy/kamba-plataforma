/**
 * A rota da API interna do COM que serve o `screen` a quem não é TypeScript
 * (KAM-222, KAM-431). Os textos são de um orçamento, de um produto ou do social, e
 * por isso ela não é do catálogo.
 *
 * O caminho está na tabela `TRATADORES` do `interna.ts`, que é também quem
 * autentica e responde. Ver o `comum.ts`.
 */

import { PRAZO_MAXIMO_MS, type PedidoDeScreen } from "../screening/index.ts";
import { CORPO_INVALIDO, type Tratador } from "./comum.ts";

/**
 * Quantos textos o `screen` recebe por pedido: o tecto de textos do
 * `LIMITES_DA_ENTRADA`. **Não** o tecto de caracteres: o corpo inteiro cabe nos
 * 32 KiB que o `CORPO_MAXIMO_POR_ROTA` dá a esta rota, e um corpo maior é 413,
 * que também fecha. Chega para as condições de um orçamento (até 200
 * caracteres) e para os textos de um produto do Catálogo AI (KAM-119: até
 * vinte e quatro valores de 200 caracteres) — foi o tecto do corpo que o
 * KAM-119 reviu, e não este.
 */
export const TEXTOS_MAXIMOS_DO_SCREEN = 50;

/**
 * O pedido de `screen` que o corpo descreve, ou `null` (KAM-222).
 *
 * `categoria_declarada` ausente ou `null` quer dizer «a do tenant», que é o caso
 * das condições de um orçamento. Os textos são uma lista não vazia de cadeias:
 * uma lista vazia não é um conteúdo que se possa aprovar. O `sujeito_tipo` aqui
 * só tem de ser uma cadeia não vazia: quem o confronta com os sujeitos aceites é
 * a operação (`SUJEITOS_DA_ROTA`), e recusa com o mesmo `VALIDATION_ERROR`.
 */
function pedidoDeScreenDoCorpo(corpo: Record<string, unknown>): PedidoDeScreen | null {
  const sujeitoTipo = corpo["sujeito_tipo"];
  const sujeitoRef = corpo["sujeito_ref"];
  const categoria = corpo["categoria_declarada"] ?? null;
  const textos = corpo["textos"];
  const finalidade = corpo["finalidade"];
  const prazoMs = corpo["prazo_ms"];
  if (typeof sujeitoTipo !== "string" || sujeitoTipo.length === 0) return null;
  // KAM-230: a finalidade de transferência e o prazo de quem chama. A operação
  // confere a finalidade com a do sujeito; aqui só a forma.
  if (typeof finalidade !== "string" || finalidade.length === 0) return null;
  if (!Number.isInteger(prazoMs) || (prazoMs as number) < 1 || (prazoMs as number) > PRAZO_MAXIMO_MS) return null;
  if (typeof sujeitoRef !== "string" || sujeitoRef.length === 0 || sujeitoRef.length > 200) return null;
  if (categoria !== null && typeof categoria !== "string") return null;
  if (!Array.isArray(textos) || textos.length === 0 || textos.length > TEXTOS_MAXIMOS_DO_SCREEN) return null;
  if (!textos.every((t) => typeof t === "string")) return null;
  return {
    sujeitoTipo,
    sujeitoRef,
    categoriaDeclarada: categoria,
    textos: textos as string[],
    finalidade,
    prazoMs: prazoMs as number,
  };
}

/** `POST /internal/screen` */
export const analisar: Tratador = async (ctx, corpo, deps) => {
  const pedido = pedidoDeScreenDoCorpo(corpo);
  if (pedido === null) {
    return CORPO_INVALIDO;
  }
  return await deps.operacoes.screen(ctx, pedido);
};
