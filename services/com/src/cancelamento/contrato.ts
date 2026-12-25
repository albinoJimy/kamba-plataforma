/**
 * O cancelamento de uma encomenda (KAM-399): o vocabulário.
 *
 *     consultas.ts   o SQL
 *     cancelar.ts    o cliente que cancela, na transacção de quem chama
 *     decidir.ts     a loja que responde ao pedido de uma encomenda paga
 *     index.ts       as operações, com quem as pode pedir
 *
 * Por pagar, o cliente cancela sozinho, mesmo com a loja a preparar (decisão do fundador de
 * 2026-12-23). Paga, o pedido vai à loja; aceite, abre o reembolso, e quem devolve é a loja
 * (ADR-004).
 */

/** A flag, no `com` e no `onboarding-web`. Só `1` a liga. O AGR segue o que o COM lhe responde. */
export const BANDEIRA_DO_CANCELAMENTO = "COM_CANCELAMENTO";

export const cancelamentoLigado = (ambiente: Readonly<Record<string, string | undefined>>): boolean =>
  ambiente[BANDEIRA_DO_CANCELAMENTO]?.trim() === "1";

/** A `causa` do registo, que é o `motivo` do `order.cancelled`: é por ela que o AGR avisa a loja. */
export const CAUSA_DO_CLIENTE = "cliente_desiste";
/** A loja aceitou o pedido de uma encomenda paga. */
export const CAUSA_ACEITE = "cancelamento_aceite";
/** Paga, e a loja declarou que aceita sempre até estar em preparação. */
export const CAUSA_PELA_REGRA = "cancelamento_pela_regra";

/** O que o `order.exception` diz de um cancelamento, só na `v4`. */
export const EXCEPCOES_DO_CANCELAMENTO = [
  "cancelamento_pedido",
  "cancelamento_pela_regra",
  "cancelamento_aceite",
  "cancelamento_recusado",
] as const;
export type ExcepcaoDoCancelamento = (typeof EXCEPCOES_DO_CANCELAMENTO)[number];

/** Quem cancela esta encomenda, na leitura: o cliente sozinho, ou a loja a pedido dele. */
export type QuemCancela = "cliente" | "loja" | "pedido";

/** Porque uma encomenda não se cancela por aqui. A conversa tem um texto para cada um. */
export const RECUSAS_DO_CANCELAMENTO = [
  "em_verificacao",
  "com_recebido",
  "em_entrega",
  "entregue",
  "expirada",
  "outra",
] as const;
export type RecusaDoCancelamento = (typeof RECUSAS_DO_CANCELAMENTO)[number];

interface DaEncomenda {
  readonly numeroPublico: string;
  readonly totalMinor: bigint;
  readonly currency: string;
}

/**
 * ```text
 * cancelada    por pagar: cancelou-se, a reserva voltou e a cobrança anula-se pelo evento
 * pedido       paga: a loja ficou de decidir. O segundo pedido responde o mesmo
 * reembolso    paga, e a regra da loja aceita: cancelou-se, e a loja tem de devolver
 * ```
 */
export type RespostaDoCancelamento =
  | (DaEncomenda & { readonly feito: true; readonly desfecho: "cancelada" | "pedido" | "reembolso" })
  | (DaEncomenda & { readonly feito: false; readonly motivo: RecusaDoCancelamento });

/**
 * O que a loja lê: `ja_decidido` se outro operador respondeu, `ja_nao_se_cancela` se aceita uma que
 * já saiu, e `ja_em_reembolso` se recusa uma que já se cancelou.
 */
export type RespostaDaDecisao =
  | { readonly feito: true; readonly aceite: boolean }
  | { readonly feito: false; readonly motivo: "ja_decidido" | "ja_nao_se_cancela" | "ja_em_reembolso" };
