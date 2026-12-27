/**
 * A loja liberta ou prolonga uma reserva (KAM-411), na transacção de quem chama.
 *
 * **Libertar é cancelar a encomenda por pagar**: os artigos só voltam à venda se ninguém os puder
 * ainda pagar. O cliente ouve-o, com o caminho para voltar a pedir.
 *
 * **Prolongar dá mais horas, até às 72 desde a reserva** (KAM-398). O prazo gravado na cobrança não se
 * muda: o ledger é do serviço de pagamentos, que lê a `prolongada_ate` antes de a expirar. Só serve a
 * transferência e o numerário; numa referência, quem manda no prazo é o facilitador.
 */

import { SQL_RETIRAR_A_ABERTA, SQL_PROLONGAR } from "./consultas.ts";
import { CAUSA_DA_LOJA, type RespostaDeLibertar, type RespostaDeProlongar } from "./contrato.ts";
import {
  auditar,
  cancelarELibertar,
  fimDaReserva,
  GestaoPorFazer,
  limiteDe,
  prazoDe,
  recusaDeProlongar,
  recusaPorEstado,
  trancar,
} from "./encomenda.ts";
import { EMISSOES, emitir, payloadDePrazoProlongado } from "../orders/eventos.ts";
import type { Encomendas } from "../orders/transition.ts";
import { extendReservation } from "../reservations/reserve.ts";

const HORA_MS = 3_600_000;

/** `null` quando a encomenda não existe nesta loja. */
export async function libertar(e: Encomendas, orderId: string): Promise<RespostaDeLibertar | null> {
  const linha = await trancar(e, orderId);
  if (linha === null) return null;
  const motivo = recusaPorEstado(linha) ?? (limiteDe(linha) === null ? "sem_reserva" : null);
  if (motivo !== null) return { feito: false, motivo };
  await e.repo.noTenant(SQL_RETIRAR_A_ABERTA, [orderId]);
  await cancelarELibertar(e, linha, CAUSA_DA_LOJA);
  await auditar(e, "reservation.release", orderId);
  return { feito: true, numeroPublico: String(linha["numero_publico"]) };
}

/**
 * `visto` é o prazo que a página mostrava. Um pedido repetido por a resposta se ter perdido já não o
 * encontra, e não soma as horas duas vezes. `null` quando a encomenda não existe nesta loja.
 */
export async function prolongar(
  e: Encomendas,
  orderId: string,
  horas: number,
  visto: Date,
): Promise<RespostaDeProlongar | null> {
  const linha = await trancar(e, orderId);
  if (linha === null) return null;
  const motivo = recusaDeProlongar(linha);
  if (motivo !== null) return { feito: false, motivo };
  const [prazo, limite] = [prazoDe(linha), limiteDe(linha)];
  if (prazo === null || limite === null) throw new GestaoPorFazer(orderId, "sem prazo");
  if (prazo.getTime() !== visto.getTime()) return { feito: false, motivo: "mudou" };
  // Conta do prazo que o cliente tem, ou de agora se já passou: a cobrança só expira 15 minutos depois.
  const desde = Math.max(prazo.getTime(), (e.agora?.() ?? new Date()).getTime());
  const ate = new Date(Math.min(desde + horas * HORA_MS, limite.getTime()));
  const [dada] = await e.repo.noTenant(SQL_PROLONGAR, [orderId, ate.toISOString()]);
  if (dada === undefined) throw new GestaoPorFazer(orderId, "ja nao esta por pagar");
  const estendidas = await extendReservation(
    { repo: e.repo, ...(e.agora === undefined ? {} : { agora: e.agora }) },
    orderId,
    fimDaReserva(ate),
  );
  if (estendidas.tipo === "erro") throw new GestaoPorFazer(orderId, estendidas.erro);
  await auditar(e, "reservation.extend", orderId, [ate.toISOString()]);
  await emitir(e.emitir, e.ctx.tenantId, { ...EMISSOES.prazo, orderId, payload: payloadDePrazoProlongado(orderId) });
  return { feito: true, numeroPublico: String(linha["numero_publico"]), ate: ate.toISOString() };
}
