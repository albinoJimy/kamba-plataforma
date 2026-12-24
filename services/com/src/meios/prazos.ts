/**
 * Quanto tempo a encomenda guarda o stock à espera do pagamento, por loja e por meio (KAM-398).
 *
 * ```text
 * definição da loja (reserva.prazo_*_min)      30 min a 72 h, com 24 h por omissão
 *   -> orders_mirror.prazo_reserva_min         a cópia, no INSERT da encomenda
 *   -> stock_reservations.expira_at            o prazo mais a folga, até haver cobrança
 *   -> payment_charges.valid_until             o serviço de pagamentos lê a coluna
 * ```
 *
 * **O prazo vive na encomenda e não na definição**: mudar a escolha da loja só vale para as
 * encomendas seguintes, e os varrimentos correm num papel que não lê as definições. As 24 h
 * gravam-se como nulo, que é o que têm todas as encomendas de antes.
 *
 * Só com a `KAMBA_REVISAO_DA_ENCOMENDA`. Desligada, nenhuma encomenda leva prazo próprio.
 */

import {
  type Definicao,
  lerDefinicoes,
  PRAZO_MULTICAIXA_EXPRESS,
  PRAZO_NUMERARIO_ENTREGA,
  PRAZO_NUMERARIO_LOJA,
  PRAZO_TRANSFERENCIA,
} from "@kamba/core-ts/definicoes";
import { FOLGA_DA_EXPIRACAO_MS, PRAZO_DE_OMISSAO_MIN } from "@kamba/core-ts/pagamentos";

import type { Encomendas } from "../orders/transition.ts";
import { leitor, MEIOS_DE_PAGAMENTO, type MeioDePagamento, meiosComConta } from "./index.ts";

export const VARIAVEL_DA_REVISAO = "KAMBA_REVISAO_DA_ENCOMENDA";

/** `true` só com `KAMBA_REVISAO_DA_ENCOMENDA=ligada`: nasce desligada. */
export function revisaoLigada(ambiente: Readonly<Record<string, string | undefined>>): boolean {
  return ambiente[VARIAVEL_DA_REVISAO]?.trim() === "ligada";
}

const DEFINICAO_DO_PRAZO: Readonly<Record<MeioDePagamento, Definicao>> = {
  transferencia: PRAZO_TRANSFERENCIA,
  multicaixa_express: PRAZO_MULTICAIXA_EXPRESS,
  numerario_loja: PRAZO_NUMERARIO_LOJA,
  numerario_entrega: PRAZO_NUMERARIO_ENTREGA,
};

/** O meio cujo prazo uma definição diz, ou `undefined` se ela é de outra coisa. */
export function meioDoPrazo(chave: string): MeioDePagamento | undefined {
  return MEIOS_DE_PAGAMENTO.find((m) => DEFINICAO_DO_PRAZO[m].chave === chave);
}

/** O prazo de um meio. `meio` nulo é a encomenda em que ninguém perguntou por onde se paga. */
export interface PrazoDoMeio {
  readonly meio: MeioDePagamento | null;
  readonly minutos: number;
}

/**
 * O prazo de cada meio, pela ordem pedida. O nulo segue a regra do serviço de pagamentos: com a
 * conta do facilitador cobra-se por referência, e sem ela pela conta manual.
 */
export async function prazosDosMeios(
  e: Pick<Encomendas, "ctx" | "repo">,
  meios: readonly (MeioDePagamento | null)[],
): Promise<readonly PrazoDoMeio[]> {
  if (meios.length === 0) return [];
  const { tenantId } = e.ctx;
  const cliente = leitor(e);
  const semEscolha: MeioDePagamento =
    meios.includes(null) && (await meiosComConta(cliente, tenantId)).includes("multicaixa_express")
      ? "multicaixa_express"
      : "transferencia";
  const lidas = await lerDefinicoes(cliente, tenantId, meios.map((m) => DEFINICAO_DO_PRAZO[m ?? semEscolha]));
  return meios.map((meio, i) => ({ meio, minutos: Number(lidas[i]?.valor ?? PRAZO_DE_OMISSAO_MIN) }));
}

/** O prazo de uma encomenda com este meio, em minutos. */
export async function prazoDaEncomenda(
  e: Pick<Encomendas, "ctx" | "repo">,
  meio: MeioDePagamento | null,
): Promise<number> {
  return (await prazosDosMeios(e, [meio]))[0]?.minutos ?? PRAZO_DE_OMISSAO_MIN;
}

/** Como se grava: as 24 h de omissão são o nulo. */
export function prazoAGravar(minutos: number): number | null {
  return minutos === PRAZO_DE_OMISSAO_MIN ? null : minutos;
}

/** Quanto vive a reserva enquanto não há cobrança: o prazo e a folga do pagamento atrasado. */
export function prazoProvisorioMs(minutos: number): number {
  return minutos * 60_000 + FOLGA_DA_EXPIRACAO_MS;
}
