/**
 * A morada na criação da encomenda (KAM-395).
 *
 * O `kamba_app` não lê as cifras: vê se a morada está pronta e liga-a à encomenda, na
 * transacção que a escreve. Uma encomenda para entregar **nunca nasce sem morada**, e uma
 * morada serve uma só encomenda.
 */

import { DIAS_DA_MORADA_USADA } from "@kamba/core-ts/identity";

import type { Encomendas } from "../orders/transition.ts";

/** Tranca-a: entre isto e a ligação, o cliente não a troca por outra. */
export const SQL_MORADA_PRONTA = `
  SELECT address_id
    FROM platform.delivery_addresses
   WHERE tenant_id = $1 AND address_id = $2 AND contact_id = $3 AND zona_id = $4
     AND order_id IS NULL AND expira_at > now() AND (tem_referencia OR tem_pin)
     FOR UPDATE
`;

export const SQL_LIGAR_MORADA = `
  UPDATE platform.delivery_addresses
     SET order_id = $3, expira_at = now() + make_interval(days => $4::int)
   WHERE tenant_id = $1 AND address_id = $2 AND order_id IS NULL
  RETURNING address_id
`;

/** `true` se a morada é deste contacto e desta zona, ainda está por usar, e diz onde é. */
export async function moradaPronta(
  e: Encomendas,
  morada: { readonly moradaId: string; readonly contactId: string; readonly zonaId: string },
): Promise<boolean> {
  return (await e.repo.noTenant(SQL_MORADA_PRONTA, [morada.moradaId, morada.contactId, morada.zonaId])).length > 0;
}

/** Prende a morada à encomenda que acabou de nascer. O que lançar desfaz a encomenda. */
export async function ligarMorada(e: Encomendas, moradaId: string, orderId: string): Promise<void> {
  const ligadas = await e.repo.noTenant(SQL_LIGAR_MORADA, [moradaId, orderId, DIAS_DA_MORADA_USADA]);
  if (ligadas.length === 0) throw new Error("a morada deixou de estar por usar com a encomenda a nascer");
}
