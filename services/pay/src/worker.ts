/**
 * O *worker* do §5.1: avalia G2–G7 e escreve pela porta do *ledger* (KAM-278).
 *
 * É o que o `gates.ts` do KAM-053 deixou por ligar («o processo que liga isto ao
 * `append_payment_event`»). Corre **dentro de uma transacção** que quem chama
 * abre com o papel do serviço (`kamba_pay_encomendas`, KAM-288), com o contexto do
 * tenant da conta: o *callback* depois
 * do 2xx, e a reconciliação para cada pagamento da fila. As duas vias passam
 * por aqui, e é por isso que o mesmo pagamento dá o mesmo efeito.
 *
 * ## O recebido e a decisão na mesma transacção
 *
 * Decisão do fundador (KAM-277): se o processo morresse entre os dois, a
 * repetição lia «já registado» (G7) e o pagamento nunca confirmava. Aqui as
 * escritas são chamadas seguidas na **mesma** ligação, e a transacção é de quem
 * chama: ou entram as duas, ou nenhuma.
 *
 * ## Duas vias ao mesmo tempo
 *
 * O *callback* e a reconciliação podem ler o mesmo pagamento no mesmo instante.
 * A segunda a escrever o `pagamento_recebido` bate no `payment_events_entrega_uq`
 * (`23505`) e a sua transacção reverte; quem chama repete, e a repetição lê
 * `jaRegistado` e sai `duplicado`. Nada se escreve duas vezes, que é a
 * propriedade; o custo é uma volta.
 */

import * as pagamentos from "@kamba/core-ts/pagamentos";

import { SQL_COBRANCA_POR_REFERENCIA, SQL_JA_REGISTADO } from "./sql.ts";

type VerifiedEvent = pagamentos.VerifiedEvent;
type VeredictoDosGates = pagamentos.VeredictoDosGates;
type PagamentoRps = pagamentos.proxypay.PagamentoRps;

/** A ligação, como o `pg` a dá. Só o que este módulo usa. */
export type Sql = {
  query(texto: string, valores?: readonly unknown[]): Promise<{ rows: Record<string, unknown>[] }>;
};

/** A conta que recebeu o pagamento: a do *token*, ou a da volta da reconciliação. */
export type ContaDoPagamento = {
  readonly accountId: string;
  readonly provider: string;
  readonly entidade: string | null;
  readonly posId: string | null;
};

export type ResultadoDoWorker = {
  readonly veredicto: VeredictoDosGates;
  /** Os tipos escritos, pela ordem. Vazio no `duplicado` e no `orfao`. */
  readonly escritos: readonly string[];
};

/**
 * Avalia e escreve. **Não abre nem fecha a transacção**: ver o cabeçalho.
 *
 * O `pagamento` é o objecto lido do corpo (pelo *callback* ou pela fila), e dá ao
 * G2 a entidade que o `VerifiedEvent` não leva e ao *ledger* o `payload` (a
 * comissão e o terminal, sem PII).
 */
export async function processarPagamento(
  bd: Sql,
  conta: ContaDoPagamento,
  evento: VerifiedEvent,
  pagamento: PagamentoRps | undefined,
): Promise<ResultadoDoWorker> {
  const cobranca = evento.referencia == null ? null : await _cobranca(bd, conta.accountId, evento.referencia);
  const registado = await bd.query(SQL_JA_REGISTADO, [conta.provider, conta.accountId, evento.providerEventId]);
  const veredicto = pagamentos.avaliarGates({
    evento,
    conta: { accountId: conta.accountId, entidade: conta.entidade, posId: conta.posId },
    ...(pagamento?.entidade === undefined ? {} : { destino: { entidade: pagamento.entidade } }),
    cobranca,
    jaRegistado: registado.rows[0]?.registado === true,
    exigeChargeId: conta.provider === pagamentos.proxypay.ID_PROXYPAY_RPS,
  });
  const escritas = pagamentos.escritasDoVeredicto(veredicto);
  const payload = pagamento === undefined ? {} : pagamentos.proxypay.payloadDoPagamento(pagamento);
  for (const escrita of escritas) {
    if (cobranca === null) break; // o `orfao` não escreve: ver o `escritasDoVeredicto`
    const facto = escrita.tipo === "pagamento_recebido";
    await bd.query(pagamentos.SQL_APPEND_PAYMENT_EVENT, [
      cobranca.chargeId,
      escrita.tipo,
      conta.accountId,
      evento.valor.toString(),
      evento.authnMethod,
      true,
      escrita.decisao,
      veredicto.tipo === "divergente" && !facto ? veredicto.motivo : null,
      "provider",
      null,
      // A chave da entrega vai no facto, onde o G7 a procura (o índice de
      // unicidade só vale para o `pagamento_recebido`), e também na decisão que
      // dele decorre, para a auditoria ligar as duas linhas.
      evento.providerEventId,
      JSON.stringify(payload),
      evento.ocorridoEm,
    ]);
  }
  return { veredicto, escritos: escritas.map((e) => e.tipo) };
}

async function _cobranca(
  bd: Sql,
  accountId: string,
  referencia: string,
): Promise<pagamentos.CobrancaParaGates | null> {
  const { rows } = await bd.query(SQL_COBRANCA_POR_REFERENCIA, [accountId, referencia]);
  const linha = rows[0];
  if (linha === undefined) return null;
  return {
    chargeId: String(linha.id),
    accountId: String(linha.account_id),
    referencia: linha.referencia === null ? null : String(linha.referencia),
    amountMinor: BigInt(String(linha.amount_minor)),
    currency: String(linha.currency).trim() as pagamentos.Moeda,
    estado: String(linha.estado),
    encomendaCancelada: linha.encomenda_cancelada === true,
  };
}

/** `23505`: a outra via escreveu o mesmo facto primeiro. Repete-se, e sai `duplicado`. */
export function eConcorrenciaDoG7(erro: unknown): boolean {
  return typeof erro === "object" && erro !== null && (erro as { code?: unknown }).code === "23505";
}
