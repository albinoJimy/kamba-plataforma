/**
 * Passadas as 72 h, a pessoa começa a dar a segunda confirmação dos pagamentos (KAM-433).
 *
 * Corre como `kamba_batch`, o único papel que pode registar: o painel só abre o pedido e o AGR só
 * prova o telefone. A `confirmador_registar` (revisão `0127`) lê o contacto outra vez, porque em
 * três dias pode ter sido apagado, fundido noutro ou passado a dono, e então cancela o pedido.
 */

import type { Logger } from "@kamba/core-ts/logger";
import type { ConjuntoDoLote } from "@kamba/core-ts/qualidade";
import { comTenant } from "@kamba/core-ts/tenant_guard";

import { umaLinhaPorFalha } from "./falhas.ts";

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

/** Uma restrita pela Meta continua a vender: sem ela aqui, o dono que mudasse de número nunca mais confirmava (KAM-497). */
export const SQL_REGISTO_LOJAS = `
  SELECT t.id::text AS tenant_id FROM platform.tenants t WHERE t.estado IN ('ativo', 'restrito') ORDER BY t.id
`;
/** `true` se o dono passou agora a poder dar a primeira confirmação. */
export const SQL_REGISTO_DO_DONO = `
  SELECT platform.confirmador_do_dono() AS desfecho
`;

export interface ResultadoDoRegisto {
  /** Os donos que passaram a confirmar: até à `0127`, só as sementes os escreviam. */
  readonly donos: number;
  readonly registados: number;
  readonly cancelados: number;
  /** O aviso ao dono não chegou a sair, e a espera volta ao princípio. */
  readonly porAvisar: number;
  /** O código de cada falha (o `SQLSTATE`, ou o nome do erro), sem o tenant. */
  readonly falhas: readonly string[];
}

/** Uma volta, só com a `COM_SEGUNDA_PESSOA`: cada loja e cada pedido na sua transacção; a falha de um não pára os outros. */
export async function registarSegundasPessoas(lote: ConjuntoDoLote): Promise<ResultadoDoRegisto> {
  const contas = { donos: 0, registados: 0, cancelados: 0, porAvisar: 0 };
  const falhas: string[] = [];
  async function noTenant(tenantId: string, sql: string, valores: readonly unknown[]): Promise<unknown> {
    let ligacao: Awaited<ReturnType<ConjuntoDoLote["connect"]>> | undefined;
    let estragada: Error | undefined;
    try {
      const c = (ligacao = await lote.connect());
      return (await comTenant(c, tenantId, () => c.query(sql, valores))).rows[0]?.["desfecho"];
    } catch (erro) {
      estragada = erro instanceof Error ? erro : new Error("registo da segunda pessoa falhou");
      falhas.push((estragada as Error & { code?: string }).code ?? estragada.name);
      return undefined;
    } finally {
      ligacao?.release(estragada);
    }
  }
  await lote.query(SQL_REGISTO_EXPIRAR);
  // shortcut: uma transacção por loja activa em cada volta, rever às cem lojas.
  for (const { tenant_id: loja } of (await lote.query(SQL_REGISTO_LOJAS)).rows) {
    if ((await noTenant(String(loja), SQL_REGISTO_DO_DONO, [])) === true) contas.donos += 1;
  }
  for (const linha of (await lote.query(SQL_REGISTO_VENCIDOS)).rows) {
    const desfecho = await noTenant(String(linha["tenant_id"]), SQL_REGISTO_REGISTAR, [String(linha["id"])]);
    if (desfecho === "activo") contas.registados += 1;
    if (desfecho === "cancelado") contas.cancelados += 1;
    if (desfecho === "por_avisar") contas.porAvisar += 1;
  }
  return { ...contas, falhas };
}

/** A volta e a sua linha de registo: em números, nunca pelo tenant. */
export async function voltaDoRegisto(lote: ConjuntoDoLote, log: Pick<Logger, "info" | "error">): Promise<void> {
  try {
    const r = await registarSegundasPessoas(lote);
    // Uma linha por código, e não por loja. O `40P01` escreve-se `40_P01`, a forma que o *logger* aceita.
    const codigos = [...new Set(r.falhas.map((f) => f.replace(/^(\d+)([A-Z])/, "$1_$2")))];
    if (codigos.length > 0) umaLinhaPorFalha(log, "segunda_pessoa_volta_com_falhas", codigos);
    else log.info({ outcome: "segunda_pessoa_volta_concluida" });
  } catch {
    log.error({ outcome: "segunda_pessoa_volta_falhou", error_code: "segunda_pessoa_volta_falhou" });
  }
}
