/**
 * Uma entrega que falhou, e o novo dia (KAM-408).
 *
 * A loja declara as partes do dia em que volta a tentar. Oferecem-se os três dias seguintes em que
 * ela abre, e o cliente escolhe uma vez por falha. Sem partes declaradas, à segunda falha, com uma
 * morada que não se achou ou se o cliente não quis receber, não há opções: a conversa vai para um
 * colega.
 */

import { ENTREGAS_MANHA, ENTREGAS_NOITE, ENTREGAS_TARDE, lerDefinicoes } from "@kamba/core-ts/definicoes";

import { diaSeguinte, dataDeLuanda, fechadoEm } from "../levantamento/horario.ts";
import { comoPonto, SQL_PONTOS_ACTIVOS } from "../levantamento/pontos.ts";
import { AINDA_SE_PERGUNTA } from "../orders/consultas.ts";
import type { ClienteSql } from "../orders/contrato.ts";
import type { Encomendas } from "../orders/transition.ts";
import { SQL_ENCOMENDA_A_ENTREGAR, SQL_ENTREGA_DA_CONVERSA, SQL_REAGENDAR_ENTREGA, SQL_TRANCAR_ENCOMENDA, SQL_TRANCAR_ENTREGA } from "./consultas.ts";
import {
  type EstadoDaEntrega,
  FALHAS_ATE_AO_COLEGA,
  type MotivoDaFalha,
  type OpcaoDeEntrega,
  type PeriodoDaEntrega,
  type RespostaDoReagendamento,
} from "./contrato.ts";

type Linha = Readonly<Record<string, unknown>>;

/** Com três partes por dia, são até nove: a lista do WhatsApp leva dez, com «Outra altura». *Proposta*. */
export const DIAS_A_OFERECER = 3;
/** Até onde se procura um dia aberto. *Proposta*. */
const DIAS_A_PROCURAR = 14;

const DEFINICAO_DO_PERIODO = [
  ["manha", ENTREGAS_MANHA],
  ["tarde", ENTREGAS_TARDE],
  ["noite", ENTREGAS_NOITE],
] as const;

const escolhaDe = (l: Linha): OpcaoDeEntrega | null =>
  (l["nova_data"] ?? null) === null
    ? null
    : { dia: String(l["nova_data"]), periodo: String(l["novo_periodo"]) as PeriodoDaEntrega };

/** Os estados de uma encomenda que ainda pode voltar a sair. */
const AINDA_SAI: readonly string[] = ["aguarda_pagamento", "pendente_confirmacao", "paga", "entrega_falhada"];

/**
 * Voltar lá noutro dia não resolve nenhum dos dois: quem não quis receber, e uma morada que a loja
 * não achou e que ninguém corrigiu.
 */
const SO_COM_O_COLEGA: readonly string[] = ["cliente_recusou", "morada_nao_encontrada"];

const reagendaSe = (entrega: Linha, estadoDaEncomenda: unknown): boolean =>
  entrega["estado"] === "falhada" &&
  Number(entrega["falhas"]) < FALHAS_ATE_AO_COLEGA &&
  !SO_COM_O_COLEGA.includes(String(entrega["motivo_falha"])) &&
  AINDA_SAI.includes(String(estadoDaEncomenda));

/**
 * Os dias e as partes do dia que se oferecem, a partir de amanhã. Um dia em que todos os pontos da
 * loja estão fechados não entra, seja pelo horário da semana ou por um dia marcado (KAM-474); uma
 * loja sem pontos entrega todos os dias.
 */
export async function opcoesDaLoja(cliente: ClienteSql, tenantId: string, agora: Date): Promise<readonly OpcaoDeEntrega[]> {
  const lidas = await lerDefinicoes(cliente, tenantId, DEFINICAO_DO_PERIODO.map(([, d]) => d));
  const periodos = DEFINICAO_DO_PERIODO.filter((_, i) => lidas[i]?.valor === true).map(([p]) => p);
  if (periodos.length === 0) return [];
  const pontos = (await cliente.query(SQL_PONTOS_ACTIVOS, [tenantId])).rows.map(comoPonto);
  const dias: string[] = [];
  let dia = dataDeLuanda(agora);
  for (let n = 0; n < DIAS_A_PROCURAR && dias.length < DIAS_A_OFERECER; n += 1) {
    dia = diaSeguinte(dia);
    if (pontos.length === 0 || !pontos.every((p) => fechadoEm(p, dia))) dias.push(dia);
  }
  return dias.flatMap((d) => periodos.map((periodo) => ({ dia: d, periodo })));
}

