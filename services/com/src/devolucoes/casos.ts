/**
 * Os casos de devolução e o que o dono decide sobre eles (KAM-404).
 *
 * ```text
 * listar(ctx)            os casos da loja, os por resolver primeiro, com o prazo de cada um
 * resolver(ctx, pedido)  reembolsado, credito, engano ou falhou
 * ```
 *
 * **O COM grava a decisão e o PAY fecha o caso.** A `refund_cases` tem um só dono
 * (fundador, 2026-11-12). Uma decisão final escreve-se na `refund_decisions` e emite
 * `order.refund_resolved`; o consumidor do PAY fecha o caso ao lê-lo. O que o dono vê
 * sai da decisão, e por isso não espera pela fila.
 *
 * **A plataforma não move dinheiro** (ADR-004): `reembolsado` quer dizer que a loja
 * já devolveu da conta dela, e `credito` é um registo, que nenhuma compra gasta sozinha.
 */

import { lerDefinicoes, PRAZO_DA_DEVOLUCAO } from "@kamba/core-ts/definicoes";

import {
  CAUSA_DO_REEMBOLSO,
  EMISSOES,
  emitir,
  lerEncomenda,
  payloadDeReembolsoResolvido,
  REEMBOLSADA,
  transition,
  type Encomendas,
  type MotivoDeReembolso,
} from "../orders/index.ts";
import type { ClienteSql } from "../orders/contrato.ts";
import { type Ctx, eUuid } from "../port/index.ts";
import { idsDoRegisto, repoBase } from "../repo-base/index.ts";
import { referenciaServe } from "./extracto.ts";

/** Porque uma devolução não se fez. O caso fica aberto. */
export const MOTIVOS_DA_FALHA = ["conta_errada", "recusado_pelo_banco", "cliente_nao_responde", "outro"] as const;
export type MotivoDaFalha = (typeof MOTIVOS_DA_FALHA)[number];

/**
 * O que o dono pode dizer de um caso. O `engano` é «não há nada a devolver»: o mesmo dinheiro
 * contado duas vezes. Também o escreve quem desfaz a entrada do extracto que abriu o caso.
 */
export const DESFECHOS_DO_DONO = ["reembolsado", "credito", "engano", "falhou"] as const;
export type DesfechoDoDono = (typeof DESFECHOS_DO_DONO)[number];

/** Os motivos de dinheiro a mais. Uma entrada do extracto só se junta a um caso destes. */
export const MOTIVOS_DE_EXCEDENTE: readonly MotivoDeReembolso[] = ["pagamento_duplicado", "pagamento_apos_cancelamento"];

/**
 * Os motivos em que se devolve sem mexer na encomenda, e que podem ficar em crédito ou ser engano: o
 * excedente, e a parte que a loja quis devolver ao corrigir uma encomenda paga (KAM-411).
 */
export const MOTIVOS_SEM_TRANSICAO: readonly MotivoDeReembolso[] = [...MOTIVOS_DE_EXCEDENTE, "correccao_da_loja"];

/** Quantos casos se mostram. */
export const CASOS_POR_PAGINA = 100;

export interface CasoDeDevolucao {
  readonly id: string;
  readonly orderId: string;
  readonly numeroPublico: string;
  readonly estadoDaEncomenda: string;
  readonly motivo: MotivoDeReembolso;
  readonly valorMinor: bigint;
  readonly currency: string;
  /** `null` enquanto o dono não decide. */
  readonly desfecho: "reembolsado" | "credito" | "engano" | null;
  readonly provaRef: string | null;
  readonly criadoAt: string;
  /** Até quando a loja diz que resolve. Passado, o painel avisa; nada se decide sozinho. */
  readonly prazoAt: string;
  readonly atrasado: boolean;
  readonly podeCredito: boolean;
  /** A última tentativa que falhou, se o caso continua por resolver. */
  readonly falha: { readonly motivo: MotivoDaFalha; readonly em: string } | null;
  /**
   * Outro caso da mesma encomenda e do mesmo valor, que pode ser o mesmo dinheiro: um que
   * também está `por_resolver`, ou um que a loja já deu por `tratado`.
   */
  readonly repetido: "por_resolver" | "tratado" | null;
}

export interface PedidoDeResolucao {
  readonly casoId: string;
  readonly desfecho: DesfechoDoDono;
  readonly motivoDaFalha: MotivoDaFalha | null;
  readonly provaRef: string | null;
}

/** Porque uma acção certa na forma não se pode fazer. O painel tem um texto para cada um. */
export type RecusaDaDevolucao =
  | "caso_desconhecido"
  | "caso_ja_resolvido"
  | "sem_credito"
  | "encomenda_mudou";

export type RespostaDaResolucao =
  | { readonly feito: true; readonly caso: CasoDeDevolucao }
  | { readonly feito: false; readonly motivo: RecusaDaDevolucao };

