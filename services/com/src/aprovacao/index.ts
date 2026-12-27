/**
 * A resposta da loja a uma encomenda, do lado das operações (KAM-432). A descrição dos ficheiros
 * está no `contrato.ts`.
 *
 * | Operação | Quem |
 * |---|---|
 * | `porAprovar` | `dono` ou `ops`, e o `agente` em nome do dono |
 * | `decidir` | os mesmos |
 *
 * O `agente` diz por que contacto fala, e o COM confere na base que ele é o dono **agora**: a
 * conversa que o AGR abriu como dono não chega para aceitar uma encomenda. Na auditoria e no registo
 * fica o dono, e não o assistente que lhe levou a resposta.
 *
 * Monta-se sempre: a `COM_APROVACAO_DO_DONO` só decide se uma encomenda nasce à espera.
 */

import type { ClienteSql } from "../orders/contrato.ts";
import type { Encomendas } from "../orders/transition.ts";
import { type ComTenant, type Ctx, erro, eUuid, exigirCtx, ok, type Resultado } from "../port/index.ts";
import { idsDoRegisto, repoBase } from "../repo-base/index.ts";
import { SQL_E_O_DONO, SQL_POR_APROVAR, TECTO_POR_APROVAR } from "./consultas.ts";
import type { MotivoDaRecusa, PorAprovar, RespostaDaAprovacao } from "./contrato.ts";
import { decidir } from "./decidir.ts";

export * from "./contrato.ts";
export * from "./consultas.ts";
export { decidir } from "./decidir.ts";
export { prazoDaAprovacao } from "./prazo.ts";

export interface OperacoesDaAprovacao {
  porAprovar(ctx: Ctx, contactoDoDono?: string): Promise<Resultado<readonly PorAprovar[]>>;
  /** `recusa` a `null` é aceitar. */
  decidir(
    ctx: Ctx,
    orderId: string,
    recusa: MotivoDaRecusa | null,
    contactoDoDono?: string,
  ): Promise<Resultado<RespostaDaAprovacao>>;
}

function vista(linha: Readonly<Record<string, unknown>>): PorAprovar {
  const linhas = linha["lines_snapshot"] as readonly { readonly nome: string; readonly qty: number }[];
  return {
    orderId: String(linha["id"]),
    numeroPublico: String(linha["numero_publico"]),
    totalMinor: BigInt(String(linha["total_minor"])),
    currency: String(linha["currency"]),
    entregaModo: String(linha["entrega_modo"]),
    linhas: linhas.map(({ nome, qty }) => ({ nome, qty })),
    criadoAt: new Date(linha["criado_at"] as string | Date).toISOString(),
    ate: new Date(linha["confirmacao_dono_ate"] as string | Date).toISOString(),
  };
}

export function operacoesDaAprovacao(
  comTenant: ComTenant,
  {
    reservarNaCriacao = false,
    bandeiras = [],
    agora = () => new Date(),
  }: { readonly reservarNaCriacao?: boolean; readonly bandeiras?: readonly string[]; readonly agora?: () => Date } = {},
): OperacoesDaAprovacao {
  const correr = async <T>(
    ctx: Ctx,
    contacto: string | undefined,
    trabalho: (e: Encomendas) => Promise<T | null>,
  ): Promise<Resultado<T>> => {
    const { kind } = ctx.actor;
    const peloDono = kind === "agente" && contacto !== undefined && eUuid(contacto) ? contacto.toLowerCase() : null;
    if (kind !== "dono" && kind !== "ops" && peloDono === null) return erro("VALIDATION_ERROR");
    const valor = await comTenant(ctx.tenantId, async (cliente) => {
      const sql = cliente as unknown as ClienteSql;
      const ids = await idsDoRegisto(sql, ctx.tenantId);
      const repo = repoBase(sql, ctx.tenantId, ids.merchantId);
      if (peloDono !== null && (await repo.noTenant(SQL_E_O_DONO, [peloDono])).length === 0) return null;
      const quem = peloDono === null ? ctx : { ...ctx, actor: { kind: "dono" as const, id: peloDono } };
      return await trabalho({ ctx: quem, repo, emitir: sql, bandeiras, agora });
    });
    return valor === null ? erro("NOT_FOUND") : ok(valor);
  };
  return {
    async porAprovar(ctx, contacto) {
      return await correr(exigirCtx(ctx), contacto, async (e) =>
        (await e.repo.noTenant(SQL_POR_APROVAR, [TECTO_POR_APROVAR])).map(vista),
      );
    },
    async decidir(ctx, orderId, recusa, contacto) {
      const validado = exigirCtx(ctx);
      if (!eUuid(orderId)) return erro("VALIDATION_ERROR");
      return await correr(validado, contacto, (e) => decidir(e, orderId.toLowerCase(), { recusa }, reservarNaCriacao));
    },
  };
}
