/**
 * A gestão das vendas pelo dono, do lado das operações (KAM-411). A descrição dos ficheiros está no
 * `contrato.ts`.
 *
 * | Operação | Quem |
 * |---|---|
 * | `reservas`, `libertar`, `prolongar`, `propor`, `retirar`, `correccoes`, `reembolsar`, `vendas`, `ficha` | `dono` ou `ops` |
 * | `responder`, `aoCliente` | `agente`, a pedido do cliente da encomenda |
 *
 * Só com a `COM_PAINEL_DE_GESTAO`: sem ela nada disto se monta.
 */

import type { ClienteSql } from "../orders/contrato.ts";
import type { LeitorDosDados } from "../clientes/index.ts";
import type { Encomendas } from "../orders/transition.ts";
import { type ComTenant, type Ctx, erro, eUuid, exigirCtx, ok, type Resultado, type ResultadoFinal } from "../port/index.ts";
import { idsDoRegisto, repoBase } from "../repo-base/index.ts";
import { SQL_CLIENTE_DA_ENCOMENDA } from "./consultas.ts";
import {
  eMotivoDaCorreccao,
  type MotivoDaCorreccao,
  type PedidoDeCorreccao,
  type RespostaAoCliente,
  type RespostaDeCorrigir,
  type RespostaDeLibertar,
  type RespostaDeProlongar,
  type RespostaDeRetirar,
  type RespostaDoReembolso,
} from "./contrato.ts";
import { type CorreccaoAoCliente, correccaoAoCliente, maximoADevolver, propor, reembolsar, responder, retirar } from "./correccoes.ts";
import { auditar, recusaDeCorrigir, trancar } from "./encomenda.ts";
import {
  type CorreccaoDaEncomenda,
  correccoesDaEncomenda,
  type FichaDoCliente,
  fichaDoCliente,
  type Lista,
  type ReservaActiva,
  reservasActivas,
  type VendasPorFazer,
  vendasPorFazer,
} from "./listas.ts";
import type { MontagemDaGestao } from "./proposta.ts";
import { libertar, prolongar } from "./reservas.ts";

export * from "./contrato.ts";
export * from "./consultas.ts";
export type { CorreccaoAoCliente } from "./correccoes.ts";
export type {
  ArtigoDaLista,
  CarrinhoParado,
  CorreccaoDaEncomenda,
  FichaDoCliente,
  Lista,
  ReservaActiva,
  VendaPerdida,
  VendasPorFazer,
} from "./listas.ts";
export type { MontagemDaGestao } from "./proposta.ts";
export { MOTIVOS_DA_FICHA } from "./listas.ts";
export { GestaoPorFazer } from "./encomenda.ts";

/** O que já se corrigiu numa encomenda, e o que ainda se pode fazer. */
export interface CorreccoesDaEncomenda {
  readonly correccoes: readonly CorreccaoDaEncomenda[];
  /** Porque já não se propõe uma versão nova. `null` se se pode. */
  readonly naoCorrige: ReturnType<typeof recusaDeCorrigir>;
  /** Quanto se pode devolver ainda, sem desfazer a encomenda. Zero se não está paga. */
  readonly maximoMinor: bigint;
  readonly currency: string;
}

export interface OperacoesDaGestao {
  reservas(ctx: Ctx): Promise<Resultado<Lista<ReservaActiva>>>;
  libertar(ctx: Ctx, orderId: string): Promise<Resultado<RespostaDeLibertar>>;
  prolongar(ctx: Ctx, orderId: string, horas: number, visto: Date): Promise<Resultado<RespostaDeProlongar>>;
  propor(ctx: Ctx, orderId: string, pedido: PedidoDeCorreccao): Promise<Resultado<RespostaDeCorrigir>>;
  retirar(ctx: Ctx, correccaoId: string): Promise<Resultado<RespostaDeRetirar>>;
  responder(ctx: Ctx, correccaoId: string, contactId: string, aceite: boolean): Promise<Resultado<RespostaAoCliente>>;
  aoCliente(ctx: Ctx, orderId: string): Promise<Resultado<CorreccaoAoCliente | null>>;
  correccoes(ctx: Ctx, orderId: string): Promise<Resultado<CorreccoesDaEncomenda>>;
  reembolsar(ctx: Ctx, orderId: string, valorMinor: bigint, motivo: MotivoDaCorreccao, visto: bigint): Promise<Resultado<RespostaDoReembolso>>;
  vendas(ctx: Ctx): Promise<Resultado<VendasPorFazer>>;
  ficha(ctx: Ctx, orderId: string): Promise<Resultado<FichaDoCliente>>;
}

