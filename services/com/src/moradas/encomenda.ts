/**
 * A morada na criação da encomenda (KAM-395).
 *
 * O `kamba_app` não lê as cifras: vê se a morada está pronta e liga-a à encomenda, na
 * transacção que a escreve. Uma encomenda para entregar **nunca nasce sem morada**, e uma
 * morada serve uma só encomenda.
 */

import { DIAS_DA_MORADA_USADA } from "@kamba/core-ts/identity";

import type { Encomendas } from "../orders/transition.ts";

/**
 * Deste contacto e desta zona, por usar, dentro do prazo, e a dizer onde é: a rua ou o pin, e
 * o bairro quando a zona tem mais de um.
 */
const PRONTA = `m.tenant_id = $1 AND m.address_id = $2 AND m.contact_id = $3 AND m.zona_id = $4
     AND m.order_id IS NULL AND m.expira_at > now() AND (m.tem_referencia OR m.tem_pin)
     AND z.tenant_id = m.tenant_id AND z.id = m.zona_id
     AND (m.tem_bairro OR cardinality(z.bairros) <= 1)`;

/**
 * Só lê, e **não tranca**. Quem recolhe a morada tranca o contacto e depois a morada; a
 * encomenda tranca o contacto ao nascer, pela chave estrangeira. Trancar aqui a morada
 * primeiro fazia os dois esperarem um pelo outro. Quem decide é o `SQL_LIGAR_MORADA`.
 */
export const SQL_MORADA_PRONTA = `
  SELECT m.address_id
    FROM platform.delivery_addresses m, platform.delivery_zones z
   WHERE ${PRONTA}
`;

export const SQL_LIGAR_MORADA = `
  UPDATE platform.delivery_addresses m
     SET order_id = $5, expira_at = now() + make_interval(days => $6::int)
    FROM platform.delivery_zones z
   WHERE ${PRONTA}
  RETURNING m.address_id
`;

export interface MoradaPedida {
  readonly moradaId: string;
  readonly contactId: string;
  readonly zonaId: string;
}

/** `true` se a morada serve agora (`PRONTA`). */
export async function moradaPronta(e: Encomendas, morada: MoradaPedida): Promise<boolean> {
  return (await e.repo.noTenant(SQL_MORADA_PRONTA, [morada.moradaId, morada.contactId, morada.zonaId])).length > 0;
}

/**
 * Prende a morada à encomenda que acabou de nascer. `false` se ela deixou de servir entretanto
 * (o cliente mudou de zona, ou passou o prazo): quem chama desfaz a encomenda.
 */
export async function ligarMorada(e: Encomendas, morada: MoradaPedida, orderId: string): Promise<boolean> {
  const valores = [morada.moradaId, morada.contactId, morada.zonaId, orderId, DIAS_DA_MORADA_USADA];
  return (await e.repo.noTenant(SQL_LIGAR_MORADA, valores)).length > 0;
}
