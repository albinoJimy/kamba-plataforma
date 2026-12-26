/**
 * O painel do dia (KAM-410): as contagens e a fila do que espera pela loja.
 *
 *     consultas.ts   o SQL
 *     accao.ts       o passo seguinte de cada encomenda
 *     index.ts       a operação, só para o `dono` e o `ops`
 *
 * Só lê. Cada passo continua na rota dele: a preparação e a entrega na `/internal/transition` (KAM-406), e o
 * pagamento nas funções da base, pelo AGR (KAM-318). Só com a `COM_PAINEL_DO_DIA`.
 */

import { ENCOMENDAS_CONFERENCIA, lerDefinicoes } from "@kamba/core-ts/definicoes";

import type { ClienteSql } from "../orders/contrato.ts";
import { type ComTenant, type Ctx, erro, exigirCtx, ok, type Resultado } from "../port/index.ts";
import { comoEntrega, type EncomendaAPreparar, type EstadoDaPreparacao } from "../preparacao/index.ts";
import { type AccaoDoDia, accaoSeguinte } from "./accao.ts";
import { SQL_CONTAGENS_DO_DIA, SQL_FILA_DO_DIA } from "./consultas.ts";

export { ACCOES_DO_DIA, accaoSeguinte, type AccaoDoDia, type PontoDaEncomenda } from "./accao.ts";
export { SQL_CONTAGENS_DO_DIA, SQL_FILA_DO_DIA } from "./consultas.ts";

/** A flag, no `com` e no `onboarding-web`. Só `1` a liga. */
export const BANDEIRA_DO_PAINEL_DO_DIA = "COM_PAINEL_DO_DIA";

/** Quantas encomendas a fila mostra. *Proposta*. */
export const ENCOMENDAS_NA_FILA = 100;
/** Quantos dias uma paga por começar, ou uma pronta que não saiu, fica na fila. *Proposta*, os mesmos do KAM-406. */
export const DIAS_NA_FILA = 14;

/** Luanda é UTC+1, sem hora de Verão (§2). */
const DESVIO_DE_LUANDA_MS = 3_600_000;
const DIA_MS = 86_400_000;

/** A meia-noite de Luanda do dia em que `agora` calha, em UTC. */
export function inicioDoDiaDeLuanda(agora: Date): Date {
  return new Date(Math.floor((agora.getTime() + DESVIO_DE_LUANDA_MS) / DIA_MS) * DIA_MS - DESVIO_DE_LUANDA_MS);
}

export interface EncomendaDoDia {
  readonly orderId: string;
  readonly numeroPublico: string;
  readonly estado: string;
  readonly totalMinor: bigint;
  readonly criadoAt: string;
  readonly entregaModo: string;
  readonly meioPagamento: string | null;
  /** O cliente disse que pagou, e o pagamento ainda não está confirmado. */
  readonly aConfirmar: boolean;
  /** O que a loja já confirmou de um pagamento por fechar (KAM-510). `null` se nada. */
  readonly recebidoMinor: bigint | null;
  /** `null` enquanto a preparação não começou, ou com ela desligada. */
  readonly preparacao: { readonly estado: EstadoDaPreparacao; readonly version: number; readonly atrasada: boolean } | null;
  /** A versão da encomenda, que o reembolso de uma entrega falhada pede. */
  readonly version: number;
  /** `null` enquanto não saiu nem se levantou, ou com a entrega desligada (KAM-408). */
  readonly entrega: EncomendaAPreparar["entrega"];
  readonly prepara: boolean;
  readonly cancelamentoPedido: boolean;
  readonly accao: AccaoDoDia;
  /** Um colega tem a conversa deste cliente (`platform.estado_da_venda`, KAM-416). */
  readonly comUmColega: boolean;
}

export interface PainelDoDia {
  /** O dia de Luanda das contagens, `AAAA-MM-DD`. */
  readonly dia: string;
  readonly contagens: {
    readonly encomendas: number;
    readonly pagas: number;
    readonly porPagar: number;
    /** `null` com a preparação desligada. */
    readonly emPreparacao: number | null;
  };
  readonly fila: readonly EncomendaDoDia[];
  readonly haMais: boolean;
}