/** O que a conversa com o cliente precisa de saber da entrega. */
export interface EntregaAoCliente {
  readonly estado: EstadoDaEntrega;
  readonly version: number;
  readonly entregaModo: string;
  readonly motivo: MotivoDaFalha | null;
  /** O dia que o cliente já escolheu depois da última falha. */
  readonly escolha: OpcaoDeEntrega | null;
  /** O que ele pode escolher. Vazio, fala um colega. */
  readonly opcoes: readonly OpcaoDeEntrega[];
  /** O que ele respondeu a «Recebeu?» (KAM-675); `null` por responder. Sem o campo, não se pergunta. */
  readonly recebeu?: boolean | null;
}

/**
 * `null` se a encomenda ainda não saiu nem se levantou, ou se falhou e já não volta a sair: numa
 * cancelada ou em reembolso não há outra entrega a prometer, nem nada a combinar com um colega.
 */
export async function entregaAoCliente(
  cliente: ClienteSql,
  tenantId: string,
  orderId: string,
  agora: Date,
  pergunta = false,
): Promise<EntregaAoCliente | null> {
  const [linha] = (await cliente.query(SQL_ENTREGA_DA_CONVERSA, [tenantId, orderId])).rows;
  if (linha === undefined) return null;
  if (linha["estado"] === "falhada" && !AINDA_SAI.includes(String(linha["estado_da_encomenda"]))) return null;
  const escolha = escolhaDe(linha);
  return {
    estado: String(linha["estado"]) as EstadoDaEntrega,
    version: Number(linha["version"]),
    entregaModo: String(linha["entrega_modo"]),
    motivo: (linha["motivo_falha"] ?? null) as MotivoDaFalha | null,
    escolha,
    opcoes:
      escolha === null && reagendaSe(linha, linha["estado_da_encomenda"])
        ? await opcoesDaLoja(cliente, tenantId, agora)
        : [],
    ...(pergunta && linha["estado"] === "entregue" && AINDA_SE_PERGUNTA.some((e) => e === linha["estado_da_encomenda"])
      ? { recebeu: (linha["recebeu"] ?? null) as boolean | null } : {}),
  };
}

/** A escolha do cliente. `null` quando a encomenda não existe, não é dele, ou ainda não saiu. */
export async function reagendar(
  e: Encomendas,
  orderId: string,
  contactId: string,
  { dia, periodo }: OpcaoDeEntrega,
): Promise<RespostaDoReagendamento | null> {
  await e.repo.noTenant(SQL_TRANCAR_ENCOMENDA, [orderId]);
  const [o] = await e.repo.noTenant(SQL_ENCOMENDA_A_ENTREGAR, [orderId]);
  if (o === undefined || String(o["contact_id"]).toLowerCase() !== contactId) return null;
  const [antes] = await e.repo.noTenant(SQL_TRANCAR_ENTREGA, [orderId]);
  if (antes === undefined) return null;
  const numeroPublico = String(o["numero_publico"]);
  if (!reagendaSe(antes, o["estado"])) return { numeroPublico, feito: false, motivo: "ja_nao_se_reagenda" };
  const ja = escolhaDe(antes);
  if (ja !== null) {
    return ja.dia === dia && ja.periodo === periodo
      ? { numeroPublico, feito: true, escolha: ja }
      : { numeroPublico, feito: false, motivo: "ja_reagendada", escolha: ja };
  }
  const opcoes = await opcoesDaLoja(e.emitir, e.ctx.tenantId, (e.agora ?? (() => new Date()))());
  if (!opcoes.some((opcao) => opcao.dia === dia && opcao.periodo === periodo)) {
    return { numeroPublico, feito: false, motivo: "periodo_indisponivel" };
  }
  const { kind, id } = e.ctx.actor;
  await e.repo.noTenant(SQL_REAGENDAR_ENTREGA, [orderId, Number(antes["version"]), dia, periodo, kind, id]);
  return { numeroPublico, feito: true, escolha: { dia, periodo } };
}
