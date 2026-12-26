/**
 * O ficheiro que um cliente mandou como comprovativo, para a loja o ver no painel (KAM-402).
 *
 * Corre no lote porque é ele que lê o armazenamento: a credencial do painel só grava (KAM-252). A
 * consulta corre como `kamba_app`, sob a RLS da loja, e pede as três coisas ao mesmo tempo: a loja,
 * a encomenda e um ficheiro que o cliente juntou a uma cobrança dela. Um `asset_id` de outra
 * encomenda, ou uma imagem que ninguém juntou, não saem por aqui.
 */

import type { StorageProvider } from "@kamba/core-ts/storage";
import { comTenant } from "@kamba/core-ts/tenant_guard";

/** A `KAMBA_COMPROVATIVO_DE_TRANSFERENCIA` (KAM-402): a mesma do AGR, da entrada e do lote. */
export function comprovativosLigados(env: Readonly<Record<string, string | undefined>>): boolean {
  return env["KAMBA_COMPROVATIVO_DE_TRANSFERENCIA"]?.trim() === "ligada";
}

/** O que sai para o painel. A lista é a do que o MED guarda de um cliente. */
export const TIPOS_DO_COMPROVATIVO: readonly string[] = ["image/jpeg", "image/png", "application/pdf"];

/** `$1` a loja, `$2` a encomenda, `$3` o ficheiro. */
export const SQL_COMPROVATIVO = `
  SELECT a.storage_ref, a.sha256, a.content_type, a.size
    FROM platform.manual_confirmations m
    JOIN platform.payment_charges c ON c.tenant_id = m.tenant_id AND c.id = m.charge_id
    JOIN platform.media_assets a ON a.tenant_id = m.tenant_id AND a.asset_id = $3::uuid
   WHERE m.tenant_id = $1 AND c.order_id = $2::uuid
     AND m.fase = 'comprovativo_cliente' AND m.canal_msg_id = 'comprovativo:' || ($3::uuid)::text
     AND a.estado = 'armazenado' AND a.storage_ref IS NOT NULL
     AND (a.retain_until IS NULL OR a.retain_until > now())
`;

export interface Comprovativo {
  readonly bytes: Uint8Array;
  readonly contentType: string;
}

/** O ficheiro, ou `null` se não há nenhum que se possa mostrar. */
export type LerComprovativo = (tenantId: string, orderId: string, assetId: string) => Promise<Comprovativo | null>;

interface Ligacao {
  query(sql: string, parametros?: readonly unknown[]): Promise<{ readonly rows: readonly Record<string, unknown>[] }>;
  release(erro?: Error): void;
}

export function comprovativoDoLote(o: {
  readonly app: { connect(): Promise<Ligacao> };
  readonly armazenamento: Pick<StorageProvider, "get">;
}): LerComprovativo {
  return async (tenantId, orderId, assetId) => {
    const c = await o.app.connect();
    let linha: Record<string, unknown> | undefined;
    let estragada: Error | undefined;
    try {
      linha = (await comTenant(c, tenantId, () => c.query(SQL_COMPROVATIVO, [tenantId, orderId, assetId]))).rows[0];
    } catch (erro) {
      estragada = erro instanceof Error ? erro : new Error("comprovativo");
      throw erro;
    } finally {
      c.release(estragada);
    }
    const contentType = String(linha?.["content_type"]);
    if (linha === undefined || !TIPOS_DO_COMPROVATIVO.includes(contentType)) return null;
    // A ligação já voltou ao conjunto: a leitura do ficheiro não a prende.
    const partes: Uint8Array[] = [];
    const corpo = await o.armazenamento.get(
      { tenantId },
      { key: String(linha["storage_ref"]), tamanho: Number(linha["size"]), sha256: String(linha["sha256"]) },
    );
    for await (const parte of corpo) partes.push(parte);
    return { bytes: Buffer.concat(partes), contentType };
  };
}
