/**
 * As rotas da API interna do COM sobre a preparação das encomendas (KAM-406).
 *
 * O caminho de cada uma está na tabela `TRATADORES` do `interna.ts`. Os passos da preparação
 * não têm rota própria: entram pela `/internal/transition` (`encomendas.ts`), com o campo
 * `preparacao` em vez do `para`.
 */

import { ok } from "../port/index.ts";
import { eSaidaDaFalta, type PedidoDeFalta } from "../preparacao/index.ts";
import { CORPO_INVALIDO, emMinor, type Tratador } from "./comum.ts";

const DESLIGADA = { tipo: "erro", erro: "NOT_IMPLEMENTED" } as const;

/** `POST /internal/preparations`. Sem a `COM_CANCELAMENTO` não se diz o pedido de cancelar (KAM-399). */
export const listar: Tratador = async (ctx, _corpo, deps) => {
  if (deps.preparacao === undefined) return DESLIGADA;
  const lista = await deps.preparacao.listar(ctx);
  if (lista.tipo !== "ok" || deps.cancelamento !== undefined) return lista;
  return ok({ ...lista.valor, encomendas: lista.valor.encomendas.map((e) => ({ ...e, cancelamentoPedido: false })) });
};

function comoPedido(valor: unknown): PedidoDeFalta | null {
  const { sku, qty } = (valor ?? {}) as Record<string, unknown>;
  return typeof sku === "string" && typeof qty === "number" ? { sku, qty } : null;
}

/** `POST /internal/report-missing-item` */
export const registarFalta: Tratador = async (ctx, corpo, deps) => {
  if (deps.preparacao === undefined) return DESLIGADA;
  const { order_id: orderId, linhas } = corpo;
  if (typeof orderId !== "string" || !Array.isArray(linhas)) return CORPO_INVALIDO;
  const pedidas = linhas.map(comoPedido);
  if (pedidas.includes(null)) return CORPO_INVALIDO;
  return await deps.preparacao.registarFalta(ctx, orderId, pedidas as PedidoDeFalta[]);
};

/**
 * `POST /internal/resolve-missing-item`, de três formas: a escolha do cliente (`falta_id`,
 * `contact_id` e `saida`), a loja que resolveu (só o `falta_id`) e a diferença devolvida
 * (o `order_id` e o `valor_minor` que a loja viu).
 */
export const resolverFalta: Tratador = async (ctx, corpo, deps) => {
  if (deps.preparacao === undefined) return DESLIGADA;
  const { falta_id: faltaId, contact_id: contactId, order_id: orderId, saida } = corpo;
  if (typeof orderId === "string" && faltaId === undefined) {
    const valor = emMinor(corpo["valor_minor"]);
    return valor === null ? CORPO_INVALIDO : await deps.preparacao.marcarDevolvida(ctx, orderId, valor);
  }
  if (typeof faltaId !== "string" || orderId !== undefined) return CORPO_INVALIDO;
  if (saida === undefined && contactId === undefined) return await deps.preparacao.fecharFalta(ctx, faltaId);
  if (typeof contactId !== "string" || !eSaidaDaFalta(saida)) return CORPO_INVALIDO;
  return await deps.preparacao.escolherSaida(ctx, contactId, faltaId, saida);
};
