/**
 * A referência pagável cancela-se com a encomenda (KAM-297, proposta do
 * KAM-289 aceite pela coordenação).
 *
 * ```text
 * order.cancelled  o COM cancelou a encomenda: o `03` §12 lista o PAY como
 *                  consumidor, e esta é a acção que lhe dá
 * order.expired    o `03` §12: «cancela referência»
 * ```
 *
 * Nos dois casos a acção é a mesma: se a cobrança da encomenda ainda se pode
 * pagar (`emitida`, antes do `valid_until`), o `cancelCharge` do adaptador pede
 * ao facilitador `DELETE /references/{id}`. **Não escreve na base**: o *ledger*
 * não tem facto de cancelamento (o ticket não traz esquema), e a cobrança fica
 * `emitida` até a expiração do KAM-289 a passar a `expirada` depois do prazo,
 * com a volta da fila antes, como a qualquer outra.
 *
 * ## Uma falha do facilitador não bloqueia a encomenda, e repete-se
 *
 * O evento chega **depois** de o COM ter cancelado ou expirado a encomenda, na
 * transacção dele: o que acontece aqui já não a pode bloquear. Uma falha do
 * `cancelCharge` levanta, o consumo reverte, e o BullMQ entrega o evento outra
 * vez, até à DLQ, onde fica visível para repetir à mão. Enquanto não se
 * cancela, a referência continua pagável até ao `end_datetime`, que o
 * facilitador aplica; um pagamento que chegue entretanto é o `tardio` do
 * KAM-289, e confirma.
 *
 * ## A cobrança a meio da emissão
 *
 * Uma cobrança `iniciada` tem número mas pode ainda não ter o `PUT`, e a emissão
 * retoma-o sempre (`emissao.ts`). Cancelar agora era apagar uma referência que
 * o `PUT` seguinte tornava pagável outra vez. Por isso levanta, e a repetição
 * encontra-a `emitida` e cancela-a. Hoje não acontece: a barreira do KAM-289
 * impede o COM de cancelar por prazo uma encomenda com cobrança.
 *
 * ## Hoje, adormecido
 *
 * Com o COM de hoje nenhum evento chega com a referência ainda pagável: o
 * `order.expired` sai depois de a cobrança passar a `expirada` (KAM-289), e o
 * `order.cancelled` sai de encomendas sem referência pagável (a `criada` sem
 * cobrança, a confirmação do dono, `expirada → cancelada`); o
 * `aguarda_pagamento` não tem aresta para `cancelada`. O consumidor fica ligado
 * para o dia em que houver, e é isso que o `03` §12 lhe dá.
 */

import { validarPayload } from "@kamba/core-ts/eventos";
import * as pagamentos from "@kamba/core-ts/pagamentos";

import type { DependenciasDaEmissao } from "./emissao.ts";
import { ReferenciasDaEncomenda } from "./emissao.ts";
import { SQL_COBRANCA_DA_ENCOMENDA, SQL_SEGREDOS_DA_CONTA } from "./sql.ts";
import type { Sql } from "./worker.ts";

/** Os dois eventos que fecham a encomenda e cancelam a referência. */
export const EVENTOS_DO_CANCELAMENTO = ["order.cancelled", "order.expired"] as const;

export type ResultadoDoCancelamento =
  | { readonly tipo: "cancelada"; readonly chargeId: string }
  | {
      readonly tipo: "nada";
      /** Porque não há referência pagável a cancelar. */
      readonly motivo: "sem_cobranca" | "sem_referencia" | "nao_pagavel" | "vencida";
    };

/** A cobrança ainda a meio da emissão: a repetição do evento cancela-a. */
export class CobrancaAMeio extends Error {
  constructor(chargeId: string) {
    super(`a cobranca ${chargeId} ainda esta a meio da emissao: o evento repete-se`);
    this.name = "CobrancaAMeio";
  }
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
  const agora = (deps.agora ?? Date.now)();
  if (new Date(cobranca.valid_until as string | Date).getTime() <= agora) {
    // Depois do `end_datetime` o facilitador já recusa o pagamento: não há
    // nada a cancelar, e a expiração do KAM-289 trata da cobrança.
    return { tipo: "nada", motivo: "vencida" };
  }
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
 * O `order.cancelled` ou o `order.expired`, validados contra o contrato, e a
 * referência da encomenda cancelada. Um tipo que não é um destes é
 * configuração errada, e levanta.
 */
export async function consumirFechoDaEncomenda(
  bd: Sql,
  envelope: FechoDaEncomenda,
  deps: Pick<DependenciasDaEmissao, "transaccao" | "adaptador" | "agora">,
): Promise<ResultadoDoCancelamento> {
  if (!(EVENTOS_DO_CANCELAMENTO as readonly string[]).includes(envelope.tipo)) {
    throw new Error(`o cancelamento da referencia nao consome ${envelope.tipo}`);
  }
  validarPayload(envelope.tipo, envelope.versao, envelope.payload);
  return cancelarReferenciaDaEncomenda(bd, envelope.tenant_id, String(envelope.payload.order_id), deps);
}
