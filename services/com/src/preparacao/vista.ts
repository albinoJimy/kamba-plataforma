/**
 * O que se lê da preparação (KAM-406): a página da loja e a conversa com o cliente.
 *
 * O estado da encomenda e o da preparação vão sempre os dois, e nenhum se deduz do outro.
 */

import { ENCOMENDAS_CONFERENCIA, ENCOMENDAS_PRAZO, lerDefinicoes } from "@kamba/core-ts/definicoes";

import type { LeituraDaTaxa } from "../entregas/taxa.ts";
import { pontoDaEncomenda, type PontoEscolhido } from "../levantamento/escolha.ts";
import { contactoNecessario } from "../orders/contacto.ts";
import type { ClienteSql } from "../orders/contrato.ts";
import { SQL_LISTAR_PREPARACOES, SQL_PREPARACAO_DA_CONVERSA } from "./consultas.ts";
import type { EstadoDaEntrega, MotivoDaFalha, OpcaoDeEntrega, PeriodoDaEntrega } from "../saida/contrato.ts";
import type { EstadoDaPreparacao, LinhaEmFalta, SaidaDaFalta } from "./contrato.ts";
import { faltasDaEncomenda, linhasDe, saidasActivas, saidasDaFalta, semAsFaltas, valorDe } from "./faltas.ts";

/** Quantas encomendas a página mostra. As primeiras a não caber são as prontas mais antigas. *Proposta*. */
export const ENCOMENDAS_A_PREPARAR_POR_PAGINA = 100;
/** Uma paga por começar há mais dias do que estes já não é trabalho por fazer. *Proposta*. */
export const DIAS_POR_COMECAR = 14;
/** Quantos dias fica à vista uma que a loja preparava e que deixou de se preparar. *Proposta*. */
export const DIAS_DA_PARADA = 3;

/** Quando é que a loja pode ler a observação do cliente: a regra é a do contacto (KAM-206, KAM-401). */
export type Observacao = "ver" | "ao_comecar" | "depois";

export interface EncomendaAPreparar {
  readonly orderId: string;
  readonly numeroPublico: string;
  /** O estado da encomenda, que diz se está paga. */
  readonly estado: string;
  readonly version: number;
  readonly meioPagamento: string | null;
  readonly entregaModo: string;
  readonly criadoAt: string;
  /** O que a loja tem de preparar: a encomenda, menos o que o cliente aceitou não levar. */
  readonly linhas: readonly LinhaEmFalta[];
  /** O que faltou, e o cliente aceitou não levar. */
  readonly semEle: readonly LinhaEmFalta[];
  /** De que ponto de stock sai cada artigo repartido (KAM-391). Vazio sem nenhum. */
  readonly saiDe: readonly { readonly ponto: string; readonly sku: string; readonly qty: number }[];
  /** `null` enquanto a preparação não começou. */
  readonly preparacao: {
    readonly estado: EstadoDaPreparacao;
    readonly version: number;
    readonly prazoAt: string;
    /** Passou o prazo da loja sem ficar pronta. */
    readonly atrasada: boolean;
  } | null;
  /** `null` enquanto não saiu nem se levantou (KAM-408). */
  readonly entrega: {
    readonly estado: EstadoDaEntrega;
    readonly version: number;
    readonly saiuAt: string | null;
    readonly prazoAt: string | null;
    /** Passou o prazo da loja sem se dizer se chegou. */
    readonly atrasada: boolean;
    readonly falhas: number;
    readonly motivo: MotivoDaFalha | null;
    /** O dia que o cliente escolheu depois de uma falha. */
    readonly novoDia: OpcaoDeEntrega | null;
  } | null;
  /** `false` quando já não se prepara: há uma diferença por devolver, ou parou a meio. */
  readonly prepara: boolean;
  /** Há um aviso que o cliente ainda não recebeu (KAM-475): a loja pode telefonar-lhe. */
  readonly clientePorAvisar: boolean;
  /**
   * O cliente deixou uma observação (KAM-637): `ver` quando a loja já pode ver o contacto dele,
   * `ao_comecar` e `depois` quando só o vê depois de começar a preparar ou de paga, e `por_ler` quando
   * não se conseguiu saber. O texto não vem aqui.
   */
  readonly observacao: Observacao | "por_ler" | null;
  /** O cliente pediu para a cancelar, e a loja ainda não respondeu (KAM-399). */
  readonly cancelamentoPedido: boolean;
  readonly falta: {
    readonly id: string;
    readonly pedeReembolso: boolean;
    readonly linhas: readonly LinhaEmFalta[];
    readonly valorMinor: bigint;
    /** O que o cliente pode escolher na conversa. Vazio, ela passa a uma pessoa da loja (KAM-633). */
    readonly saidas: readonly SaidaDaFalta[];
  } | null;
  /** O valor dos artigos que faltaram numa encomenda paga que seguiu sem eles. */
  readonly porDevolverMinor: bigint;
  /** O que a loja já disse ter devolvido: quem aceita depois o reembolso inteiro tem de o descontar. */
  readonly devolvidoMinor: bigint;
}

