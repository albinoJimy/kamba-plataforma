/**
 * A qualidade de um número, perguntada à Graph (KAM-441).
 *
 * **A Meta não avisa quando ela muda**: a documentação não descreve *webhook* nenhum com a qualidade do número, e o
 * `phone_number_quality_update`, apesar do nome, traz o limite de conversas. O campo `quality_rating` lê-se no
 * `GET /{PHONE_NUMBER_ID}` (**CONFIRMADO** na documentação, 2026-12-27; **NÃO VERIFICADO** com um número verdadeiro,
 * que espera pela aprovação da aplicação, KAM-102).
 */

import { ANFITRIAO_DA_GRAPH, ESPERA_MAXIMA_MS, VERSAO_DA_GRAPH } from "../outbound/cliente.ts";

export interface LeituraDaQualidade {
  readonly token: string;
  readonly phoneNumberId: string;
  readonly base?: string;
  readonly buscar?: typeof fetch;
}

/** O valor tal e qual (`GREEN`, `YELLOW`, `RED`, `NA`, `UNKNOWN`), ou `null` sem ele. Levanta se a Graph recusar. */
export async function lerQualidadeDoNumero(o: LeituraDaQualidade): Promise<string | null> {
  const url = `${o.base ?? ANFITRIAO_DA_GRAPH}/${VERSAO_DA_GRAPH}/${encodeURIComponent(o.phoneNumberId)}?fields=quality_rating`;
  const resposta = await (o.buscar ?? fetch)(url, {
    headers: { authorization: `Bearer ${o.token}` },
    signal: AbortSignal.timeout(ESPERA_MAXIMA_MS),
  });
  // Sem o corpo nem o endereço: o endereço leva o número.
  if (!resposta.ok) throw new Error(`a Graph recusou a leitura da qualidade: ${resposta.status}`);
  const valor = ((await resposta.json()) as { quality_rating?: unknown } | null)?.quality_rating;
  return typeof valor === "string" && /^[A-Z_]{1,32}$/.test(valor) ? valor : null;
}
