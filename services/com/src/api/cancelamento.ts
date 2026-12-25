/**
 * As rotas da API interna do COM sobre o cancelamento de uma encomenda (KAM-399).
 *
 * O caminho de cada uma está na tabela `TRATADORES` do `interna.ts`.
 */

import { CORPO_INVALIDO, type Tratador } from "./comum.ts";

const DESLIGADA = { tipo: "erro", erro: "NOT_IMPLEMENTED" } as const;

/** `POST /internal/cancel-order`: o cliente confirmou que quer cancelar. Repetir responde o mesmo. */
export const cancelar: Tratador = async (ctx, corpo, deps) => {
  if (deps.cancelamento === undefined) return DESLIGADA;
  const { order_id: orderId, contact_id: contactId } = corpo;
  if (typeof orderId !== "string" || typeof contactId !== "string") return CORPO_INVALIDO;
  return await deps.cancelamento.cancelar(ctx, orderId, contactId);
};

/** `POST /internal/resolve-cancellation`: a loja aceita ou recusa o pedido de uma encomenda paga. */
export const decidir: Tratador = async (ctx, corpo, deps) => {
  if (deps.cancelamento === undefined) return DESLIGADA;
  const { cancelamento_id: pedidoId, aceite } = corpo;
  if (typeof pedidoId !== "string" || typeof aceite !== "boolean") return CORPO_INVALIDO;
  return await deps.cancelamento.decidir(ctx, pedidoId, aceite);
};