export interface ListaDePreparacoes {
  readonly encomendas: readonly EncomendaAPreparar[];
  /** Há mais encomendas do que as que se mostram. */
  readonly haMais: boolean;
  readonly conferencia: boolean;
  readonly prazoHoras: number;
  /** As saídas que a loja activou para um artigo em falta. Só valem numa encomenda paga (KAM-633). */
  readonly saidasActivas: readonly SaidaDaFalta[];
}

const instante = (valor: unknown): string => (valor instanceof Date ? valor.toISOString() : String(valor));
const instanteOuNulo = (valor: unknown): string | null => ((valor ?? null) === null ? null : instante(valor));
const textoOuNulo = (valor: unknown): string | null => ((valor ?? null) === null ? null : String(valor));

/** A linha com as `colunasDaEntrega`. `null` enquanto não saiu nem se levantou. */
export function comoEntrega(l: Readonly<Record<string, unknown>>, agora: Date): EncomendaAPreparar["entrega"] {
  const estado = textoOuNulo(l["entrega_estado"]) as EstadoDaEntrega | null;
  if (estado === null) return null;
  const prazoAt = instanteOuNulo(l["entrega_prazo_at"]);
  const dia = textoOuNulo(l["nova_data"]);
  return {
    estado,
    version: Number(l["entrega_version"]),
    saiuAt: instanteOuNulo(l["saiu_at"]),
    prazoAt,
    atrasada: estado === "em_transito" && prazoAt !== null && Date.parse(prazoAt) < agora.getTime(),
    falhas: Number(l["falhas"]),
    motivo: textoOuNulo(l["motivo_falha"]) as MotivoDaFalha | null,
    novoDia: dia === null ? null : { dia, periodo: String(l["novo_periodo"]) as PeriodoDaEntrega },
  };
}

function saidasDe(bruto: unknown): EncomendaAPreparar["saiDe"] {
  const lidas = (typeof bruto === "string" ? JSON.parse(bruto) : (bruto ?? [])) as readonly Readonly<Record<string, unknown>>[];
  return lidas.map((s) => ({ ponto: String(s["ponto"]), sku: String(s["sku"]), qty: Number(s["qty"]) }));
}

function comoEncomenda(
  l: Readonly<Record<string, unknown>>,
  agora: Date,
  saidas: readonly SaidaDaFalta[],
): Omit<EncomendaAPreparar, "observacao"> {
  const estado = textoOuNulo(l["estado"]) as EstadoDaPreparacao | null;
  const prazoAt = instante(l["prazo_at"]);
  const linhasEmFalta = linhasDe(l["linhas_em_falta"]);
  const aceites = (l["sem_ele"] ?? []) as string | readonly unknown[];
  const semEle = ((typeof aceites === "string" ? JSON.parse(aceites) : aceites) as unknown[]).flatMap(linhasDe);
  return {
    orderId: String(l["id"]),
    numeroPublico: String(l["numero_publico"]),
    estado: String(l["estado_da_encomenda"]),
    version: Number(l["version_da_encomenda"]),
    meioPagamento: textoOuNulo(l["meio_pagamento"]),
    entregaModo: String(l["entrega_modo"]),
    criadoAt: instante(l["criado_at"]),
    linhas: semAsFaltas(linhasDe(l["lines_snapshot"]), semEle),
    semEle,
    saiDe: saidasDe(l["sai_de"]),
    preparacao:
      estado === null
        ? null
        : {
            estado,
            version: Number(l["version"]),
            prazoAt,
            atrasada: estado !== "pronta" && l["prepara"] === true && Date.parse(prazoAt) < agora.getTime(),
          },
    entrega: comoEntrega(l, agora),
    prepara: l["prepara"] === true,
    clientePorAvisar: l["cliente_por_avisar"] === true,
    cancelamentoPedido: (l["cancelamento_pedido"] ?? null) !== null,
    falta:
      (l["falta_id"] ?? null) === null
        ? null
        : {
            id: String(l["falta_id"]),
            pedeReembolso: l["resolucao"] === "pedir_reembolso",
            linhas: linhasEmFalta,
            valorMinor: valorDe(linhasEmFalta),
            saidas,
          },
    porDevolverMinor: BigInt(String(l["diferenca"])),
    devolvidoMinor: BigInt(String(l["devolvido"])),
  };
}

