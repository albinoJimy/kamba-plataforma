/**
 * As rotas da API interna do COM sobre o carrinho guardado (KAM-393).
 *
 * **Não são o `propose-cart`**, que lê e não escreve: quem guarda é o AGR, depois de o
 * carrinho ter sido proposto e aceite. Ver o `comum.ts`.
 */

import type { CarrinhoAGuardar, LinhaAGuardar } from "../carrinhos/index.ts";
import { CORPO_INVALIDO, emMinor, type Tratador } from "./comum.ts";
import { QUANTIDADE_MAXIMA_POR_LINHA } from "./encomendas.ts";

/** Um id que pode faltar: a cadeia, `null` se não veio, `undefined` se veio com outra forma. */
function opcional(valor: unknown): string | null | undefined {
  if (valor === undefined || valor === null) return null;
  return typeof valor === "string" ? valor : undefined;
}

function linhaDoCorpo(bruta: unknown): LinhaAGuardar | null {
  if (typeof bruta !== "object" || bruta === null) return null;
  const { sku, qty, preco_minor: preco = null } = bruta as Record<string, unknown>;
  const precoMinor = preco === null ? null : emMinor(preco);
  if (typeof sku !== "string" || typeof qty !== "number" || qty > QUANTIDADE_MAXIMA_POR_LINHA) return null;
  if (preco !== null && precoMinor === null) return null;
  return { sku, qty, precoMinor };
}

/** O carrinho que o corpo descreve, ou `null`. Só a forma: os limites são da operação. */
function carrinhoDoCorpo(corpo: Record<string, unknown>): CarrinhoAGuardar | null {
  const { contact_id: contactId, draft_id: draftId, linhas: brutas } = corpo;
  const guardadoId = opcional(corpo["guardado_id"]);
  const totalMinor = emMinor(corpo["total_minor"]);
  if (typeof contactId !== "string" || typeof draftId !== "string" || !Array.isArray(brutas)) return null;
  const linhas = brutas.map(linhaDoCorpo).filter((l) => l !== null);
  if (guardadoId === undefined || totalMinor === null || linhas.length !== brutas.length) return null;
  return { contactId, guardadoId, draftId, linhas, totalMinor };
}

/** `POST /internal/save-cart` */
export const guardarCarrinho: Tratador = async (ctx, corpo, deps) => {
  if (deps.carrinhos === undefined) return { tipo: "erro", erro: "NOT_IMPLEMENTED" };
  const carrinho = carrinhoDoCorpo(corpo);
  return carrinho === null ? CORPO_INVALIDO : await deps.carrinhos.guardar(ctx, carrinho);
};

/** `POST /internal/saved-cart` */
export const lerCarrinho: Tratador = async (ctx, corpo, deps) => {
  if (deps.carrinhos === undefined) return { tipo: "erro", erro: "NOT_IMPLEMENTED" };
  const contactId = corpo["contact_id"];
  return typeof contactId === "string" ? await deps.carrinhos.ler(ctx, contactId) : CORPO_INVALIDO;
};

/** `POST /internal/drop-cart` */
export const largarCarrinho: Tratador = async (ctx, corpo, deps) => {
  if (deps.carrinhos === undefined) return { tipo: "erro", erro: "NOT_IMPLEMENTED" };
  const contactId = corpo["contact_id"];
  const guardadoId = opcional(corpo["guardado_id"]);
  if (typeof contactId !== "string" || guardadoId === undefined) return CORPO_INVALIDO;
  return await deps.carrinhos.largar(ctx, contactId, guardadoId);
};
