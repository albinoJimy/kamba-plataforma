/**
 * Acima do limiar das duas pessoas, a loja tem quem confirme? (KAM-433)
 *
 * O `manual_dupla_acima_minor` pede duas pessoas para uma transferência ou para o dinheiro
 * em mão (`docs/tecnica/04` §4.2, M-5). Numa loja que só tem uma, a cobrança ficava presa
 * **depois** de o cliente ter pago. Pergunta-se antes de haver instruções:
 *
 * ```text
 * total até ao limiar                              como sempre
 * acima, com o dono e outra pessoa activa          como sempre
 * acima, sem as duas, com o Multicaixa Express     só esse, que se confirma sozinho
 * acima, sem as duas e sem ele                     LIMIT_EXCEEDED, e o cliente fala com um colega
 * qualquer total, com as confirmações paradas      como acima do limiar sem as duas
 * ```
 *
 * As confirmações param-se quando a KAMBÁ o manda, por exemplo com o WhatsApp do dono roubado
 * (KAM-495). Uma segunda pessoa parada não conta como a outra.
 *
 * **A regra das duas pessoas não muda aqui**: vive na `manual_confirmar` e na
 * `numerario_receber`, e um limiar por declarar nega, como lá. Quem compra não conta como
 * nenhuma das duas, porque a M-1 o recusa.
 */

import { checkCeiling } from "@kamba/core-ts/ten";

import type { Encomendas } from "../orders/transition.ts";
import type { MeioDePagamento } from "./index.ts";

/** Só `1` a liga, como as outras do `com`. Desligada por omissão. */
export const BANDEIRA_DA_SEGUNDA_PESSOA = "COM_SEGUNDA_PESSOA";

export const CHAVE_DO_LIMIAR_DE_DUAS_PESSOAS = "manual_dupla_acima_minor";

/**
 * O dono, por ser a ele que o canal pede a primeira confirmação, e outra pessoa activa que
 * possa dar a segunda. `$2` é quem compra.
 */
export const SQL_HA_DUAS_PESSOAS = `
  SELECT 1 AS ha
    FROM platform.payment_confirmers p
    JOIN platform.contacts d
      ON d.tenant_id = p.tenant_id AND d.contact_id = p.contact_id
     AND d.papel = 'dono' AND d.erased_at IS NULL AND d.merged_into IS NULL
    JOIN platform.payment_confirmers s
      ON s.tenant_id = p.tenant_id AND s.contact_id <> p.contact_id
     AND s.ativo AND s.pode_segunda_aprovacao AND s.contact_id <> $2
     AND NOT platform.confirmacoes_suspensas(s.contact_id)
    JOIN platform.contacts o
      ON o.tenant_id = s.tenant_id AND o.contact_id = s.contact_id
     AND o.erased_at IS NULL AND o.merged_into IS NULL
   WHERE p.tenant_id = $1 AND p.ativo AND p.contact_id <> $2
   LIMIT 1
`;

/** A KAMBÁ parou as confirmações desta loja: na conta manual, ninguém confirma total nenhum. */
export const SQL_CONFIRMACOES_PARADAS = `
  SELECT 1 AS paradas FROM platform.payment_accounts a
   WHERE a.tenant_id = $1 AND a.provider = 'manual' AND platform.confirmacoes_suspensas(NULL)
   LIMIT 1
`;

const paradas = async (e: Pick<Encomendas, "repo">): Promise<boolean> => (await e.repo.noTenant(SQL_CONFIRMACOES_PARADAS, [])).length > 0;
const haDuas = async (e: Pick<Encomendas, "repo">, contactId: string): Promise<boolean> =>
  (await e.repo.noTenant(SQL_HA_DUAS_PESSOAS, [contactId])).length > 0;

/** Não há cliente nenhum: a pergunta é pela loja, e não por uma compra. */
const SEM_CLIENTE = "00000000-0000-0000-0000-000000000000";

/** Acima do limiar, esta loja tem quem confirme? Sem um total, e por isso sem contar uma recusa do tecto (KAM-683). */
export async function lojaSemDuasPessoas(e: Pick<Encomendas, "repo">): Promise<boolean> {
  return (await paradas(e)) || !(await haDuas(e, SEM_CLIENTE));
}

/** Um pagamento na conta manual deste total ficava sem quem o confirmasse? */
export async function faltaSegundaPessoa(
  e: Pick<Encomendas, "ctx" | "repo" | "emitir">,
  contactId: string,
  totalMinor: bigint,
): Promise<boolean> {
  if (await paradas(e)) return true;
  if (totalMinor <= BigInt(Number.MAX_SAFE_INTEGER)) {
    const limiar = await checkCeiling(e.emitir, e.ctx.tenantId, CHAVE_DO_LIMIAR_DE_DUAS_PESSOAS, Number(totalMinor));
    if (limiar.cabe) return false;
  }
  return !(await haDuas(e, contactId));
}

/** Até quanto confirma uma pessoa só (KAM-682). `null` com as confirmações paradas ou sem limiar: aí nenhum total serve. */
export async function maximoDeUmaPessoa(e: Pick<Encomendas, "ctx" | "repo" | "emitir">): Promise<bigint | null> {
  if (await paradas(e)) return null;
  const { tecto } = await checkCeiling(e.emitir, e.ctx.tenantId, CHAVE_DO_LIMIAR_DE_DUAS_PESSOAS, 0);
  return tecto === null || tecto <= 0 ? null : BigInt(tecto);
}

/** Os meios que se confirmam sem ninguém da loja: hoje, só o do facilitador. */
export function semPessoas(meios: readonly MeioDePagamento[]): readonly MeioDePagamento[] {
  return meios.filter((m) => m === "multicaixa_express");
}