/** Quantas horas se dão de uma vez. O tecto a sério são as 72 desde a reserva. */
export const HORAS_MAXIMAS = 72;
/** Quantas linhas leva uma encomenda corrigida. As do `propose-cart`. */
export const LINHAS_MAXIMAS = 20;

export interface DependenciasDaGestao extends MontagemDaGestao {
  readonly comTenant: ComTenant;
  readonly bandeiras?: readonly string[];
  /** Quem abre o nome do cliente (KAM-394). `null` sem a identificação: a ficha vem sem nome. */
  readonly dados: LeitorDosDados | null;
  readonly falhouONome?: () => void;
  readonly agora?: () => Date;
}

const linhasValidas = (linhas: PedidoDeCorreccao["linhas"]): boolean =>
  linhas.length > 0 &&
  linhas.length <= LINHAS_MAXIMAS &&
  new Set(linhas.map((l) => l.sku)).size === linhas.length &&
  linhas.every((l) => l.sku.trim() !== "" && Number.isInteger(l.qty) && l.qty > 0);

const entregaValida = (entrega: PedidoDeCorreccao["entrega"]): boolean => {
  if (entrega === undefined) return true;
  return entrega.modo === "entrega" ? eUuid(entrega.zonaId) : entrega.pontoId === undefined || eUuid(entrega.pontoId);
};