export interface OperacoesDoDia {
  ler(ctx: Ctx): Promise<Resultado<PainelDoDia>>;
}

function comoEncomenda(l: Readonly<Record<string, unknown>>, conferencia: boolean, comPreparacao: boolean, agora: Date): EncomendaDoDia {
  const estado = String(l["estado"]);
  const preparacao = comPreparacao ? ((l["preparacao"] ?? null) as EstadoDaPreparacao | null) : null;
  const meioPagamento = (l["meio_pagamento"] ?? null) as string | null;
  const faltaAlguem = (l["falta_alguem"] ?? null) as "exige_segunda" | "retem" | null;
  const aConfirmar = l["a_confirmar"] === true;
  const entrega = comoEntrega(l, agora);
  const prepara = comPreparacao && l["prepara"] === true;
  const cancelamentoPedido = (l["cancelamento_pedido"] ?? null) !== null;
  return {
    orderId: String(l["id"]),
    numeroPublico: String(l["numero_publico"]),
    estado,
    totalMinor: BigInt(String(l["total_minor"])),
    criadoAt: (l["criado_at"] as Date).toISOString(),
    entregaModo: String(l["entrega_modo"]),
    meioPagamento,
    aConfirmar,
    recebidoMinor: BigInt(String(l["recebido_minor"] ?? 0)) || null,
    preparacao:
      preparacao === null
        ? null
        : {
            estado: preparacao,
            version: Number(l["preparacao_version"]),
            atrasada: preparacao !== "pronta" && (l["prazo_at"] as Date).getTime() < agora.getTime(),
          },
    version: Number(l["version"]),
    entrega,
    prepara,
    cancelamentoPedido,
    accao: accaoSeguinte({
      aConfirmar,
      faltaAlguem,
      paradas: l["paradas"] === true,
      paga: estado !== "aguarda_pagamento" && estado !== "pendente_confirmacao",
      meioPagamento,
      prepara,
      preparacao,
      comFalta: l["com_falta"] === true,
      conferencia,
      entrega: entrega?.estado ?? null,
      cancelamentoPedido,
    }),
    comUmColega: l["com_um_colega"] === true,
  };
}

export function operacoesDoDia(
  comTenant: ComTenant,
  comPreparacao: boolean,
  comEntrega: boolean,
  agora: () => Date = () => new Date(),
): OperacoesDoDia {
  return {
    async ler(ctx) {
      const { tenantId, actor } = exigirCtx(ctx);
      if (actor.kind !== "dono" && actor.kind !== "ops") return erro("VALIDATION_ERROR");
      const quando = agora();
      const inicio = inicioDoDiaDeLuanda(quando);
      return ok(
        await comTenant(tenantId, async (c) => {
          const cliente = c as unknown as ClienteSql;
          const { rows: contagens } = await cliente.query(SQL_CONTAGENS_DO_DIA, [tenantId, inicio, inicio]);
          const { rows } = await cliente.query(SQL_FILA_DO_DIA, [tenantId, comPreparacao, DIAS_NA_FILA, ENCOMENDAS_NA_FILA + 1, comEntrega]);
          const [conferencia] = await lerDefinicoes(cliente, tenantId, [ENCOMENDAS_CONFERENCIA]);
          const n = contagens[0] ?? {};
          return {
            dia: new Date(inicio.getTime() + DESVIO_DE_LUANDA_MS).toISOString().slice(0, 10),
            contagens: {
              encomendas: Number(n["encomendas"]),
              pagas: Number(n["pagas"]),
              porPagar: Number(n["por_pagar"]),
              emPreparacao: comPreparacao ? Number(n["em_preparacao"]) : null,
            },
            fila: rows
              .slice(0, ENCOMENDAS_NA_FILA)
              .map((l) => comoEncomenda(l, conferencia?.valor !== false, comPreparacao, quando))
              // Da mais antiga para a mais nova, só depois de cortar: ver o `SQL_FILA_DO_DIA`.
              .sort((a, b) => (a.criadoAt < b.criadoAt ? -1 : a.criadoAt > b.criadoAt ? 1 : 0)),
            haMais: rows.length > ENCOMENDAS_NA_FILA,
          };
        }),
      );
    },
  };
}
