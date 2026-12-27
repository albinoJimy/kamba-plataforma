/** A encomenda em que a loja mexe (KAM-411): trancada, e com a razão por que já não se lhe mexe. */

import { PROVIDER_MANUAL, SQL_TRANCAR_COBRANCA_DA_ENCOMENDA } from "@kamba/core-ts/pagamentos";

import type { OrderState } from "../orders/contrato.ts";
import { transition, type Encomendas } from "../orders/transition.ts";
import { ACTOR_AUDITADO } from "../produtos/contrato.ts";
import { SEPARADOR } from "../produtos/auditoria.ts";
import { FOLGA_MS, TTL_MAXIMO_MS } from "../reservations/contrato.ts";
import { releaseReservation } from "../reservations/reserve.ts";
import { SQL_AUDITAR_GESTAO, SQL_ENCOMENDA_A_GERIR } from "./consultas.ts";
import type { RecusaDeProlongar, RecusaPorEstado } from "./contrato.ts";

export type Linha = Readonly<Record<string, unknown>>;

/** Levanta para desfazer a transacção: ou se faz tudo, ou nada. */
export class GestaoPorFazer extends Error {
  constructor(orderId: string, porque: string) {
    super(`a encomenda ${orderId} ficou como estava (${porque})`);
    this.name = "GestaoPorFazer";
  }
}

const MINUTO_MS = 60_000;

export const instante = (valor: unknown): Date | null =>
  (valor ?? null) === null ? null : valor instanceof Date ? valor : new Date(String(valor));

/**
 * A primeira tranca é a da cobrança, a mesma da emissão, da mudança de meio e do cancelamento: sem
 * ela, uma cobrança que estivesse a nascer ficava por pagar numa encomenda já cancelada.
 */
export async function trancar(e: Encomendas, orderId: string): Promise<Linha | null> {
  await e.emitir.query(SQL_TRANCAR_COBRANCA_DA_ENCOMENDA, [orderId]);
  return (await e.repo.noTenant(SQL_ENCOMENDA_A_GERIR, [orderId]))[0] ?? null;
}

const PAGAS: readonly string[] = ["paga", "em_entrega", "entrega_falhada", "entregue", "em_disputa"];

/**
 * Porque a loja já não liberta, não prolonga nem corrige esta encomenda. `null` se ainda o pode fazer.
 * As recusas são as do cancelamento (KAM-399): com dinheiro a caminho, ou já com o estafeta, não.
 */
export function recusaPorEstado(l: Linha): RecusaPorEstado | null {
  const estado = String(l["estado"]);
  if (PAGAS.includes(estado)) return "ja_paga";
  if (estado === "pendente_confirmacao" || l["cobranca_estado"] === "pendente_confirmacao") return "em_verificacao";
  if (estado !== "criada" && estado !== "aguarda_pagamento") return "ja_fechada";
  if (l["entrega_estado"] === "em_transito" || l["entrega_estado"] === "entregue") return "em_entrega";
  return l["cobranca_com_recebido"] === true ? "com_recebido" : null;
}

/** Porque não se propõe outra versão: as razões de cima, e a encomenda que a loja ainda não aceitou (KAM-432). */
export function recusaDeCorrigir(l: Linha): RecusaPorEstado | "por_aceitar" | null {
  return recusaPorEstado(l) ?? (l["confirmacao_dono"] === "pendente" ? "por_aceitar" : null);
}

/** O mais tarde que se pode dar: 72 h desde que os artigos ficaram reservados (KAM-398). */
export function limiteDe(l: Linha): Date | null {
  const desde = instante(l["reservada_at"]);
  return desde === null ? null : new Date(desde.getTime() + TTL_MAXIMO_MS);
}

/**
 * Até quando se pode pagar agora: o prazo da cobrança, ou o que a loja já deu a mais. O que deu não
 * passa para uma referência: se o cliente mudar para lá, quem manda no prazo é o facilitador.
 */
export function prazoDe(l: Linha): Date | null {
  const dela = instante(l["valid_until"]);
  const dado = l["cobranca_provider"] === PROVIDER_MANUAL ? instante(l["prolongada_ate"]) : null;
  if (dela === null) return null;
  return dado !== null && dado > dela ? dado : dela;
}

export function recusaDeProlongar(l: Linha): RecusaDeProlongar | null {
  const recusa = recusaPorEstado(l);
  if (recusa !== null) return recusa;
  const limite = limiteDe(l);
  if (limite === null) return "sem_reserva";
  const prazo = prazoDe(l);
  if (l["estado"] !== "aguarda_pagamento" || l["cobranca_estado"] !== "emitida" || prazo === null) return "sem_cobranca";
  if (l["cobranca_provider"] !== PROVIDER_MANUAL) return "por_referencia";
  return limite.getTime() - prazo.getTime() < MINUTO_MS ? "no_limite" : null;
}

/** O fim da reserva de quem paga até `ate`: a folga é a de sempre. */
export const fimDaReserva = (ate: Date): string => new Date(ate.getTime() + FOLGA_MS).toISOString();

/** Cancela a encomenda por pagar e devolve o stock. A cobrança anula-a o serviço de pagamentos, ao ler o evento. */
export async function cancelarELibertar(e: Encomendas, l: Linha, causa: string): Promise<void> {
  const orderId = String(l["id"]);
  const t = await transition(e, {
    orderId,
    para: "cancelada" satisfies OrderState,
    expectedVersion: Number(l["version"]),
    causa: { causa },
  });
  if (t.tipo !== "ok") throw new GestaoPorFazer(orderId, t.tipo === "erro" ? t.erro : t.tipo);
  const libertadas = await releaseReservation(
    { repo: e.repo, ...(e.agora === undefined ? {} : { agora: e.agora }) },
    orderId,
    "cancelada",
  );
  if (libertadas.tipo === "erro") throw new GestaoPorFazer(orderId, libertadas.erro);
}

export type AccaoDaGestao = "reservation.release" | "reservation.extend" | "order.correct" | "customer.record_view" | "order.owner_decide";

/** Quem fez o quê, na mesma transacção. O resumo leva os `detalhes`, e a linha só o `order_id`. */
export async function auditar(
  e: Pick<Encomendas, "ctx" | "emitir">,
  accao: AccaoDaGestao,
  orderId: string,
  detalhes: readonly string[] = [],
): Promise<void> {
  await e.emitir.query(SQL_AUDITAR_GESTAO, [
    e.ctx.tenantId,
    ACTOR_AUDITADO[e.ctx.actor.kind],
    e.ctx.actor.id,
    accao,
    "orders_mirror",
    orderId,
    [accao, orderId, ...detalhes].join(SEPARADOR),
  ]);
}