/** A lista como a base a dá: falta-lhe dizer de que encomendas há observações, que se lê noutra ligação. */
export type ListaSemObservacoes = Omit<ListaDePreparacoes, "encomendas"> & {
  readonly encomendas: readonly (Omit<EncomendaAPreparar, "observacao"> & { readonly quandoSeLe: Observacao })[];
};

function quandoSeLe(l: Readonly<Record<string, unknown>>): Observacao {
  const antesDePaga = l["contacto_antes_de_paga"] === true ? { contactoAntesDePaga: true as const } : {};
  if (contactoNecessario({ estado: String(l["estado_da_encomenda"]), ...antesDePaga })) return "ver";
  return l["meio_pagamento"] === "numerario_entrega" && (l["estado"] ?? null) === null ? "ao_comecar" : "depois";
}

/** Junta as observações. `null` em `com`: não se conseguiu saber, e diz-se. */
export function juntarObservacoes(lista: ListaSemObservacoes, com: ReadonlySet<string> | null): ListaDePreparacoes {
  return {
    ...lista,
    encomendas: lista.encomendas.map(({ quandoSeLe, ...e }) => ({
      ...e,
      observacao: com === null ? "por_ler" : com.has(e.orderId) ? quandoSeLe : null,
    })),
  };
}

export async function listarPreparacoes(cliente: ClienteSql, tenantId: string, agora: Date): Promise<ListaSemObservacoes> {
  const { rows } = await cliente.query(SQL_LISTAR_PREPARACOES, [
    tenantId,
    ENCOMENDAS_A_PREPARAR_POR_PAGINA + 1,
    DIAS_POR_COMECAR,
    DIAS_DA_PARADA,
  ]);
  const [conferencia, prazo] = await lerDefinicoes(cliente, tenantId, [ENCOMENDAS_CONFERENCIA, ENCOMENDAS_PRAZO]);
  const activas = await saidasActivas(cliente, tenantId);
  const encomendas: ListaSemObservacoes["encomendas"][number][] = [];
  for (const l of rows.slice(0, ENCOMENDAS_A_PREPARAR_POR_PAGINA)) {
    // shortcut: até duas idas à base por falta à espera de resposta, revê-se se uma loja passar das 20 abertas.
    const aberta = (l["falta_id"] ?? null) !== null && (l["resolucao"] ?? null) === null;
    const id = String(l["id"]);
    const saidas = aberta ? await saidasDaFalta(cliente, tenantId, id, l, await faltasDaEncomenda(cliente, tenantId, id), activas) : [];
    encomendas.push({
      ...comoEncomenda(l, agora, saidas),
      quandoSeLe: quandoSeLe(l),
    });
  }
  return {
    encomendas,
    haMais: rows.length > ENCOMENDAS_A_PREPARAR_POR_PAGINA,
    conferencia: conferencia?.valor !== false,
    prazoHoras: Number(prazo?.valor ?? ENCOMENDAS_PRAZO.omissao),
    saidasActivas: activas,
  };
}

/** O que a conversa com o cliente precisa de saber da preparação. */
export interface PreparacaoAoCliente {
  readonly estado: EstadoDaPreparacao;
  readonly entregaModo: string;
  /** Onde se levanta. `null` numa entrega, ou numa encomenda sem ponto. */
  readonly ponto: PontoEscolhido | null;
  /** O artigo em falta que prende a encomenda: por responder, ou com o reembolso já pedido. */
  readonly falta: {
    readonly id: string;
    readonly pedeReembolso: boolean;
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
  const aberta = faltas.find((f) => !f.aceite);
  return {
    estado: String(linha["estado"]) as EstadoDaPreparacao,
    entregaModo: String(linha["entrega_modo"]),
    ponto: await pontoDaEncomenda(l, linha, agora),
    falta:
      aberta === undefined
        ? null
        : {
            id: aberta.id,
            pedeReembolso: aberta.resolucao !== null,
            linhas: aberta.linhas,
            saidas: aberta.resolucao === null ? await saidasDaFalta(l.emitir, tenantId, orderId, linha, faltas) : [],
          },
  };
}
