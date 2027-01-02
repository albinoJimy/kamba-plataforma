/**
 * O que o cliente respondeu quando se lhe perguntou se recebeu (KAM-675).
 *
 * **Vale a última resposta.** Quem disse que não e depois recebeu muda-a, e quem disse que sim por
 * engano também. Um «não» não mexe no estado da encomenda: fica escrito, e a conversa passa a uma
 * pessoa. Sem resposta nada se escreve, e a venda não conta como confirmada pelo cliente.
 */

import type { Encomendas } from "../orders/transition.ts";
import { SQL_ENCOMENDA_A_ENTREGAR, SQL_RESPONDER_SE_RECEBEU, SQL_TRANCAR_ENCOMENDA, SQL_TRANCAR_ENTREGA } from "./consultas.ts";
import type { RespostaDoRecebido } from "./contrato.ts";

/** `null` quando a encomenda não existe, não é dele, ou ainda não saiu. */
export async function responderSeRecebeu(
  e: Encomendas,
  orderId: string,
  contactId: string,
  recebeu: boolean,
): Promise<RespostaDoRecebido | null> {
  await e.repo.noTenant(SQL_TRANCAR_ENCOMENDA, [orderId]);
  const [o] = await e.repo.noTenant(SQL_ENCOMENDA_A_ENTREGAR, [orderId]);
  if (o === undefined || String(o["contact_id"]).toLowerCase() !== contactId) return null;
  const [entrega] = await e.repo.noTenant(SQL_TRANCAR_ENTREGA, [orderId]);
  if (entrega === undefined) return null;
  const numeroPublico = String(o["numero_publico"]);
  if (entrega["estado"] !== "entregue") return { numeroPublico, feito: false, motivo: "ainda_nao_entregue" };
  if (entrega["recebeu"] !== recebeu) await e.repo.noTenant(SQL_RESPONDER_SE_RECEBEU, [orderId, recebeu]);
  return { numeroPublico, feito: true, recebeu };
}