/** Só os casos abertos por um pedido da encomenda: os de uma reversão são de quem a pediu. */
const CASOS = `
  SELECT r.id, r.order_id, r.motivo, r.valor_minor, r.pedido_evento_id, r.criado_at,
         m.numero_publico, m.estado, m.currency,
         f.desfecho, f.prova_ref, t.motivo_da_falha, t.criado_at AS falhou_at, o.repetido
    FROM platform.refund_cases r
    JOIN platform.orders_mirror m ON m.tenant_id = r.tenant_id AND m.id = r.order_id
    LEFT JOIN platform.refund_decisions f
           ON f.tenant_id = r.tenant_id AND f.refund_case_id = r.id AND f.desfecho <> 'falhou'
    LEFT JOIN LATERAL (
           SELECT d.motivo_da_falha, d.criado_at FROM platform.refund_decisions d
            WHERE d.tenant_id = r.tenant_id AND d.refund_case_id = r.id AND d.desfecho = 'falhou'
            ORDER BY d.criado_at DESC LIMIT 1) t ON true
    LEFT JOIN LATERAL (
           SELECT CASE WHEN bool_or(d.desfecho IN ('reembolsado', 'credito')) THEN 'tratado'
                       WHEN bool_or(d.desfecho IS NULL) THEN 'por_resolver' END AS repetido
             FROM platform.refund_cases i
             LEFT JOIN platform.refund_decisions d
                    ON d.tenant_id = i.tenant_id AND d.refund_case_id = i.id AND d.desfecho <> 'falhou'
            WHERE i.tenant_id = r.tenant_id AND i.order_id = r.order_id AND i.valor_minor = r.valor_minor
              AND i.id <> r.id AND i.pedido_evento_id IS NOT NULL) o ON true
   WHERE r.tenant_id = $1 AND r.pedido_evento_id IS NOT NULL
`;

/** Os por resolver, do mais antigo; depois os resolvidos, do mais recente. */
export const SQL_CASOS_DA_LOJA = `${CASOS}
   ORDER BY (f.desfecho IS NULL) DESC,
            CASE WHEN f.desfecho IS NULL THEN r.criado_at END,
            r.criado_at DESC
   LIMIT $2
`;

export const SQL_CASO = `${CASOS} AND r.id = $2`;

/** Zero linhas: outra decisão final chegou primeiro. */
export const SQL_DECIDIR = `
  INSERT INTO platform.refund_decisions AS d
         (tenant_id, refund_case_id, desfecho, motivo_da_falha, prova_ref, actor_type, actor_id)
  VALUES ($1, $2, $3, $4, $5, 'owner', $6)
  ON CONFLICT (tenant_id, refund_case_id) WHERE desfecho <> 'falhou' DO NOTHING
  RETURNING id
`;

const DIA_MS = 86_400_000;

function instante(valor: unknown): string {
  return valor instanceof Date ? valor.toISOString() : new Date(String(valor)).toISOString();
}

function comoCaso(linha: Readonly<Record<string, unknown>>, prazoDias: number, agora: Date): CasoDeDevolucao {
  const criadoAt = instante(linha["criado_at"]);
  const prazo = Date.parse(criadoAt) + prazoDias * DIA_MS;
  const motivo = String(linha["motivo"]) as MotivoDeReembolso;
  const desfecho = (linha["desfecho"] ?? null) as CasoDeDevolucao["desfecho"];
  return {
    id: String(linha["id"]),
    orderId: String(linha["order_id"]),
    numeroPublico: String(linha["numero_publico"]),
    estadoDaEncomenda: String(linha["estado"]),
    motivo,
    valorMinor: BigInt(String(linha["valor_minor"])),
    currency: String(linha["currency"]),
    desfecho,
    provaRef: linha["prova_ref"] == null ? null : String(linha["prova_ref"]),
    criadoAt,
    prazoAt: new Date(prazo).toISOString(),
    atrasado: desfecho === null && agora.getTime() > prazo,
    podeCredito: MOTIVOS_SEM_TRANSICAO.includes(motivo),
    falha:
      desfecho !== null || linha["motivo_da_falha"] == null
        ? null
        : { motivo: String(linha["motivo_da_falha"]) as MotivoDaFalha, em: instante(linha["falhou_at"]) },
    repetido: desfecho === null ? ((linha["repetido"] ?? null) as CasoDeDevolucao["repetido"]) : null,
  };
}

async function prazoDaLoja(cliente: ClienteSql, tenantId: string): Promise<number> {
  const [prazo] = await lerDefinicoes(cliente, tenantId, [PRAZO_DA_DEVOLUCAO]);
  return Number(prazo?.valor ?? PRAZO_DA_DEVOLUCAO.omissao);
}

