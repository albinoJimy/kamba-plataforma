/**
 * Passadas as 72 h, a pessoa começa a dar a segunda confirmação dos pagamentos (KAM-433).
 *
 * Corre como `kamba_batch`, o único papel que pode registar: o painel só abre o pedido e o AGR só
 * prova o telefone. A `confirmador_registar` (revisão `0120`) lê o contacto outra vez, porque em
 * três dias pode ter sido apagado, fundido noutro ou passado a dono, e então cancela o pedido.
 */

import type { Logger } from "@kamba/core-ts/logger";
import type { ConjuntoDoLote } from "@kamba/core-ts/qualidade";
import { comTenant } from "@kamba/core-ts/tenant_guard";

export const SQL_REGISTO_EXPIRAR = `
  UPDATE platform.payment_confirmer_requests SET estado = 'expirado', decidido_at = now()
   WHERE estado = 'pedido' AND prazo <= now()
`;
export const SQL_REGISTO_VENCIDOS = `
  SELECT r.id::text AS id, r.tenant_id::text AS tenant_id
    FROM platform.payment_confirmer_requests r
   WHERE r.estado = 'em_espera' AND r.prazo <= now()
   ORDER BY r.prazo
`;
/** `$1` o pedido. A função tranca-o, e um cancelamento que chegou antes devolve `NULL`. */
export const SQL_REGISTO_REGISTAR = `
  SELECT platform.confirmador_registar($1::uuid) AS desfecho
`;

export interface ResultadoDoRegisto {
  readonly registados: number;
  readonly cancelados: number;
  /** O código de cada falha (o `SQLSTATE`, ou o nome do erro), sem o tenant. */
  readonly falhas: readonly string[];
}

/** Uma volta: cada pedido na sua transacção; a falha de um não pára os outros. */
export async function registarSegundasPessoas(lote: ConjuntoDoLote): Promise<ResultadoDoRegisto> {
  let registados = 0;
  let cancelados = 0;
  const falhas: string[] = [];
  await lote.query(SQL_REGISTO_EXPIRAR);
  for (const linha of (await lote.query(SQL_REGISTO_VENCIDOS)).rows) {
    const [pedido, tenantId] = [String(linha["id"]), String(linha["tenant_id"])];
    let ligacao: Awaited<ReturnType<ConjuntoDoLote["connect"]>> | undefined;
    let estragada: Error | undefined;
    try {
      const c = (ligacao = await lote.connect());
      const { rows } = await comTenant(c, tenantId, () => c.query(SQL_REGISTO_REGISTAR, [pedido]));
      const desfecho = rows[0]?.["desfecho"];
      if (desfecho === "activo") registados += 1;
      if (desfecho === "cancelado") cancelados += 1;
    } catch (erro) {
      estragada = erro instanceof Error ? erro : new Error("registo da segunda pessoa falhou");
      falhas.push((estragada as Error & { code?: string }).code ?? estragada.name);
    } finally {
      ligacao?.release(estragada);
    }
  }
  return { registados, cancelados, falhas };
}

/** A volta e a sua linha de registo: em números, nunca pelo tenant. */
export async function voltaDoRegisto(lote: ConjuntoDoLote, log: Pick<Logger, "info" | "error">): Promise<void> {
  try {
    const r = await registarSegundasPessoas(lote);
    if (r.falhas.length > 0) log.error({ outcome: "segunda_pessoa_volta_com_falhas", error_code: r.falhas[0] ?? "" });
    else log.info({ outcome: "segunda_pessoa_volta_concluida" });
  } catch {
    log.error({ outcome: "segunda_pessoa_volta_falhou", error_code: "segunda_pessoa_volta_falhou" });
  }
}
