/**
 * A saída e a entrega de uma encomenda, do lado das operações (KAM-408). A descrição dos ficheiros
 * está no `contrato.ts`.
 *
 * | Operação | Quem |
 * |---|---|
 * | `marcar` | `dono`: é o papel dele que a base escreve numa entregue (KAM-204) |
 * | `reagendar`, `aoCliente` | `agente`, a pedido do cliente da encomenda |
 * | `responderSeRecebeu` | `agente`, com a resposta do cliente, só com a `COM_PERGUNTA_SE_RECEBEU` (KAM-675) |
 *
 * Só com a `COM_SAIDA_E_ENTREGA` e a `COM_PREPARACAO`: sem elas nada disto se monta. Sair para
 * entrega pede também a `COM_DELIVERY_ENABLED`; levantar não.
 */

import type { ClienteSql } from "../orders/contrato.ts";
import type { Encomendas } from "../orders/transition.ts";
import { type ComTenant, type Ctx, erro, type Erro, eUuid, exigirCtx, ok, type Resultado } from "../port/index.ts";
import { periodoValido } from "../levantamento/horario.ts";
import { exigirTenant, repoBase } from "../repo-base/index.ts";
import type { Entrega, OpcaoDeEntrega, PassoDaEntrega, RespostaDaEntrega, RespostaDoReagendamento, RespostaDoRecebido } from "./contrato.ts";
import { marcar } from "./marcar.ts";
import { responderSeRecebeu } from "./recebeu.ts";
import { type EntregaAoCliente, entregaAoCliente, reagendar } from "./reagendar.ts";

export * from "./contrato.ts";
export * from "./consultas.ts";
export { acompanharPagamento, BANDEIRA_DA_ENTREGA, EntregaPorMarcar, marcar, type ResultadoDaEntrega } from "./marcar.ts";
export { DIAS_A_OFERECER, type EntregaAoCliente, entregaAoCliente, opcoesDaLoja, reagendar } from "./reagendar.ts";

export type ResultadoDaMarcacao =
  | { readonly tipo: "ok"; readonly valor: RespostaDaEntrega }
  /** Outro operador, ou o cliente que escolheu o dia, chegou primeiro: o estado que ficou. */
  | { readonly tipo: "conflito"; readonly valor: Entrega }
  | { readonly tipo: "erro"; readonly erro: Erro };

export interface OperacoesDaSaida {
  marcar(ctx: Ctx, orderId: string, passo: PassoDaEntrega, version: number): Promise<ResultadoDaMarcacao>;
  reagendar(ctx: Ctx, orderId: string, contactId: string, opcao: OpcaoDeEntrega): Promise<Resultado<RespostaDoReagendamento>>;
  aoCliente(ctx: Ctx, orderId: string): Promise<Resultado<EntregaAoCliente | null>>;
  /** Ausente sem a flag: a rota responde 501. */
  responderSeRecebeu?(ctx: Ctx, orderId: string, contactId: string, recebeu: boolean): Promise<Resultado<RespostaDoRecebido>>;
}

export function operacoesDaSaida(
  comTenant: ComTenant,
  bandeiras: readonly string[] = [],
  agora: () => Date = () => new Date(),
  pergunta = false,
): OperacoesDaSaida {
  const correr = <T>(ctx: Ctx, trabalho: (e: Encomendas) => Promise<T>): Promise<T> =>
    comTenant(ctx.tenantId, async (cliente) => {
      const sql = cliente as unknown as ClienteSql;
      await exigirTenant(sql, ctx.tenantId);
      return await trabalho({ ctx, repo: repoBase(sql, ctx.tenantId), emitir: sql, bandeiras, agora });
    });
  return {
    async marcar(ctx, orderId, passo, version) {
      const validado = exigirCtx(ctx);
      if (validado.actor.kind !== "dono" || !eUuid(orderId) || !Number.isInteger(version) || version < 0) {
        return { tipo: "erro", erro: "VALIDATION_ERROR" };
      }
      const r = await correr(validado, (e) => marcar(e, orderId.toLowerCase(), passo, version));
      return r.tipo === "desconhecida" ? { tipo: "erro", erro: "NOT_FOUND" } : r;
    },

    async reagendar(ctx, orderId, contactId, opcao) {
      const validado = exigirCtx(ctx);
      const certo = eUuid(orderId) && eUuid(contactId) && periodoValido(opcao.dia, opcao.dia);
      if (validado.actor.kind !== "agente" || !certo) return erro("VALIDATION_ERROR");
      const r = await correr(validado, (e) => reagendar(e, orderId.toLowerCase(), contactId.toLowerCase(), opcao));
      return r === null ? erro("NOT_FOUND") : ok(r);
    },

    async aoCliente(ctx, orderId) {
      const validado = exigirCtx(ctx);
      if (validado.actor.kind !== "agente" || !eUuid(orderId)) return erro("NOT_FOUND");
      return ok(
        await comTenant(validado.tenantId, (cliente) =>
          entregaAoCliente(cliente as unknown as ClienteSql, validado.tenantId, orderId.toLowerCase(), agora(), pergunta),
        ),
      );
    },

    ...(pergunta
      ? {
          async responderSeRecebeu(ctx: Ctx, orderId: string, contactId: string, recebeu: boolean) {
            const validado = exigirCtx(ctx);
            if (validado.actor.kind !== "agente" || !eUuid(orderId) || !eUuid(contactId)) return erro("VALIDATION_ERROR");
            const r = await correr(validado, (e) => responderSeRecebeu(e, orderId.toLowerCase(), contactId.toLowerCase(), recebeu));
            return r === null ? erro("NOT_FOUND") : ok(r);
          },
        }
      : {}),
  };
}
