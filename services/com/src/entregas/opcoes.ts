/**
 * Como é que esta loja faz chegar a encomenda, para o cliente escolher (KAM-395).
 *
 * ```text
 * modalidades   a entrega só com zonas activas; o levantamento, se há onde levantar
 * zonas         as activas, com o preço de cada uma
 * motivo        porque é que a zona do rascunho não serve; `null` se serve ou não há
 * ```
 *
 * **Uma proposta sem zona não é um erro**, como a sem ponto de levantamento: o carrinho está
 * certo e falta uma escolha. A criação, essa, recusa.
 */

import type { ErroDaEntrega, MotivoDaEntrega } from "./taxa.ts";
import type { ZonaDeEntrega } from "./zonas.ts";

export const MODALIDADES = ["levantamento", "entrega"] as const;
export type Modalidade = (typeof MODALIDADES)[number];

export interface OpcoesDeEntrega {
  readonly modalidades: readonly Modalidade[];
  readonly zonas: readonly ZonaDeEntrega[];
  readonly motivo: MotivoDaEntrega | null;
}

/**
 * `levanta` diz se há onde levantar. Sem zonas e sem pontos fica o levantamento: é o que a loja
 * fazia antes de haver escolha, e uma loja sem saída nenhuma não vendia.
 */
export function opcoesDeEntrega(
  zonas: readonly ZonaDeEntrega[],
  levanta: boolean,
  recusa: ErroDaEntrega | null,
): OpcoesDeEntrega {
  const modalidades: Modalidade[] = [];
  if (levanta || zonas.length === 0) modalidades.push("levantamento");
  if (zonas.length > 0) modalidades.push("entrega");
  return { modalidades, zonas, motivo: recusa?.entrega.motivo ?? null };
}
