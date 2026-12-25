/**
 * O cancelamento de uma encomenda, do lado das operações (KAM-399). A descrição dos ficheiros está
 * no `contrato.ts`.
 *
 * | Operação | Quem |
 * |---|---|
 * | `cancelar` | `agente`, a pedido do cliente da encomenda, depois de ele confirmar |
 * | `decidir` | `dono` ou `ops` |
 *
 * Só com a `COM_CANCELAMENTO`: sem ela nada disto se monta.
 */

import type { ClienteSql } from "../orders/contrato.ts";
import type { Encomendas } from "../orders/transition.ts";
import { type ComTenant, type Ctx, erro, eUuid, exigirCtx, ok, type Resultado } from "../port/index.ts";
import { idsDoRegisto, repoBase } from "../repo-base/index.ts";
import { cancelar } from "./cancelar.ts";
import type { RespostaDaDecisao, RespostaDoCancelamento } from "./contrato.ts";
import { decidir } from "./decidir.ts";

export * from "./contrato.ts";
export * from "./consultas.ts";
export { cancelar, CancelamentoPorFazer, quemCancela } from "./cancelar.ts";
export { decidir } from "./decidir.ts";

export interface OperacoesDoCancelamento {
  cancelar(ctx: Ctx, orderId: string, contactId: string): Promise<Resultado<RespostaDoCancelamento>>;
  decidir(ctx: Ctx, pedidoId: string, aceite: boolean): Promise<Resultado<RespostaDaDecisao>>;
}

export function operacoesDoCancelamento(
  comTenant: ComTenant,
  bandeiras: readonly string[] = [],
  agora: () => Date = () => new Date(),
): OperacoesDoCancelamento {
  const correr = async <T>(ctx: Ctx, trabalho: (e: Encomendas) => Promise<T | null>): Promise<Resultado<T>> => {
    const valor = await comTenant(ctx.tenantId, async (cliente) => {
      const sql = cliente as unknown as ClienteSql;
      const ids = await idsDoRegisto(sql, ctx.tenantId);
      return await trabalho({ ctx, repo: repoBase(sql, ctx.tenantId, ids.merchantId), emitir: sql, bandeiras, agora });
    });
    return valor === null ? erro("NOT_FOUND") : ok(valor);
  };
  return {
    async cancelar(ctx, orderId, contactId) {
      const validado = exigirCtx(ctx);
      if (validado.actor.kind !== "agente" || !eUuid(orderId) || !eUuid(contactId)) return erro("VALIDATION_ERROR");
      return await correr(validado, (e) => cancelar(e, orderId.toLowerCase(), contactId.toLowerCase()));
    },

    async decidir(ctx, pedidoId, aceite) {
      const validado = exigirCtx(ctx);
      const daLoja = validado.actor.kind === "dono" || validado.actor.kind === "ops";
      if (!daLoja || !eUuid(pedidoId)) return erro("VALIDATION_ERROR");
      return await correr(validado, (e) => decidir(e, pedidoId.toLowerCase(), aceite));
    },
  };
}
