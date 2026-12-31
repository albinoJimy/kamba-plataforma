/**
 * O dono tira a fotografia que os clientes vêem de um produto (KAM-606).
 *
 * Tirada, a oferta viva deixa de a ter e nenhuma resposta nova a leva. O ficheiro sai do armazenamento na volta
 * seguinte do `onboarding-lote`, que é quem lhe chega. Pedir outra vez não dá erro, nem num produto que nunca teve uma.
 */

import { type ComTenant, type Ctx, erro, exigirCtx, ok, type Resultado } from "../port/index.ts";
import { ACTOR_AUDITADO, ENTIDADE_AUDITADA } from "./contrato.ts";
import { SQL_AUDITAR } from "./consultas.ts";

export interface OperacoesDaFotografia {
  tirar(ctx: Ctx, sku: string): Promise<Resultado<void>>;
}

/** A chave vai para as retiradas: o botão antigo do WhatsApp grava a mesma, e não a pode pôr de volta. */
export const SQL_TIRAR_FOTO = `
  UPDATE platform.offer_terms
     SET fotos_retiradas = fotos_retiradas || foto_ref,
         foto_ref = NULL,
         foto_por_apagar_at = clock_timestamp(),
         atualizado_at = clock_timestamp()
   WHERE tenant_id = $1 AND sku = $2 AND deleted_at IS NULL AND foto_ref IS NOT NULL
  RETURNING fotos_retiradas[cardinality(fotos_retiradas)] AS tirada
`;

export const SQL_HA_PRODUTO = `
  SELECT 1 AS ha
    FROM platform.offer_terms
   WHERE tenant_id = $1 AND sku = $2 AND deleted_at IS NULL
`;

export function operacoesDaFotografia(comTenant: ComTenant): OperacoesDaFotografia {
  return {
    async tirar(ctx, sku) {
      const { tenantId, actor } = exigirCtx(ctx);
      if (actor.kind !== "dono") return erro("VALIDATION_ERROR");
      return comTenant(tenantId, async (cliente) => {
        const [linha] = (await cliente.query(SQL_TIRAR_FOTO, [tenantId, sku])).rows;
        if (linha === undefined) {
          const ha = (await cliente.query(SQL_HA_PRODUTO, [tenantId, sku])).rows.length > 0;
          return ha ? ok(undefined) : erro("NOT_FOUND");
        }
        await cliente.query(SQL_AUDITAR, [
          tenantId, ACTOR_AUDITADO[actor.kind], actor.id, "settings.update", ENTIDADE_AUDITADA, sku, null,
          `fotografia retirada\u001f${String(linha["tirada"])}`,
        ]);
        return ok(undefined);
      });
    },
  };
}
