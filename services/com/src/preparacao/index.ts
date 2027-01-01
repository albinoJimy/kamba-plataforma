/**
 * A preparação da encomenda, do lado das operações (KAM-406). A descrição dos ficheiros está
 * no `contrato.ts`.
 *
 * | Operação | Quem |
 * |---|---|
 * | `listar`, `avancar`, `registarFalta`, `fecharFalta`, `marcarDevolvida` | `dono` ou `ops` |
 * | `escolherSaida`, `aoCliente` | `agente`, a pedido do cliente da encomenda |
 *
 * Só com a `COM_PREPARACAO`: sem ela nada disto se monta, e o pagamento não começa nada.
 */

import type { EncomendasComObservacao } from "../clientes/index.ts";
import type { ClienteSql } from "../orders/contrato.ts";
import { type ComTenant, type Ctx, erro, type Erro, eUuid, exigirCtx, ok, type Resultado } from "../port/index.ts";
import type { EstadoDaPreparacao, Preparacao, Recusada, SaidaDaFalta } from "./contrato.ts";
import {
  escolherSaida,
  fecharFalta,
  marcarDevolvida,
  type PedidoDeFalta,
  registarFalta,
  type RespostaDaFalta,
} from "./faltas.ts";
import { avancar, type Contexto, type RespostaDoPasso } from "./passos.ts";
import { juntarObservacoes, type ListaDePreparacoes, listarPreparacoes, type PreparacaoAoCliente, preparacaoAoCliente } from "./vista.ts";

export * from "./contrato.ts";
export * from "./consultas.ts";
export { linhasDe, linhasPedidas, semAsFaltas, valorDe, type PedidoDeFalta, type RespostaDaFalta } from "./faltas.ts";
export { comecar, type RespostaDoPasso } from "./passos.ts";
export {
  comoEntrega,
  ENCOMENDAS_A_PREPARAR_POR_PAGINA,
  type EncomendaAPreparar,
  type ListaDePreparacoes,
  type PreparacaoAoCliente,
} from "./vista.ts";

export type ResultadoDaPreparacao =
  | { readonly tipo: "ok"; readonly valor: RespostaDoPasso }
  /** Outro operador chegou primeiro: o estado que ficou. */
  | { readonly tipo: "conflito"; readonly valor: Preparacao }
  | { readonly tipo: "erro"; readonly erro: Erro };

export interface OperacoesDaPreparacao {
  listar(ctx: Ctx): Promise<Resultado<ListaDePreparacoes>>;
  avancar(ctx: Ctx, orderId: string, para: EstadoDaPreparacao, version: number): Promise<ResultadoDaPreparacao>;
  registarFalta(ctx: Ctx, orderId: string, linhas: readonly PedidoDeFalta[]): Promise<Resultado<RespostaDaFalta>>;
  fecharFalta(ctx: Ctx, faltaId: string): Promise<Resultado<RespostaDaFalta>>;
  marcarDevolvida(ctx: Ctx, orderId: string, valorMinor: bigint): Promise<Resultado<{ readonly feito: true } | Recusada>>;
  escolherSaida(ctx: Ctx, contactId: string, faltaId: string, saida: SaidaDaFalta): Promise<Resultado<RespostaDaFalta>>;
  aoCliente(ctx: Ctx, orderId: string): Promise<Resultado<PreparacaoAoCliente | null>>;
}

/** Quantas linhas uma falta aceita: as de uma encomenda. */
const LINHAS_MAXIMAS = 100;

/**
 * Quanto a lista espera pelas observações. O painel desiste do COM aos 5 s, e sem este prazo uma base de
 * identidade pendurada levava a lista inteira. *Proposta*.
 */
export const ESPERA_DAS_OBSERVACOES_MS = 1_000;

/** O trabalho continua por baixo do prazo, e é ele que devolve a ligação. */
async function comPrazo<T>(trabalho: Promise<T>, ms: number): Promise<T> {
  let relogio: NodeJS.Timeout | undefined;
  const tarde = new Promise<never>((_, recusar) => {
    relogio = setTimeout(() => recusar(new Error("as observações demoraram demais")), ms);
  });
  try {
    return await Promise.race([trabalho, tarde]);
  } finally {
    clearTimeout(relogio);
  }
}

/** Quem sabe de que encomendas há observações do cliente, e a quem se diz que não se conseguiu ler (KAM-637). */
export interface ObservacoesDaPreparacao {
  readonly das: EncomendasComObservacao;
  readonly falhou: (erro: unknown) => void;
}

