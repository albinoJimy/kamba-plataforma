/**
 * As devoluções e o extracto do banco, do lado do dono (KAM-404).
 *
 *     extracto.ts   a leitura do CSV, sem base
 *     casos.ts      os casos de devolução e a decisão do dono
 *     entradas.ts   as entradas do extracto e a encomenda de cada uma
 *
 * Só o `dono`, e só com a `COM_REEMBOLSOS_DO_DONO` ligada. O caso abre-o e fecha-o o
 * consumidor do PAY (`../payments/reembolsos.ts`).
 */

import { type ComTenant, type Ctx, erro, eUuid, exigirCtx, ok, type Resultado } from "../port/index.ts";
import type { ClienteSql } from "../orders/contrato.ts";
import { eNumeroPublico } from "../orders/index.ts";
import {
  type CasoDeDevolucao,
  devolverTudo,
  EncomendaMudouError,
  listarCasos,
  listarNaoRecebidas,
  type NaoRecebida,
  type PedidoDeResolucao,
  resolucaoAceite,
  resolverCaso,
  type RespostaDaResolucao,
  type RespostaDeDevolverTudo,
} from "./casos.ts";
import {
  associarEntrada,
  gravarEntradas,
  type ListaDeEntradas,
  listarEntradas,
  ordemSeguinte,
  type PedidoDeAssociacao,
  type RespostaDaAssociacao,
} from "./entradas.ts";
import { hojeEmLuanda, lerEntrada, lerExtracto, type RecusaDaEntrada, type RecusaDoExtracto } from "./extracto.ts";

export {
  CASOS_POR_PAGINA,
  DESFECHOS_DO_DONO,
  MOTIVOS_DA_FALHA,
  MOTIVOS_DE_EXCEDENTE,
  MOTIVOS_SEM_TRANSICAO,
  SQL_CASO,
  SQL_CASOS_DA_LOJA,
  SQL_DECIDIR,
  SQL_NAO_RECEBIDAS,
  type CasoDeDevolucao,
  type DesfechoDoDono,
  type MotivoDaFalha,
  type PedidoDeResolucao,
  type RespostaDaResolucao,
} from "./casos.ts";
export {
  DESTINOS_DA_ENTRADA,
  ENTRADAS_POR_PAGINA,
  SQL_ASSOCIAR,
  SQL_ASSOCIAR_PELO_NUMERO,
  SQL_CASO_DO_PEDIDO,
  SQL_CASO_SEM_ENTRADA,
  SQL_CONTAR_POR_ASSOCIAR,
  SQL_ENCOMENDA_PELO_NUMERO,
  SQL_ENTRADA,
  SQL_ENTRADA_QUE_PAGOU,
  SQL_ENTRADAS_POR_ASSOCIAR,
  SQL_ENTRADAS_TRATADAS,
  SQL_GRAVAR_ENTRADAS,
  SQL_ORDEM_SEGUINTE,
  SQL_PEDIDO_POR_ABRIR,
  SQL_TRANCAR_ENTRADA,
  type DestinoDaEntrada,
  type EntradaDoBanco,
  type ListaDeEntradas,
  type PedidoDeAssociacao,
  type RespostaDaAssociacao,
} from "./entradas.ts";
export {
  BYTES_MAXIMOS_DO_EXTRACTO,
  COLUNAS_DO_EXTRACTO,
  hojeEmLuanda,
  lerEntrada,
  lerExtracto,
  LINHAS_MAXIMAS_DO_EXTRACTO,
  MODELO_DO_EXTRACTO,
  RECUSAS_DA_ENTRADA,
  RECUSAS_DO_EXTRACTO,
  referenciaServe,
  type LeituraDoExtracto,
  type RecusaDaEntrada,
  type RecusaDoExtracto,
} from "./extracto.ts";

