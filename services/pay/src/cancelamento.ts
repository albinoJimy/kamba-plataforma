/**
 * A cobrança fecha com a encomenda (KAM-297, KAM-399 e KAM-555).
 *
 * ```text
 * order.cancelled  anula a cobrança: a referência deixa de se poder pagar e o ledger grava
 *                  `cobranca_cancelada`. Também a manual e o numerário, que não têm referência
 * order.paid       anula a que ainda se pode pagar. Quase nunca há: a encomenda paga-se pela
 *                  última cobrança. Há quando o cliente mudou de meio e pagou a referência
 *                  antiga, e a do meio novo cobrava-lhe a mesma encomenda outra vez
 * order.expired    o `03` §12: «cancela referência». Não escreve no ledger: a cobrança já
 *                  expirou, ou expira pela volta do KAM-289
 * ```
 *
 * ## Uma falha do facilitador não bloqueia a encomenda, e repete-se
 *
 * O evento chega **depois** de o COM ter cancelado ou expirado a encomenda, na
 * transacção dele: o que acontece aqui já não a pode bloquear. Uma falha
 * levanta, o consumo reverte, e o BullMQ entrega o evento outra
 * vez, até à DLQ, onde fica visível para repetir à mão. Enquanto não se
 * cancela, a referência continua pagável até ao `end_datetime`, que o
 * facilitador aplica; um pagamento que chegue entretanto confirma, e o COM abre o
 * reembolso de uma encomenda já cancelada (`orders/late_payment.ts`).
 *
 * ## A cobrança a meio da emissão
 *
 * Uma cobrança `iniciada` tem número mas pode ainda não ter o `PUT`, e a emissão
 * retoma-o sempre (`emissao.ts`). Cancelar agora era apagar uma referência que
 * o `PUT` seguinte tornava pagável outra vez. Por isso levanta, e a repetição
 * encontra-a `emitida` e cancela-a. Acontece quando o cliente cancela nos segundos a seguir
 * a confirmar.
 *
 * ## A de que a loja já recebeu uma parte
 *
 * Não se anula: o ledger tem dinheiro dela (KAM-403). O COM não deixa o cliente cancelar uma
 * destas; se a parte entrou entretanto, alerta-se, e ao expirar o COM devolve o que se recebeu.
 * O mesmo se a encomenda se pagou pela referência antiga e a loja já tinha recebido parte da nova.
 */

import { validarPayload } from "@kamba/core-ts/eventos";
import * as pagamentos from "@kamba/core-ts/pagamentos";

import { type DependenciasDaAnulacao, anularCobranca } from "./anulacao.ts";
import type { DependenciasDaEmissao } from "./emissao.ts";
import { ReferenciasDaEncomenda } from "./emissao.ts";
import { SQL_COBRANCA_COM_RECEBIDO, SQL_COBRANCA_DA_ENCOMENDA, SQL_SEGREDOS_DA_CONTA } from "./sql.ts";
import type { Sql } from "./worker.ts";

/** A encomenda ficou paga: o que ainda estiver por pagar dela anula-se (KAM-555). */
export const EVENTO_DE_PAGA = "order.paid";

/** Os eventos que fecham a cobrança que ainda se pode pagar. */
export const EVENTOS_DO_CANCELAMENTO = ["order.cancelled", "order.expired", EVENTO_DE_PAGA] as const;

export type ResultadoDoCancelamento =
  | { readonly tipo: "cancelada"; readonly chargeId: string }
  | {
      readonly tipo: "nada";
      /** Porque não há referência pagável a cancelar. */
      readonly motivo: "sem_cobranca" | "sem_referencia" | "nao_pagavel" | "vencida" | "com_recebido";
    };

/** O cliente cancelou, e a loja já tinha recebido uma parte: alguém tem de olhar. */
export const ALERTA_CANCELADA_COM_RECEBIDO = "pay_cancelada_com_parte_recebida";

/** A encomenda pagou-se por outra cobrança, e a loja já tinha recebido uma parte desta (KAM-555). */
export const ALERTA_PAGA_COM_RECEBIDO = "pay_paga_com_parte_recebida_noutra";

export type DependenciasDoFecho = DependenciasDaAnulacao & Pick<DependenciasDaEmissao, "agora">;

/** A cobrança ainda a meio da emissão: a repetição do evento cancela-a. */
export class CobrancaAMeio extends Error {
  constructor(chargeId: string) {
    super(`a cobranca ${chargeId} ainda esta a meio da emissao: o evento repete-se`);
    this.name = "CobrancaAMeio";
  }
}