export async function listarCasos(
  cliente: ClienteSql,
  tenantId: string,
  agora: Date,
): Promise<{ readonly casos: readonly CasoDeDevolucao[]; readonly prazoDias: number }> {
  const prazoDias = await prazoDaLoja(cliente, tenantId);
  const { rows } = await cliente.query(SQL_CASOS_DA_LOJA, [tenantId, CASOS_POR_PAGINA]);
  return { prazoDias, casos: rows.map((linha) => comoCaso(linha, prazoDias, agora)) };
}

async function lerCaso(cliente: ClienteSql, tenantId: string, casoId: string, agora: Date): Promise<CasoDeDevolucao | null> {
  const [linha] = (await cliente.query(SQL_CASO, [tenantId, casoId])).rows;
  return linha === undefined ? null : comoCaso(linha, await prazoDaLoja(cliente, tenantId), agora);
}

/** A forma do pedido: só o que falhou tem motivo, e só o que devolveu tem prova. */
export function resolucaoAceite(p: PedidoDeResolucao): boolean {
  return (
    eUuid(p.casoId) &&
    (p.desfecho === "falhou") === (p.motivoDaFalha !== null) &&
    (p.provaRef === null || (p.desfecho === "reembolsado" && referenciaServe(p.provaRef)))
  );
}

/** Grava a decisão final e avisa o PAY. `false`: já havia uma. */
export async function decidirCaso(
  cliente: ClienteSql,
  ctx: Ctx,
  caso: Pick<CasoDeDevolucao, "id" | "orderId">,
  desfecho: "reembolsado" | "credito" | "engano",
  provaRef: string | null,
): Promise<boolean> {
  const { rows } = await cliente.query(SQL_DECIDIR, [ctx.tenantId, caso.id, desfecho, null, provaRef, ctx.actor.id]);
  if (rows.length === 0) return false;
  await emitir(cliente, ctx.tenantId, {
    ...EMISSOES.reembolsoResolvido,
    orderId: caso.orderId,
    payload: payloadDeReembolsoResolvido(caso.orderId, caso.id, desfecho),
  });
  return true;
}

/** Desfaz a transacção: a decisão e a encomenda mudam juntas, ou não muda nenhuma. */
export class EncomendaMudouError extends Error {
  override readonly name = "EncomendaMudouError";
}

/** Na transacção de quem chama. Lança `EncomendaMudouError` se a encomenda não aceita o reembolso. */
export async function resolverCaso(
  cliente: ClienteSql,
  ctx: Ctx,
  pedido: PedidoDeResolucao,
  agora: Date,
  bandeiras: readonly string[],
): Promise<RespostaDaResolucao> {
  const { tenantId } = ctx;
  const { desfecho, provaRef } = pedido;
  const antes = await lerCaso(cliente, tenantId, pedido.casoId, agora);
  if (antes === null) return { feito: false, motivo: "caso_desconhecido" };
  if (antes.desfecho !== null) {
    // A mesma decisão outra vez, com a resposta da primeira perdida, não é um erro.
    return antes.desfecho === desfecho && antes.provaRef === provaRef
      ? { feito: true, caso: antes }
      : { feito: false, motivo: "caso_ja_resolvido" };
  }
  if ((desfecho === "credito" || desfecho === "engano") && !antes.podeCredito) return { feito: false, motivo: "sem_credito" };

  if (desfecho === "falhou") {
    await cliente.query(SQL_DECIDIR, [tenantId, antes.id, desfecho, pedido.motivoDaFalha, null, ctx.actor.id]);
  } else {
    if (!(await decidirCaso(cliente, ctx, antes, desfecho, provaRef))) {
      return { feito: false, motivo: "caso_ja_resolvido" };
    }
    // Devolver o excedente, ou uma parte, não muda a encomenda.
    if (!MOTIVOS_SEM_TRANSICAO.includes(antes.motivo)) {
      await marcarReembolsada(cliente, ctx, antes, provaRef, bandeiras);
    }
  }
  const depois = await lerCaso(cliente, tenantId, antes.id, agora);
  return depois === null ? { feito: false, motivo: "caso_desconhecido" } : { feito: true, caso: depois };
}

async function marcarReembolsada(
  cliente: ClienteSql,
  ctx: Ctx,
  caso: CasoDeDevolucao,
  provaRef: string | null,
  bandeiras: readonly string[],
): Promise<void> {
  const ids = await idsDoRegisto(cliente, ctx.tenantId);
  const e: Encomendas = { ctx, repo: repoBase(cliente, ctx.tenantId, ids.merchantId), emitir: cliente, bandeiras };
  const encomenda = await lerEncomenda(e, caso.orderId);
  if (encomenda?.["estado"] === REEMBOLSADA) return;
  const r = await transition(e, {
    orderId: caso.orderId,
    para: REEMBOLSADA,
    expectedVersion: Number(encomenda?.["version"] ?? 0),
    causa: { causa: CAUSA_DO_REEMBOLSO },
    provaRef,
  });
  if (r.tipo !== "ok") throw new EncomendaMudouError(`a encomenda ${caso.orderId} nao aceita o reembolso`);
}
