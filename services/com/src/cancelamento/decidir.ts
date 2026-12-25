/**
 * A loja responde ao pedido de cancelar uma encomenda paga (KAM-399).
 *
 * Aceite, a encomenda passa a `reembolso_pendente` e abre-se o caso de devolução (KAM-404): a
 * plataforma não move dinheiro. Recusado, nada muda na encomenda. O cliente ouve os dois.
 */

import { transition, type Encomendas } from "../orders/transition.ts";
import { avisar, CancelamentoPorFazer } from "./cancelar.ts";
import { SQL_DECIDIR_CANCELAMENTO, SQL_ENCOMENDA_DO_PEDIDO } from "./consultas.ts";
import { CAUSA_ACEITE, type RespostaDaDecisao } from "./contrato.ts";

/** Já em reembolso, aceitar só responde ao cliente: a devolução já está aberta. */
const JA_EM_REEMBOLSO: readonly string[] = ["reembolso_pendente", "reembolsada"];

/** `null` quando o pedido não existe nesta loja. */
export async function decidir(e: Encomendas, pedidoId: string, aceite: boolean): Promise<RespostaDaDecisao | null> {
  const [encomenda] = await e.repo.noTenant(SQL_ENCOMENDA_DO_PEDIDO, [pedidoId]);
  if (encomenda === undefined) return null;
  const orderId = String(encomenda["order_id"]);
  const estado = String(encomenda["estado"]);
  const emReembolso = JA_EM_REEMBOLSO.includes(estado);
  if (aceite && estado !== "paga" && !emReembolso) return { feito: false, motivo: "ja_nao_se_cancela" };
  // Recusar deixava o cliente a ouvir que não, com o dinheiro já por devolver.
  if (!aceite && emReembolso) return { feito: false, motivo: "ja_em_reembolso" };
  const [decidido] = await e.repo.noTenant(SQL_DECIDIR_CANCELAMENTO, [
    pedidoId,
    aceite ? "aceite" : "recusado",
    `${e.ctx.actor.kind}:${e.ctx.actor.id}`,
  ]);
  if (decidido === undefined) return { feito: false, motivo: "ja_decidido" };
  if (aceite && !emReembolso) {
    const t = await transition(e, {
      orderId,
      para: "reembolso_pendente",
      expectedVersion: Number(encomenda["version"]),
      causa: { causa: CAUSA_ACEITE },
    });
    if (t.tipo !== "ok") throw new CancelamentoPorFazer(orderId, t.tipo === "erro" ? t.erro : t.tipo);
  }
  await avisar(e, orderId, aceite ? "cancelamento_aceite" : "cancelamento_recusado", { id: pedidoId });
  return { feito: true, aceite };
}
