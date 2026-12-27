/** Se a encomenda que nasce espera pela loja, e até quando (KAM-432). */

import { ENCOMENDAS_APROVACAO_PRAZO, ENCOMENDAS_APROVAR, lerDefinicoes } from "@kamba/core-ts/definicoes";

import { leitor } from "../meios/index.ts";
import type { Encomendas } from "../orders/transition.ts";

const MINUTO_MS = 60_000;

/**
 * O instante até ao qual a loja responde, ou `null` se a encomenda não espera por ela. Espera quando
 * a loja escolheu aceitar todas, ou quando leva um artigo «a confirmar com o dono».
 *
 * Grava-se na encomenda: o varrimento dos prazos corre num papel que não lê as definições.
 */
export async function prazoDaAprovacao(
  e: Pick<Encomendas, "ctx" | "repo">,
  temArtigoAConfirmar: boolean,
  agora: Date,
): Promise<Date | null> {
  const [aprovar, prazo] = await lerDefinicoes(leitor(e), e.ctx.tenantId, [ENCOMENDAS_APROVAR, ENCOMENDAS_APROVACAO_PRAZO]);
  if (!temArtigoAConfirmar && aprovar?.valor !== true) return null;
  const minutos = Number(prazo?.valor ?? ENCOMENDAS_APROVACAO_PRAZO.omissao);
  return new Date(agora.getTime() + minutos * MINUTO_MS);
}
