/**
 * Apaga do armazenamento as fotografias que os donos tiraram dos produtos (KAM-606), no `onboarding-lote`.
 *
 * ```text
 * foto_retirada_por_apagar_age_seconds   gauge   há quanto tempo espera a mais antiga; 0 sem nenhuma
 * ```
 *
 * Primeiro os ficheiros, e só depois a marca. A marca só sai se for a que se leu: quem carrega no botão antigo do
 * WhatsApp volta a gravar a cópia e põe uma marca nova, e a volta seguinte apaga-a. Uma que falha fica para a seguinte,
 * e não pára as outras. Sem interruptor: sem nenhuma fotografia tirada, só lê.
 *
 * **Ao arrancar e uma vez por dia apaga-as todas outra vez**, com marca ou sem ela. O botão antigo grava o ficheiro antes de
 * falar com o COM: se demorar de mais, ou se o COM não responder, o ficheiro volta e ninguém o marca. Apagar um que já lá
 * não está não é erro.
 *
 * shortcut: percorre os produtos todos em cada volta, sem índice, e a volta do dia faz um pedido por fotografia já tirada;
 * rever quando a tabela passar de cem mil linhas.
 */

import type { Logger } from "@kamba/core-ts/logger";
import type { ConjuntoDoLote } from "@kamba/core-ts/qualidade";
import type { StorageProvider } from "@kamba/core-ts/storage";

import { MetricaDaEspera } from "./retidos.ts";

export const INTERVALO_DAS_FOTOGRAFIAS_MS = 5 * 60_000;
export const INTERVALO_DA_VOLTA_COMPLETA_MS = 24 * 3_600_000;

/** Também de um produto apagado: o ficheiro ficou. A mais antiga primeiro. `$1`: também as que não têm marca. */
export const SQL_FOTOGRAFIAS_POR_APAGAR = `
  SELECT tenant_id, sku, fotos_retiradas, foto_por_apagar_at::text AS marca
    FROM platform.offer_terms
   WHERE foto_por_apagar_at IS NOT NULL OR ($1::boolean AND cardinality(fotos_retiradas) > 0)
   ORDER BY foto_por_apagar_at
`;

export const SQL_FOTOGRAFIAS_APAGADAS = `
  UPDATE platform.offer_terms
     SET foto_por_apagar_at = NULL
   WHERE tenant_id = $1::uuid AND sku = $2 AND foto_por_apagar_at = $3::timestamptz
`;

export const SQL_IDADE_DAS_POR_APAGAR = `
  SELECT coalesce(max(EXTRACT(EPOCH FROM (now() - foto_por_apagar_at))), 0)::float8 AS valor
    FROM platform.offer_terms
   WHERE foto_por_apagar_at IS NOT NULL
`;

export async function apagarFotografias(
  lote: Pick<ConjuntoDoLote, "query">,
  armazenamento: () => Pick<StorageProvider, "delete">,
  log: Pick<Logger, "info" | "error">,
  todas: boolean,
): Promise<void> {
  try {
    const { rows } = await lote.query(SQL_FOTOGRAFIAS_POR_APAGAR, [todas]);
    if (rows.length === 0) return;
    const sto = armazenamento();
    for (const linha of rows) {
      const tenantId = String(linha["tenant_id"]);
      try {
        for (const key of linha["fotos_retiradas"] as readonly string[]) await sto.delete({ tenantId }, { key } as never);
        if (linha["marca"] === null) continue;
        await lote.query(SQL_FOTOGRAFIAS_APAGADAS, [tenantId, linha["sku"], linha["marca"]]);
        log.info({ outcome: "fotografia_apagada", tenant_id: tenantId });
      } catch (erro) {
        log.error({ outcome: "fotografia_por_apagar", tenant_id: tenantId, error_code: nomeDe(erro) });
      }
    }
  } catch (erro) {
    log.error({ outcome: "fotografias_por_apagar_por_ler", error_code: nomeDe(erro) });
  }
}

const nomeDe = (erro: unknown): string => (erro instanceof Error ? erro.name : "desconhecido");

/** A do processo, como as do `retidos.ts`. */
export const FOTOGRAFIAS_POR_APAGAR = new MetricaDaEspera(
  "foto_retirada_por_apagar_age_seconds", "Idade da fotografia tirada mais antiga ainda por apagar, em segundos.",
  SQL_IDADE_DAS_POR_APAGAR, "fotografias_por_apagar_por_ler",
);
