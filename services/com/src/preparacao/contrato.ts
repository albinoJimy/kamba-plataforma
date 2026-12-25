/**
 * A preparação da encomenda (KAM-406): o vocabulário.
 *
 *     consultas.ts   o SQL
 *     passos.ts      começar e avançar, na transacção de quem chama
 *     faltas.ts      o artigo em falta: registar, responder e fechar
 *     vista.ts       o que a loja vê, e o que o cliente ouve
 *     index.ts       as operações, com quem as pode pedir
 *
 * **Não são estados da encomenda** (decisão do fundador de 2026-12-23, «Separados»): estar
 * pronta e estar paga leem-se à parte, e nenhuma transição de pagamento muda a preparação.
 */

/** A flag, no `com`, no `com-pagamentos` e no `onboarding-web`. Só `1` a liga. */
export const BANDEIRA_DA_PREPARACAO = "COM_PREPARACAO";

export const preparacaoLigada = (ambiente: Readonly<Record<string, string | undefined>>): boolean =>
  ambiente[BANDEIRA_DA_PREPARACAO]?.trim() === "1";

export const ESTADOS_DA_PREPARACAO = ["em_preparacao", "em_conferencia", "pronta"] as const;
export type EstadoDaPreparacao = (typeof ESTADOS_DA_PREPARACAO)[number];

export const eEstadoDaPreparacao = (valor: unknown): valor is EstadoDaPreparacao =>
  (ESTADOS_DA_PREPARACAO as readonly unknown[]).includes(valor);

/** O que deu o passo. `pagamento` só começa; todos os outros passos são da loja. */
export type CausaDaPreparacao = "pagamento" | "loja";

/** O que o cliente pode escolher num artigo em falta. Cada uma é uma definição da loja. */
export const SAIDAS_DA_FALTA = ["seguir_sem_ele", "pedir_reembolso"] as const;
export type SaidaDaFalta = (typeof SAIDAS_DA_FALTA)[number];

export const eSaidaDaFalta = (valor: unknown): valor is SaidaDaFalta =>
  (SAIDAS_DA_FALTA as readonly unknown[]).includes(valor);

export interface Preparacao {
  readonly orderId: string;
  readonly estado: EstadoDaPreparacao;
  readonly version: number;
  readonly prazoAt: string;
}

/** Uma linha que falta, copiada da encomenda, com as unidades que faltam. */
export interface LinhaEmFalta {
  readonly sku: string;
  readonly nome: string;
  readonly qty: number;
  readonly precoMinor: bigint;
  /** O preço é o de uma cotação: o da linha inteira, e não o de uma unidade (KAM-047). */
  readonly cotada?: boolean;
}

/** Porque um pedido certo na forma não se fez. O painel tem um texto para cada um. */
export const RECUSAS_DA_PREPARACAO = [
  "encomenda_nao_prepara",
  "passo_errado",
  "conferencia_em_falta",
  "artigo_em_falta",
  "sem_preparacao",
  "ja_pronta",
  "falta_por_resolver",
  "falta_ja_resolvida",
  "saida_indisponivel",
  "linhas_erradas",
  "falta_desconhecida",
  "diferenca_mudou",
] as const;
export type RecusaDaPreparacao = (typeof RECUSAS_DA_PREPARACAO)[number];

/** O `numeroPublico` vai só na resposta ao cliente da encomenda, para a conversa dizer de que pedido fala. */
export type Recusada = { readonly feito: false; readonly motivo: RecusaDaPreparacao; readonly numeroPublico?: string };
export const recusada = (motivo: RecusaDaPreparacao): Recusada => ({ feito: false, motivo });