/** `observacoes` ausente com a identificação do cliente desligada: a loja não as pede, e nada se diz. */
export function operacoesDaPreparacao(
  comTenant: ComTenant,
  observacoes?: ObservacoesDaPreparacao,
  agora: () => Date = () => new Date(),
): OperacoesDaPreparacao {
  const correr = <T>(ctx: Ctx, trabalho: (c: Contexto) => Promise<T>): Promise<T> =>
    comTenant(ctx.tenantId, (cliente) =>
      trabalho({ cliente: cliente as unknown as ClienteSql, tenantId: ctx.tenantId, actor: ctx.actor, agora: agora() }),
    );
  const daLoja = (ctx: Ctx): Ctx | null => {
    const validado = exigirCtx(ctx);
    return validado.actor.kind === "dono" || validado.actor.kind === "ops" ? validado : null;
  };
  const doAgente = (ctx: Ctx): Ctx | null => {
    const validado = exigirCtx(ctx);
    return validado.actor.kind === "agente" ? validado : null;
  };
  return {
    async listar(ctx) {
      const loja = daLoja(ctx);
      if (loja === null) return erro("VALIDATION_ERROR");
      const lista = await correr(loja, (c) => listarPreparacoes(c.cliente, c.tenantId, c.agora));
      if (observacoes === undefined) return ok(juntarObservacoes(lista, new Set()));
      // Fora da transacção de cima: são duas ligações, e uma não espera pela outra com a primeira na mão.
      const lidas = observacoes.das(loja.tenantId, lista.encomendas.map((e) => e.orderId));
      const com = await comPrazo(lidas, ESPERA_DAS_OBSERVACOES_MS).catch((e: unknown) => {
        observacoes.falhou(e);
        return null;
      });
      return ok(juntarObservacoes(lista, com));
    },

    async avancar(ctx, orderId, para, version) {
      const loja = daLoja(ctx);
      if (loja === null || !eUuid(orderId) || !Number.isInteger(version) || version < 0) {
        return { tipo: "erro", erro: "VALIDATION_ERROR" };
      }
      const r = await correr(loja, (c) => avancar(c, orderId.toLowerCase(), para, version));
      if (r.tipo === "desconhecida") return { tipo: "erro", erro: "NOT_FOUND" };
      return r;
    },

    async registarFalta(ctx, orderId, linhas) {
      const loja = daLoja(ctx);
      if (loja === null || !eUuid(orderId) || linhas.length > LINHAS_MAXIMAS) return erro("VALIDATION_ERROR");
      return ok(await correr(loja, (c) => registarFalta(c, orderId.toLowerCase(), linhas)));
    },

    async fecharFalta(ctx, faltaId) {
      const loja = daLoja(ctx);
      if (loja === null || !eUuid(faltaId)) return erro("VALIDATION_ERROR");
      return ok(await correr(loja, (c) => fecharFalta(c, faltaId.toLowerCase())));
    },

    async marcarDevolvida(ctx, orderId, valorMinor) {
      const loja = daLoja(ctx);
      if (loja === null || !eUuid(orderId)) return erro("VALIDATION_ERROR");
      return ok(await correr(loja, (c) => marcarDevolvida(c, orderId.toLowerCase(), valorMinor)));
    },

    async escolherSaida(ctx, contactId, faltaId, saida) {
      const agente = doAgente(ctx);
      if (agente === null || !eUuid(contactId) || !eUuid(faltaId)) return erro("VALIDATION_ERROR");
      return ok(await correr(agente, (c) => escolherSaida(c, contactId.toLowerCase(), faltaId.toLowerCase(), saida)));
    },

    async aoCliente(ctx, orderId) {
      const agente = doAgente(ctx);
      if (agente === null || !eUuid(orderId)) return erro("NOT_FOUND");
      return ok(
        await correr(agente, ({ cliente, tenantId, agora: quando }) => {
          // O mesmo cliente nas duas formas que a leitura do ponto pede. O tenant é sempre o `$1`.
          const repo = {
            noTenant: async (sql: string, valores: readonly unknown[] = []) =>
              (await cliente.query(sql, [tenantId, ...valores])).rows,
          };
          return preparacaoAoCliente({ repo, emitir: cliente }, tenantId, orderId.toLowerCase(), quando);
        }),
      );
    },
  };
}
