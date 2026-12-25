/**
 * Começar e avançar uma preparação (KAM-406).
 *
 * ```text
 * comecar(c, orderId, causa, eventoId)   nada -> em_preparacao; já começada, não muda nada
 * avancar(c, orderId, para, version)     os passos da loja, com CAS pela `version`
 * ```
 *
 * Correm na transacção de quem chama: o passo, o registo dele (o *trigger* da base) e o
 * evento entram juntos ou não entram. A tranca é sempre a mesma: a encomenda primeiro, a
 * preparação depois. É por isso que «pronta» e o pagamento ao mesmo tempo não se cruzam.
 */

import { ENCOMENDAS_CONFERENCIA, ENCOMENDAS_PRAZO, lerDefinicoes } from "@kamba/core-ts/definicoes";

import type { ClienteSql } from "../orders/contrato.ts";
import { EMISSOES, emitir, payloadDePreparacao } from "../orders/eventos.ts";
import type { Actor } from "../port/index.ts";
import {
  SQL_AVANCAR,
  SQL_COMECAR,
  SQL_FALTAS_DA_ENCOMENDA,
  SQL_TRANCAR_ENCOMENDA,
  SQL_TRANCAR_PREPARACAO,
} from "./consultas.ts";
import {
  type CausaDaPreparacao,
  type EstadoDaPreparacao,
  type Preparacao,
  type Recusada,
  recusada,
} from "./contrato.ts";

export interface Contexto {
  readonly cliente: ClienteSql;
  readonly tenantId: string;
  readonly actor: Actor;
  readonly agora: Date;
}

type Linha = Readonly<Record<string, unknown>>;

export type RespostaDoPasso = { readonly feito: true; readonly preparacao: Preparacao } | Recusada;

/** O passo, ou `conflito` com a preparação relida: outro operador chegou primeiro. */
export type ResultadoDoPasso =
  | { readonly tipo: "ok"; readonly valor: RespostaDoPasso }
  | { readonly tipo: "conflito"; readonly valor: Preparacao }
  | { readonly tipo: "desconhecida" };

const HORA_MS = 3_600_000;

export async function lerLinha(c: Contexto, sql: string, parametros: readonly unknown[]): Promise<Linha | null> {
  const { rows } = await c.cliente.query(sql, [c.tenantId, ...parametros]);
  return rows[0] ?? null;
}

function comoPreparacao(linha: Linha): Preparacao {
  const prazo = linha["prazo_at"];
  return {
    orderId: String(linha["order_id"]),
    estado: String(linha["estado"]) as EstadoDaPreparacao,
    version: Number(linha["version"]),
    prazoAt: prazo instanceof Date ? prazo.toISOString() : String(prazo),
  };
}

export async function trancarPreparacao(c: Contexto, orderId: string): Promise<Preparacao | null> {
  const linha = await lerLinha(c, SQL_TRANCAR_PREPARACAO, [orderId]);
  return linha === null ? null : comoPreparacao(linha);
}

async function avisar(c: Contexto, p: Preparacao, causa: CausaDaPreparacao): Promise<void> {
  await emitir(c.cliente, c.tenantId, {
    ...EMISSOES.preparacao,
    orderId: p.orderId,
    payload: payloadDePreparacao(p.orderId, p.estado, causa),
  });
}

/**
 * Começa a preparação, ou devolve `null` se já tinha começado: um pagamento repetido, ou o
 * pagamento de uma encomenda em numerário que já está pronta, deixam-na onde estava.
 *
 * Quem chama já tem a encomenda trancada, e sabe que ela se prepara.
 */
export async function comecar(
  c: Contexto,
  orderId: string,
  causa: CausaDaPreparacao,
  eventoId: string | null,
): Promise<Preparacao | null> {
  const [prazo] = await lerDefinicoes(c.cliente, c.tenantId, [ENCOMENDAS_PRAZO]);
  const horas = Number(prazo?.valor ?? ENCOMENDAS_PRAZO.omissao);
  const linha = await lerLinha(c, SQL_COMECAR, [
    orderId,
    new Date(c.agora.getTime() + horas * HORA_MS),
    causa,
    eventoId,
    c.actor.kind,
    c.actor.id,
  ]);
  if (linha === null) return null;
  const preparacao = comoPreparacao(linha);
  await avisar(c, preparacao, causa);
  return preparacao;
}

/** Um passo da loja. `version` é a que o operador viu; `0` para começar. */
export async function avancar(
  c: Contexto,
  orderId: string,
  para: EstadoDaPreparacao,
  version: number,
): Promise<ResultadoDoPasso> {
  const encomenda = await lerLinha(c, SQL_TRANCAR_ENCOMENDA, [orderId]);
  if (encomenda === null) return { tipo: "desconhecida" };
  const antes = await trancarPreparacao(c, orderId);
  if ((antes?.version ?? 0) !== version) {
    return antes === null ? feito(recusada("sem_preparacao")) : { tipo: "conflito", valor: antes };
  }
  if (encomenda["prepara"] !== true) return feito(recusada("encomenda_nao_prepara"));
  if (antes === null) {
    if (para !== "em_preparacao") return feito(recusada("sem_preparacao"));
    const nova = await comecar(c, orderId, "loja", null);
    if (nova !== null) return feito({ feito: true, preparacao: nova });
    // Outro operador começou-a entre a leitura e a escrita: a linha dele já se vê.
    const outra = await trancarPreparacao(c, orderId);
    return outra === null ? feito(recusada("sem_preparacao")) : { tipo: "conflito", valor: outra };
  }
  const motivo = await recusaDoPasso(c, antes, para);
  if (motivo !== null) return feito(motivo);
  const linha = await lerLinha(c, SQL_AVANCAR, [orderId, version, para, c.actor.kind, c.actor.id]);
  if (linha === null) return { tipo: "conflito", valor: antes };
  const depois = comoPreparacao(linha);
  await avisar(c, depois, "loja");
  return feito({ feito: true, preparacao: depois });
}

const feito = (valor: RespostaDoPasso): ResultadoDoPasso => ({ tipo: "ok", valor });

/** Porque o passo não se dá, ou `null`. A base recusa os mesmos, salvo a conferência. */
async function recusaDoPasso(c: Contexto, antes: Preparacao, para: EstadoDaPreparacao): Promise<Recusada | null> {
  if (antes.estado === "pronta" || para === "em_preparacao" || para === antes.estado) return recusada("passo_errado");
  if (para !== "pronta") return null;
  const { rows } = await c.cliente.query(SQL_FALTAS_DA_ENCOMENDA, [c.tenantId, antes.orderId]);
  if (rows.some((f) => f["resolucao"] !== "seguir_sem_ele")) return recusada("artigo_em_falta");
  if (antes.estado === "em_conferencia") return null;
  const [conferencia] = await lerDefinicoes(c.cliente, c.tenantId, [ENCOMENDAS_CONFERENCIA]);
  return conferencia?.valor === false ? null : recusada("conferencia_em_falta");
}