/**
 * Um ficheiro, ou uma transferência escrita à mão. `outra`: o dono sabe que já há uma igual, e
 * diz que esta é outra.
 *
 * shortcut: num segundo ficheiro, uma linha igual a uma já carregada conta como a mesma, porque
 * o extracto do mês traz as da semana. Se for outra, escreve-se à mão; rever quando houver
 * exportações reais com um número de movimento.
 */
export type PedidoDeExtracto =
  | { readonly conteudo: Uint8Array }
  | { readonly data: string; readonly valorKz: string; readonly referencia: string; readonly outra: boolean };

export type RespostaDoExtracto =
  | { readonly aceite: false; readonly motivo: RecusaDoExtracto; readonly coluna: string | null }
  | {
      readonly aceite: true;
      readonly novas: number;
      /** As que já lá estavam, de um extracto anterior. */
      readonly repetidas: number;
      readonly associadas: number;
      readonly recusadas: readonly { readonly numero: number; readonly motivo: RecusaDaEntrada }[];
    };

export interface OperacoesDasDevolucoes {
  listarCasos(ctx: Ctx): Promise<
    Resultado<{ readonly casos: readonly CasoDeDevolucao[]; readonly prazoDias: number; readonly naoRecebidas: readonly NaoRecebida[] }>
  >;
  /** Devolver o valor inteiro de uma encomenda que o cliente diz que não recebeu (KAM-676). */
  devolverTudo(ctx: Ctx, orderId: string): Promise<Resultado<RespostaDeDevolverTudo>>;
  resolver(ctx: Ctx, pedido: PedidoDeResolucao): Promise<Resultado<RespostaDaResolucao>>;
  listarEntradas(ctx: Ctx): Promise<Resultado<ListaDeEntradas>>;
  carregar(ctx: Ctx, pedido: PedidoDeExtracto): Promise<Resultado<RespostaDoExtracto>>;
  associar(ctx: Ctx, pedido: PedidoDeAssociacao): Promise<Resultado<RespostaDaAssociacao>>;
}

export interface DependenciasDasDevolucoes {
  readonly comTenant: ComTenant;
  /** As bandeiras do grafo de estados, as mesmas do `transition`. */
  readonly bandeiras?: readonly string[];
  readonly agora?: () => Date;
}

/** A restrição da base que uma escrita violou, se foi uma. */
function restricaoDe(excepcao: unknown): string | null {
  const nome = (excepcao as { constraint?: unknown } | null)?.constraint;
  return typeof nome === "string" ? nome : null;
}

/** Duas escritas ao mesmo tempo deram a mesma encomenda ou o mesmo caso: a segunda volta já o vê. */
async function repetirNaCorrida<T>(correr: () => Promise<T>): Promise<T> {
  try {
    return await correr();
  } catch (excepcao) {
    const restricao = restricaoDe(excepcao);
    if (restricao !== "bank_entries_pagamento_uq" && restricao !== "bank_entries_pedido_uq") throw excepcao;
    return await correr();
  }
}

