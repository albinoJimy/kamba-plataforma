/**
 * Anula uma cobrança `emitida`: a de um meio que o cliente trocou (KAM-400) e a de uma encomenda
 * que ele cancelou (KAM-399).
 *
 * ```text
 * 1  DELETE /references/{número}               só a que tem referência: deixa de se poder pagar
 * 2  volta limpa da fila do facilitador        um pagamento feito antes do passo 1 entra no ledger
 * 3  cobranca_cancelada                        só se ainda `emitida`: a paga fica paga
 * ```
 *
 * Cada facto vai na sua transacção confirmada. Uma falha levanta e o evento repete-se: o passo 1
 * encontra então a referência já apagada, e o 404 que isso dá segue em frente com um alerta (ver
 * a nota do `mudanca.ts`).
 */

import * as pagamentos from "@kamba/core-ts/pagamentos";

import { type DependenciasDaEmissao, ReferenciasDaEncomenda } from "./emissao.ts";
import { SQL_COBRANCA_COM_RECEBIDO, SQL_ESTADO_DA_COBRANCA, SQL_SEGREDOS_DA_CONTA } from "./sql.ts";

export type DependenciasDaAnulacao = Pick<DependenciasDaEmissao, "transaccao" | "adaptador"> & {
  /**
   * Uma volta **limpa** da fila da conta: levanta se não se conseguiu ler tudo. Sem ela
   * não se anula, porque o cliente pode já ter pago.
   */
  readonly reconciliar: (tenantId: string, accountId: string) => Promise<void>;
  readonly alertar: (alerta: string) => void;
};

/** Os três passos. Um pagamento que ganhe a corrida deixa a cobrança paga, e quem chama lê-o a seguir. */
export async function anularCobranca(
  deps: DependenciasDaAnulacao,
  tenantId: string,
  orderId: string,
  cobranca: Readonly<Record<string, unknown>>,
): Promise<void> {
  const chargeId = String(cobranca.id);
  const accountId = String(cobranca.account_id);
  if (cobranca.referencia !== null && cobranca.referencia !== undefined) {
    const ref = await deps.transaccao(
      tenantId,
      async (bd) => (await bd.query(SQL_SEGREDOS_DA_CONTA, [accountId])).rows[0]?.credenciais_ref,
    );
    if (typeof ref !== "string") throw new Error("a conta da cobranca nao tem credenciais_ref");
    const adaptador = deps.adaptador(
      { segredos: { accountId, credenciaisRef: ref }, entidade: "" },
      new ReferenciasDaEncomenda(deps.transaccao, tenantId, orderId),
    );
    if (adaptador.cancelCharge === undefined) throw new Error("o adaptador nao cancela referencias");
    try {
      await adaptador.cancelCharge({
        providerId: adaptador.id,
        providerChargeId: chargeId,
        referencia: String(cobranca.referencia),
      });
    } catch (erro) {
      if (!(erro instanceof pagamentos.ProviderError && / devolveu 404$/.test(erro.message))) throw erro;
      deps.alertar("pay_referencia_a_anular_nao_existe");
    }
    await deps.reconciliar(tenantId, accountId);
  }
  await deps.transaccao(tenantId, async (bd) => {
    const linha = (await bd.query(SQL_ESTADO_DA_COBRANCA, [chargeId])).rows[0];
    if (linha === undefined || String(linha.estado) !== "emitida") return;
    await bd.query(pagamentos.SQL_APPEND_PAYMENT_EVENT, [
      chargeId,
      "cobranca_cancelada",
      accountId,
      String(linha.amount_minor),
      "sistema",
      true,
      "informativo",
      null,
      "sistema",
      null,
      null,
      "{}",
      null,
    ]);
    // A porta tranca a cobrança: uma parte confirmada entretanto vê-se só depois dela. Reverte,
    // e o evento repetido encontra-a na pergunta de cima.
    if ((await bd.query(SQL_COBRANCA_COM_RECEBIDO, [chargeId])).rows[0]?.ha === true) {
      throw new Error("a loja confirmou uma parte desta cobranca: nao se anula");
    }
  });
}