export function operacoesDaGestao(deps: DependenciasDaGestao): OperacoesDaGestao {
  const { comTenant, bandeiras = [], agora = () => new Date() } = deps;
  const correr = async <T>(ctx: Ctx, trabalho: (e: Encomendas) => Promise<T | null>): Promise<ResultadoFinal<T>> => {
    const valor = await comTenant(ctx.tenantId, async (cliente) => {
      const sql = cliente as unknown as ClienteSql;
      const ids = await idsDoRegisto(sql, ctx.tenantId);
      return await trabalho({ ctx, repo: repoBase(sql, ctx.tenantId, ids.merchantId), emitir: sql, bandeiras, agora });
    });
    return valor === null ? erro("NOT_FOUND") : ok(valor);
  };
  /** O `ctx` se é da loja; `null` se quem pede é o Assistente. */
  const daLoja = (ctx: Ctx): Ctx | null => {
    const validado = exigirCtx(ctx);
    return validado.actor.kind === "dono" || validado.actor.kind === "ops" ? validado : null;
  };
  const ler = async <T>(ctx: Ctx, trabalho: (cliente: ClienteSql) => Promise<T>): Promise<Resultado<T>> => {
    const loja = daLoja(ctx);
    if (loja === null) return erro("VALIDATION_ERROR");
    return ok(await comTenant(loja.tenantId, (cliente) => trabalho(cliente as unknown as ClienteSql)));
  };

  return {
    reservas: (ctx) => ler(ctx, (cliente) => reservasActivas(cliente, ctx.tenantId)),
    vendas: (ctx) => ler(ctx, (cliente) => vendasPorFazer(cliente, ctx.tenantId)),

    async libertar(ctx, orderId) {
      const loja = daLoja(ctx);
      if (loja === null || !eUuid(orderId)) return erro("VALIDATION_ERROR");
      return await correr(loja, (e) => libertar(e, orderId.toLowerCase()));
    },

    async prolongar(ctx, orderId, horas, visto) {
      const loja = daLoja(ctx);
      const serve = Number.isInteger(horas) && horas > 0 && horas <= HORAS_MAXIMAS;
      if (loja === null || !eUuid(orderId) || !serve) return erro("VALIDATION_ERROR");
      return await correr(loja, (e) => prolongar(e, orderId.toLowerCase(), horas, visto));
    },

    async propor(ctx, orderId, pedido) {
      const loja = daLoja(ctx);
      const serve = eMotivoDaCorreccao(pedido.motivo) && linhasValidas(pedido.linhas) && entregaValida(pedido.entrega);
      if (loja === null || !eUuid(orderId) || !serve) return erro("VALIDATION_ERROR");
      return await correr(loja, (e) => propor(e, deps, orderId.toLowerCase(), pedido));
    },

    async retirar(ctx, correccaoId) {
      const loja = daLoja(ctx);
      if (loja === null || !eUuid(correccaoId)) return erro("VALIDATION_ERROR");
      return await correr(loja, (e) => retirar(e, correccaoId.toLowerCase()));
    },

    async responder(ctx, correccaoId, contactId, aceite) {
      const validado = exigirCtx(ctx);
      if (validado.actor.kind !== "agente" || !eUuid(correccaoId) || !eUuid(contactId)) return erro("VALIDATION_ERROR");
      return await correr(validado, (e) => responder(e, deps, correccaoId.toLowerCase(), contactId.toLowerCase(), aceite));
    },

    async aoCliente(ctx, orderId) {
      const validado = exigirCtx(ctx);
      if (validado.actor.kind !== "agente" || !eUuid(orderId)) return erro("VALIDATION_ERROR");
      const lida = await correr(validado, async (e) => ({ aberta: await correccaoAoCliente(e, orderId.toLowerCase()) }));
      return lida.tipo === "ok" ? ok(lida.valor.aberta) : lida;
    },

    async correccoes(ctx, orderId) {
      const loja = daLoja(ctx);
      if (loja === null || !eUuid(orderId)) return erro("VALIDATION_ERROR");
      return await correr(loja, async (e) => {
        const linha = await trancar(e, orderId.toLowerCase());
        if (linha === null) return null;
        return {
          correccoes: await correccoesDaEncomenda(e.emitir, loja.tenantId, orderId.toLowerCase()),
          naoCorrige: recusaDeCorrigir(linha),
          maximoMinor: await maximoADevolver(e, linha),
          currency: String(linha["currency"]),
        };
      });
    },

    async reembolsar(ctx, orderId, valorMinor, motivo, visto) {
      const loja = daLoja(ctx);
      const serve = valorMinor > 0n && valorMinor <= BigInt(Number.MAX_SAFE_INTEGER) && eMotivoDaCorreccao(motivo);
      if (loja === null || !eUuid(orderId) || !serve) return erro("VALIDATION_ERROR");
      return await correr(loja, (e) => reembolsar(e, orderId.toLowerCase(), valorMinor, motivo, visto));
    },

    async ficha(ctx, orderId) {
      const loja = daLoja(ctx);
      if (loja === null || !eUuid(orderId)) return erro("VALIDATION_ERROR");
      const lida = await correr(loja, async (e) => {
        const [dela] = await e.repo.noTenant(SQL_CLIENTE_DA_ENCOMENDA, [orderId.toLowerCase()]);
        if (dela === undefined) return null;
        const contactId = String(dela["contact_id"]);
        // Antes de ler: quem abriu a ficha fica escrito, mesmo que a leitura falhe a seguir.
        await auditar(e, "customer.record_view", orderId.toLowerCase());
        return { contactId, ficha: await fichaDoCliente(e.emitir, loja.tenantId, contactId) };
      });
      if (lida.tipo !== "ok") return lida;
      return ok({ nome: await nomeDele(loja.tenantId, lida.valor.contactId, orderId.toLowerCase()), ...lida.valor.ficha });
    },
  };

  /** O nome abre-se à parte, com a ligação da identidade. Sem ele, a ficha serve na mesma. */
  async function nomeDele(tenantId: string, contactId: string, orderId: string): Promise<string | null> {
    if (deps.dados === null) return null;
    try {
      // A linha de auditoria da ficha já ficou escrita e confirmada: esta leitura é a mesma.
      return (await deps.dados.dados(tenantId, contactId, orderId, async () => {}))?.nome ?? null;
    } catch {
      deps.falhouONome?.();
      return null;
    }
  }
}