/** Anula a cobrança por pagar de uma encomenda que se cancelou ou já se pagou, com ou sem referência. */
export async function anularCobrancaDaEncomenda(
  bd: Sql,
  tenantId: string,
  orderId: string,
  deps: DependenciasDoFecho,
  alertaComRecebido: string = ALERTA_CANCELADA_COM_RECEBIDO,
): Promise<ResultadoDoCancelamento> {
  const cobranca = (await bd.query(SQL_COBRANCA_DA_ENCOMENDA, [orderId])).rows[0];
  if (cobranca === undefined) return { tipo: "nada", motivo: "sem_cobranca" };
  const chargeId = String(cobranca.id);
  const estado = String(cobranca.estado);
  if (estado === "iniciada") throw new CobrancaAMeio(chargeId);
  if (estado !== "emitida") return { tipo: "nada", motivo: "nao_pagavel" };
  if ((await bd.query(SQL_COBRANCA_COM_RECEBIDO, [chargeId])).rows[0]?.ha === true) {
    deps.alertar(alertaComRecebido);
    return { tipo: "nada", motivo: "com_recebido" };
  }
  if (_vencida(cobranca, deps)) return { tipo: "nada", motivo: "vencida" };
  await anularCobranca(deps, tenantId, orderId, cobranca);
  return { tipo: "cancelada", chargeId };
}

/** Depois do `end_datetime` o facilitador já recusa o pagamento, e a expiração trata da cobrança. */
function _vencida(cobranca: Readonly<Record<string, unknown>>, deps: Pick<DependenciasDaEmissao, "agora">): boolean {
  return new Date(cobranca.valid_until as string | Date).getTime() <= (deps.agora ?? Date.now)();
}

/**
 * Cancela a referência pagável da encomenda. `bd` é a ligação do consumo, com o
 * contexto do tenant já posto pelo `consumir`; as leituras do adaptador correm
 * nas transacções próprias do `ReferenciasDaEncomenda`.
 */
export async function cancelarReferenciaDaEncomenda(
  bd: Sql,
  tenantId: string,
  orderId: string,
  deps: Pick<DependenciasDaEmissao, "transaccao" | "adaptador" | "agora">,
): Promise<ResultadoDoCancelamento> {
  const cobranca = (await bd.query(SQL_COBRANCA_DA_ENCOMENDA, [orderId])).rows[0];
  if (cobranca === undefined) return { tipo: "nada", motivo: "sem_cobranca" };
  const chargeId = String(cobranca.id);
  if (cobranca.referencia === null || cobranca.referencia === undefined) {
    return { tipo: "nada", motivo: "sem_referencia" };
  }
  const estado = String(cobranca.estado);
  if (estado === "iniciada") throw new CobrancaAMeio(chargeId);
  if (estado !== "emitida") return { tipo: "nada", motivo: "nao_pagavel" };
  if (_vencida(cobranca, deps)) return { tipo: "nada", motivo: "vencida" };
  const accountId = String(cobranca.account_id);
  const ref = (await bd.query(SQL_SEGREDOS_DA_CONTA, [accountId])).rows[0]?.credenciais_ref;
  if (typeof ref !== "string") throw new Error("a conta da cobranca nao tem credenciais_ref");
  const conta: pagamentos.proxypay.ContaProxyPay = { segredos: { accountId, credenciaisRef: ref }, entidade: "" };
  const adaptador = deps.adaptador(conta, new ReferenciasDaEncomenda(deps.transaccao, tenantId, orderId));
  if (adaptador.cancelCharge === undefined) throw new Error("o adaptador nao cancela referencias");
  await adaptador.cancelCharge({
    providerId: adaptador.id,
    providerChargeId: chargeId,
    referencia: String(cobranca.referencia),
  });
  return { tipo: "cancelada", chargeId };
}

/** O que o consumo dá deste evento: só o que o cancelamento lê. */
export type FechoDaEncomenda = {
  readonly tipo: string;
  readonly versao: number;
  readonly tenant_id: string;
  readonly payload: Readonly<Record<string, unknown>>;
};

/**
 * O `order.cancelled`, o `order.paid` ou o `order.expired`, validados contra o contrato, e a
 * cobrança da encomenda fechada. Um tipo que não é um destes é
 * configuração errada, e levanta.
 */
export async function consumirFechoDaEncomenda(
  bd: Sql,
  envelope: FechoDaEncomenda,
  deps: DependenciasDoFecho,
): Promise<ResultadoDoCancelamento> {
  if (!(EVENTOS_DO_CANCELAMENTO as readonly string[]).includes(envelope.tipo)) {
    throw new Error(`o cancelamento da referencia nao consome ${envelope.tipo}`);
  }
  validarPayload(envelope.tipo, envelope.versao, envelope.payload);
  const orderId = String(envelope.payload.order_id);
  if (envelope.tipo === "order.expired") return cancelarReferenciaDaEncomenda(bd, envelope.tenant_id, orderId, deps);
  const alerta = envelope.tipo === EVENTO_DE_PAGA ? ALERTA_PAGA_COM_RECEBIDO : ALERTA_CANCELADA_COM_RECEBIDO;
  return anularCobrancaDaEncomenda(bd, envelope.tenant_id, orderId, deps, alerta);
}
