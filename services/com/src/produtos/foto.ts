/**
 * O dono tira a fotografia que os clientes vêem de um produto (KAM-606), e põe ou troca uma (KAM-614).
 *
 * Tirada, a oferta viva deixa de a ter e nenhuma resposta nova a leva. O ficheiro sai do armazenamento na volta
 * seguinte do `onboarding-lote`, que é quem lhe chega. Pedir outra vez não dá erro, nem num produto que nunca teve uma.
 *
 * A imagem nova confere-a e guarda-a o AGR. Aqui só entra a chave dela, e a anterior segue o caminho de uma tirada.
 */

import { type ComTenant, type Ctx, erro, exigirCtx, ok, type Resultado } from "../port/index.ts";
import { ACTOR_AUDITADO, ENTIDADE_AUDITADA } from "./contrato.ts";
import { SQL_AUDITAR } from "./consultas.ts";

export interface OperacoesDaFotografia {
  tirar(ctx: Ctx, sku: string): Promise<Resultado<void>>;
  /** `posta: false` quando esta chave já foi trocada ou tirada: o pedido chegou tarde, e fica a que lá está. */
  por(ctx: Ctx, sku: string, fotoRef: string): Promise<Resultado<{ readonly posta: boolean }>>;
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

/** Dois envios ao mesmo tempo esperam um pelo outro. Também de um produto apagado: a cópia já está guardada. */
export const SQL_TRANCAR_FOTO = `
  SELECT foto_ref, fotos_retiradas, deleted_at IS NOT NULL AS apagado
    FROM platform.offer_terms
   WHERE tenant_id = $1 AND sku = $2
     FOR UPDATE
`;

/** A anterior sai da vista e vai para as retiradas, e o `onboarding-lote` apaga-lhe o ficheiro. */
export const SQL_POR_FOTO = `
  UPDATE platform.offer_terms
     SET fotos_retiradas = CASE WHEN foto_ref IS NULL THEN fotos_retiradas ELSE fotos_retiradas || foto_ref END,
         foto_por_apagar_at = CASE WHEN foto_ref IS NULL THEN foto_por_apagar_at ELSE clock_timestamp() END,
         foto_ref = $3,
         atualizado_at = clock_timestamp()
   WHERE tenant_id = $1 AND sku = $2 AND deleted_at IS NULL
  RETURNING sku
`;

/** Uma cópia que ninguém vai ver: marca-se, e o `onboarding-lote` apaga-a. */
export const SQL_LARGAR_FOTO = `
  UPDATE platform.offer_terms
     SET fotos_retiradas = CASE WHEN $3::text = ANY (fotos_retiradas) THEN fotos_retiradas ELSE fotos_retiradas || $3::text END,
         foto_por_apagar_at = clock_timestamp(),
         atualizado_at = clock_timestamp()
   WHERE tenant_id = $1 AND sku = $2
  RETURNING sku
`;

/** A chave de uma cópia do cliente, desta loja. A base confere a mesma forma. */
const FORMA_DA_CHAVE = /^t\/([0-9a-f-]{36})\/produto\/[0-9]{4}\/(?:0[1-9]|1[0-2])\/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;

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

    async por(ctx, sku, fotoRef) {
      const { tenantId, actor } = exigirCtx(ctx);
      if (actor.kind !== "dono" || FORMA_DA_CHAVE.exec(fotoRef)?.[1] !== tenantId) return erro("VALIDATION_ERROR");
      return comTenant(tenantId, async (cliente) => {
        const [linha] = (await cliente.query(SQL_TRANCAR_FOTO, [tenantId, sku])).rows;
        if (linha === undefined) return erro("NOT_FOUND");
        if (linha["foto_ref"] === fotoRef && linha["apagado"] !== true) return ok({ posta: true });
        const jaSaiu = (linha["fotos_retiradas"] as readonly string[]).includes(fotoRef);
        if (linha["apagado"] === true || jaSaiu) {
          await cliente.query(SQL_LARGAR_FOTO, [tenantId, sku, fotoRef]);
          return jaSaiu ? ok({ posta: false }) : erro("NOT_FOUND");
        }
        await cliente.query(SQL_POR_FOTO, [tenantId, sku, fotoRef]);
        await cliente.query(SQL_AUDITAR, [
          tenantId, ACTOR_AUDITADO[actor.kind], actor.id, "settings.update", ENTIDADE_AUDITADA, sku, null,
          `fotografia posta\u001f${fotoRef}\u001f${String(linha["foto_ref"] ?? "")}`,
        ]);
        return ok({ posta: true });
      });
    },
  };
}
