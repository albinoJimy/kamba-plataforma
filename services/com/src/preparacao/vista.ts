/**
 * O que se lê da preparação (KAM-406): a página da loja e a conversa com o cliente.
 *
 * O estado da encomenda e o da preparação vão sempre os dois, e nenhum se deduz do outro.
 */

import { ENCOMENDAS_CONFERENCIA, ENCOMENDAS_PRAZO, lerDefinicoes } from "@kamba/core-ts/definicoes";

import type { LeituraDaTaxa } from "../entregas/taxa.ts";
import { pontoDaEncomenda, type PontoEscolhido } from "../levantamento/escolha.ts";
import type { ClienteSql } from "../orders/contrato.ts";
import { SQL_LISTAR_PREPARACOES, SQL_PREPARACAO_DA_CONVERSA } from "./consultas.ts";
import type { EstadoDaPreparacao, LinhaEmFalta, SaidaDaFalta } from "./contrato.ts";
import { faltasDaEncomenda, linhasDe, saidasDaFalta, valorDe } from "./faltas.ts";

/** Quantas encomendas a página mostra. As que não cabem são as prontas, que ficam no fim. *Proposta*. */
export const ENCOMENDAS_A_PREPARAR_POR_PAGINA = 100;

export interface EncomendaAPreparar {
  readonly orderId: string;
  readonly numeroPublico: string;
  /** O estado da encomenda, que diz se está paga. */
  readonly estado: string;
  readonly version: number;
  readonly meioPagamento: string | null;
  readonly entregaModo: string;
  readonly criadoAt: string;
  readonly linhas: readonly LinhaEmFalta[];
  /** `null` enquanto a preparação não começou. */
  readonly preparacao: {
    readonly estado: EstadoDaPreparacao;
    readonly version: number;
    readonly prazoAt: string;
    /** Passou o prazo da loja sem ficar pronta. */
    readonly atrasada: boolean;
  } | null;
  /** `false` quando só está na lista por haver uma diferença por devolver. */
  readonly prepara: boolean;
  readonly falta: {
    readonly id: string;
    readonly pedeReembolso: boolean;
    readonly linhas: readonly LinhaEmFalta[];
    readonly valorMinor: bigint;
  } | null;
  /** O valor dos artigos que faltaram numa encomenda paga que seguiu sem eles. */
  readonly porDevolverMinor: bigint;
}

export interface ListaDePreparacoes {
  readonly encomendas: readonly EncomendaAPreparar[];
  /** Há mais encomendas do que as que se mostram. */
  readonly haMais: boolean;
  readonly conferencia: boolean;
  readonly prazoHoras: number;
}

const instante = (valor: unknown): string => (valor instanceof Date ? valor.toISOString() : String(valor));
const textoOuNulo = (valor: unknown): string | null => ((valor ?? null) === null ? null : String(valor));

function comoEncomenda(l: Readonly<Record<string, unknown>>, agora: Date): EncomendaAPreparar {
  const estado = textoOuNulo(l["estado"]) as EstadoDaPreparacao | null;
  const prazoAt = instante(l["prazo_at"]);
  const linhasEmFalta = linhasDe(l["linhas_em_falta"]);
  return {
    orderId: String(l["id"]),
    numeroPublico: String(l["numero_publico"]),
    estado: String(l["estado_da_encomenda"]),
    version: Number(l["version_da_encomenda"]),
    meioPagamento: textoOuNulo(l["meio_pagamento"]),
    entregaModo: String(l["entrega_modo"]),
    criadoAt: instante(l["criado_at"]),
    linhas: linhasDe(l["lines_snapshot"]),
    preparacao:
      estado === null
        ? null
        : {
            estado,
            version: Number(l["version"]),
            prazoAt,
            atrasada: estado !== "pronta" && l["prepara"] === true && Date.parse(prazoAt) < agora.getTime(),
          },
    prepara: l["prepara"] === true,
    falta:
      (l["falta_id"] ?? null) === null
        ? null
        : {
            id: String(l["falta_id"]),
            pedeReembolso: l["resolucao"] === "pedir_reembolso",
            linhas: linhasEmFalta,
            valorMinor: valorDe(linhasEmFalta),
          },
    porDevolverMinor: BigInt(String(l["diferenca"])),
  };
}

export async function listarPreparacoes(cliente: ClienteSql, tenantId: string, agora: Date): Promise<ListaDePreparacoes> {
  const { rows } = await cliente.query(SQL_LISTAR_PREPARACOES, [tenantId, ENCOMENDAS_A_PREPARAR_POR_PAGINA + 1]);
  const [conferencia, prazo] = await lerDefinicoes(cliente, tenantId, [ENCOMENDAS_CONFERENCIA, ENCOMENDAS_PRAZO]);
  return {
    encomendas: rows.slice(0, ENCOMENDAS_A_PREPARAR_POR_PAGINA).map((l) => comoEncomenda(l, agora)),
    haMais: rows.length > ENCOMENDAS_A_PREPARAR_POR_PAGINA,
    conferencia: conferencia?.valor !== false,
    prazoHoras: Number(prazo?.valor ?? ENCOMENDAS_PRAZO.omissao),
  };
}

/** O que a conversa com o cliente precisa de saber da preparação. */
export interface PreparacaoAoCliente {
  readonly estado: EstadoDaPreparacao;
  readonly entregaModo: string;
  /** Onde se levanta. `null` numa entrega, ou numa encomenda sem ponto. */
  readonly ponto: PontoEscolhido | null;
  /** O artigo em falta sem resposta, com o que se pode escolher. */
  readonly falta: {
    readonly id: string;
    readonly linhas: readonly LinhaEmFalta[];
    readonly saidas: readonly SaidaDaFalta[];
  } | null;
}

/** `null` se a preparação não começou. */
export async function preparacaoAoCliente(
  l: LeituraDaTaxa & { readonly emitir: ClienteSql },
  tenantId: string,
  orderId: string,
  agora: Date,
): Promise<PreparacaoAoCliente | null> {
  const [linha] = await l.repo.noTenant(SQL_PREPARACAO_DA_CONVERSA, [orderId]);
  if (linha === undefined) return null;
  const faltas = await faltasDaEncomenda(l.emitir, tenantId, orderId);
  const aberta = faltas.find((f) => f.resolucao === null);
  return {
    estado: String(linha["estado"]) as EstadoDaPreparacao,
    entregaModo: String(linha["entrega_modo"]),
    ponto: await pontoDaEncomenda(l, linha, agora),
    falta:
      aberta === undefined
        ? null
        : { id: aberta.id, linhas: aberta.linhas, saidas: await saidasDaFalta(l.emitir, tenantId, linha, faltas) },
  };
}
