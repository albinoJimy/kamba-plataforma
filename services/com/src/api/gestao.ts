/**
 * As rotas da API interna do COM sobre a gestão das vendas (KAM-411).
 *
 * O caminho de cada uma está na tabela `TRATADORES` do `interna.ts`.
 */

import { type PedidoDeCorreccao, eMotivoDaCorreccao } from "../gestao/index.ts";
import { CORPO_INVALIDO, emMinor, type Tratador } from "./comum.ts";
import { QUANTIDADE_MAXIMA_POR_LINHA } from "./encomendas.ts";

const DESLIGADA = { tipo: "erro", erro: "NOT_IMPLEMENTED" } as const;

/** `POST /internal/active-reservations`: as encomendas por pagar que prendem stock. */
export const reservas: Tratador = async (ctx, _corpo, deps) =>
  deps.gestao === undefined ? DESLIGADA : await deps.gestao.reservas(ctx);

/** `POST /internal/release-reservation`: cancela a encomenda por pagar e devolve o stock. */
export const libertar: Tratador = async (ctx, corpo, deps) => {
  if (deps.gestao === undefined) return DESLIGADA;
  const { order_id: orderId } = corpo;
  return typeof orderId === "string" ? await deps.gestao.libertar(ctx, orderId) : CORPO_INVALIDO;
};

/** `POST /internal/extend-reservation`: mais `horas` sobre o `prazo` que se viu, até às 72 desde a reserva. */
export const prolongar: Tratador = async (ctx, corpo, deps) => {
  if (deps.gestao === undefined) return DESLIGADA;
  const { order_id: orderId, horas } = corpo;
  if (typeof orderId !== "string" || typeof horas !== "number") return CORPO_INVALIDO;
  const visto = typeof corpo["prazo"] === "string" ? new Date(corpo["prazo"]) : null;
  if (visto === null || Number.isNaN(visto.getTime())) return CORPO_INVALIDO;
  return await deps.gestao.prolongar(ctx, orderId, horas, visto);
};

function lerLinhas(valor: unknown): PedidoDeCorreccao["linhas"] | null {
  if (!Array.isArray(valor)) return null;
  const linhas: { readonly sku: string; readonly qty: number }[] = [];
  for (const bruta of valor as readonly unknown[]) {
    const { sku, qty } = (bruta ?? {}) as Readonly<Record<string, unknown>>;
    if (typeof sku !== "string" || typeof qty !== "number" || qty > QUANTIDADE_MAXIMA_POR_LINHA) return null;
    linhas.push({ sku, qty });
  }
  return linhas;
}

/** `null` se não tem a forma pedida; `undefined` se a entrega fica como está. */
function lerEntrega(valor: unknown): PedidoDeCorreccao["entrega"] | null {
  if ((valor ?? null) === null) return undefined;
  const { modo, zona_id: zonaId, ponto_id: pontoId } = valor as Readonly<Record<string, unknown>>;
  if (modo === "entrega") return typeof zonaId === "string" ? { modo, zonaId } : null;
  if (modo !== "levantamento") return null;
  if ((pontoId ?? null) === null) return { modo };
  return typeof pontoId === "string" ? { modo, pontoId } : null;
}

/** `POST /internal/propose-correction`: a versão nova, à espera de que o cliente a aceite. */
export const propor: Tratador = async (ctx, corpo, deps) => {
  if (deps.gestao === undefined) return DESLIGADA;
  const { order_id: orderId, motivo } = corpo;
  const [linhas, entrega] = [lerLinhas(corpo["linhas"]), lerEntrega(corpo["entrega"])];
  if (typeof orderId !== "string" || !eMotivoDaCorreccao(motivo) || linhas === null || entrega === null) return CORPO_INVALIDO;
  return await deps.gestao.propor(ctx, orderId, { motivo, linhas, entrega });
};

/** `POST /internal/withdraw-correction`: a loja desiste antes de o cliente responder. */
export const retirar: Tratador = async (ctx, corpo, deps) => {
  if (deps.gestao === undefined) return DESLIGADA;
  const { correccao_id: correccaoId } = corpo;
  return typeof correccaoId === "string" ? await deps.gestao.retirar(ctx, correccaoId) : CORPO_INVALIDO;
};

/** `POST /internal/answer-correction`: o cliente aceita ou recusa. Repetir responde o mesmo. */
export const responder: Tratador = async (ctx, corpo, deps) => {
  if (deps.gestao === undefined) return DESLIGADA;
  const { correccao_id: correccaoId, contact_id: contactId, aceite } = corpo;
  if (typeof correccaoId !== "string" || typeof contactId !== "string" || typeof aceite !== "boolean") return CORPO_INVALIDO;
  return await deps.gestao.responder(ctx, correccaoId, contactId, aceite);
};

/** `POST /internal/order-corrections`: o que já se corrigiu, e o que ainda se pode. */
export const correccoes: Tratador = async (ctx, corpo, deps) => {
  if (deps.gestao === undefined) return DESLIGADA;
  const { order_id: orderId } = corpo;
  return typeof orderId === "string" ? await deps.gestao.correccoes(ctx, orderId) : CORPO_INVALIDO;
};

/** `POST /internal/request-partial-refund`: a loja vai devolver uma parte de uma encomenda paga. */
export const reembolsar: Tratador = async (ctx, corpo, deps) => {
  if (deps.gestao === undefined) return DESLIGADA;
  const { order_id: orderId, motivo } = corpo;
  const [valorMinor, visto] = [emMinor(corpo["valor_minor"]), emMinor(corpo["maximo_minor"])];
  if (typeof orderId !== "string" || !eMotivoDaCorreccao(motivo) || valorMinor === null || visto === null) return CORPO_INVALIDO;
  return await deps.gestao.reembolsar(ctx, orderId, valorMinor, motivo, visto);
};

/** `POST /internal/lost-sales`: as encomendas que se perderam e os carrinhos parados. */
export const vendas: Tratador = async (ctx, _corpo, deps) =>
  deps.gestao === undefined ? DESLIGADA : await deps.gestao.vendas(ctx);

/** `POST /internal/customer-record`: a ficha de quem fez esta encomenda. Fica auditada. */
export const ficha: Tratador = async (ctx, corpo, deps) => {
  if (deps.gestao === undefined) return DESLIGADA;
  const { order_id: orderId } = corpo;
  return typeof orderId === "string" ? await deps.gestao.ficha(ctx, orderId) : CORPO_INVALIDO;
};