export function operacoesDasDevolucoes(deps: DependenciasDasDevolucoes): OperacoesDasDevolucoes {
  const { bandeiras = [], agora = () => new Date() } = deps;
  // O cliente do `ComTenant` é o do `pg`, que traz a `rowCount` que o módulo das encomendas pede.
  const comTenant = <T>(tenantId: string, trabalho: (cliente: ClienteSql) => Promise<T>): Promise<T> =>
    deps.comTenant(tenantId, (cliente) => trabalho(cliente as unknown as ClienteSql));
  const doDono = (ctx: Ctx): Ctx | null => {
    const validado = exigirCtx(ctx);
    return validado.actor.kind === "dono" ? validado : null;
  };
  return {
    async listarCasos(ctx) {
      const dono = doDono(ctx);
      if (dono === null) return erro("VALIDATION_ERROR");
      return ok(await comTenant(dono.tenantId, async (cliente) => ({
        ...(await listarCasos(cliente, dono.tenantId, agora())),
        naoRecebidas: await listarNaoRecebidas(cliente, dono.tenantId),
      })));
    },

    async devolverTudo(ctx, orderId) {
      const dono = doDono(ctx);
      if (dono === null || !eUuid(orderId)) return erro("VALIDATION_ERROR");
      try {
        const r = await comTenant(dono.tenantId, (cliente) => devolverTudo(cliente, dono, orderId, bandeiras));
        return r === null ? erro("NOT_FOUND") : ok(r);
      } catch (excepcao) {
        if (excepcao instanceof EncomendaMudouError) return ok({ feito: false, motivo: "encomenda_mudou" });
        throw excepcao;
      }
    },

    async resolver(ctx, pedido) {
      const dono = doDono(ctx);
      if (dono === null || !resolucaoAceite(pedido)) return erro("VALIDATION_ERROR");
      try {
        return ok(
          await comTenant(dono.tenantId, (cliente) => resolverCaso(cliente, dono, pedido, agora(), bandeiras)),
        );
      } catch (excepcao) {
        if (excepcao instanceof EncomendaMudouError) return ok({ feito: false, motivo: "encomenda_mudou" });
        throw excepcao;
      }
    },

    async listarEntradas(ctx) {
      const dono = doDono(ctx);
      if (dono === null) return erro("VALIDATION_ERROR");
      return ok(await comTenant(dono.tenantId, (cliente) => listarEntradas(cliente, dono.tenantId)));
    },

    async carregar(ctx, pedido) {
      const dono = doDono(ctx);
      if (dono === null) return erro("VALIDATION_ERROR");
      const hoje = hojeEmLuanda(agora());
      const leitura = "conteudo" in pedido ? lerExtracto(pedido.conteudo, hoje) : umaEscrita(pedido, hoje);
      if (leitura.tipo === "recusado") {
        return ok({ aceite: false, motivo: leitura.motivo, coluna: leitura.coluna ?? null });
      }
      const { entradas, recusadas } = leitura;
      const origem = "conteudo" in pedido ? "extracto" : "escrita";
      const gravadas =
        entradas.length === 0
          ? { novas: 0, associadas: 0 }
          : await repetirNaCorrida(() =>
              comTenant(dono.tenantId, async (cliente) => {
                if ("conteudo" in pedido || !pedido.outra) return await gravarEntradas(cliente, dono, entradas, origem);
                const [a] = entradas;
                const ordem = await ordemSeguinte(cliente, dono.tenantId, a!);
                return await gravarEntradas(cliente, dono, [{ ...a!, ordem }], origem);
              }),
            );
      return ok({ aceite: true, ...gravadas, repetidas: entradas.length - gravadas.novas, recusadas });
    },

    async associar(ctx, pedido) {
      const dono = doDono(ctx);
      const comNumero = pedido.destino === "pagamento" || pedido.destino === "excedente";
      if (
        dono === null ||
        !eUuid(pedido.entradaId) ||
        !Number.isInteger(pedido.versao) ||
        pedido.versao < 1 ||
        comNumero !== (pedido.numeroPublico !== null) ||
        (pedido.mesmoDinheiro !== null && !comNumero) ||
        (pedido.numeroPublico !== null && !eNumeroPublico(pedido.numeroPublico))
      ) {
        return erro("VALIDATION_ERROR");
      }
      return ok(
        await repetirNaCorrida(() => comTenant(dono.tenantId, (cliente) => associarEntrada(cliente, dono, pedido))),
      );
    },
  };
}

function umaEscrita(pedido: { data: string; valorKz: string; referencia: string }, hoje: string) {
  const lida = lerEntrada(pedido.data.trim(), pedido.valorKz.trim(), pedido.referencia.trim(), hoje);
  return typeof lida === "string"
    ? ({ tipo: "lido", entradas: [], recusadas: [{ numero: 1, motivo: lida }] } as const)
    : ({ tipo: "lido", entradas: [{ ...lida, ordem: 1 }], recusadas: [] } as const);
}
