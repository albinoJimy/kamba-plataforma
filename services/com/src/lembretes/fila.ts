/** Marcar e desmarcar na fila (KAM-438). Correm na transacção de quem chama. */

import { SQL_CADUCAR_RESPOSTA, SQL_DESMARCAR, SQL_MARCAR } from "./consultas.ts";
import type { ALembrar, ClienteSql, TipoDeLembrete } from "./contrato.ts";

/**
 * Marca o lembrete, ou muda-lhe a hora se ainda não saiu. `false` quando já saiu ou
 * foi saltado: há um lembrete por referência, e só um.
 */
export async function marcar(cliente: ClienteSql, tenantId: string, l: ALembrar): Promise<boolean> {
  const { rows } = await cliente.query(SQL_MARCAR, [
    tenantId,
    l.contactId,
    l.tipo,
    l.referenciaId,
    l.enviarAt.toISOString(),
    l.enviarAt.toISOString(),
    l.validadeAte.toISOString(),
  ]);
  return rows.length === 1;
}

/** Desmarca: o que não saiu não sai, e o que está escrito e por entregar deixa de valer. */
export async function desmarcar(
  cliente: ClienteSql,
  tenantId: string,
  tipo: TipoDeLembrete,
  referenciaId: string,
): Promise<void> {
  await cliente.query(SQL_DESMARCAR, [tenantId, tipo, referenciaId]);
  await cliente.query(SQL_CADUCAR_RESPOSTA, [tenantId, tipo, referenciaId]);
}
