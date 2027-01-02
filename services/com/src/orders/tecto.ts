/**
 * O limite de uma encomenda: o menor entre o do plano e o da confiança da loja (KAM-439).
 *
 * É o que a cobrança aplica (o `ManualProvider` e o *trigger* `payment_charges_dentro_do_tecto`). Com a
 * criação a medir só o plano, uma loja no plano pago e no nível 0 criava encomendas que ninguém podia cobrar.
 *
 * **Sem um dos dois não cabe**: uma loja sem nível também não cobra (critério 2 do KAM-009, e a `0065`).
 * O nível lê-se gravado, como o *trigger* o lê; uma sanção chega-lhe em cerca de um minuto, pela varredura.
 */

import { checkCeiling } from "@kamba/core-ts/ten";

import { CHAVE_DO_TECTO_MANUAL } from "./contrato.ts";
import type { Encomendas } from "./transition.ts";

/** A `kamba_app` só lê quatro colunas desta tabela. `$1` é a loja, `$2` o total. */
export const SQL_CABE_NA_CONFIANCA = `
  SELECT 1 AS cabe
    FROM platform.trust_level
   WHERE tenant_id = $1 AND tecto_pedido_minor >= $2::bigint
`;

/** Uma encomenda deste total pode ser cobrada? Um total acima do inteiro exacto do JavaScript não cabe em plano nenhum. */
export async function cabeNoTecto(e: Pick<Encomendas, "ctx" | "repo" | "emitir">, totalMinor: bigint): Promise<boolean> {
  if (totalMinor > BigInt(Number.MAX_SAFE_INTEGER)) return false;
  const plano = await checkCeiling(e.emitir, e.ctx.tenantId, CHAVE_DO_TECTO_MANUAL, Number(totalMinor));
  if (!plano.cabe) return false;
  return (await e.repo.noTenant(SQL_CABE_NA_CONFIANCA, [totalMinor.toString()])).length > 0;
}
