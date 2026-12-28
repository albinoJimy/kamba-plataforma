/**
 * O efeito do consumidor `pay`: que evento faz o quê. Vive fora do `server.ts`
 * para se poder ensaiar a **ligação**, e não só as funções que ela chama
 * (KAM-297): um ramo apagado aqui mandava cada `order.cancelled` para a DLQ, com
 * os ensaios do `cancelamento.ts` verdes.
 *
 * ```text
 * order.created                     emite a referência (KAM-278)
 * order.cancelled                   anula a cobrança por pagar (KAM-399)
 * order.paid                        anula a que ainda se possa pagar (KAM-555)
 * order.expired                     cancela a referência ainda pagável (KAM-297)
 * order.owner_confirmed             a loja aceitou (KAM-432): cobra, como o order.created
 * order.payment_method_changed      anula a cobrança e emite a do meio novo (KAM-400)
 * ```
 *
 * `EVENTOS_DO_PAY` é a lista que as subscrições
 * (`db/subscricoes.py`) têm de ter para o consumidor `pay`, e o ensaio
 * cruza as duas nos dois sentidos.
 */

import { type ClienteSql, type Efeito, type Envelope, validarPayload } from "@kamba/core-ts/eventos";

import { EVENTOS_DO_CANCELAMENTO, EVENTO_DE_PAGA, consumirFechoDaEncomenda } from "./cancelamento.ts";
import { type DependenciasDaEmissao, emitirReferencia } from "./emissao.ts";
import { type DependenciasDaMudanca, EVENTO_DA_MUDANCA, consumirMudancaDeMeio } from "./mudanca.ts";
import { SQL_COBRANCA_DA_ENCOMENDA, SQL_EMITIR_RECUSA } from "./sql.ts";
import type { Sql } from "./worker.ts";

/**
 * As recusas que o cliente ouve logo, pelo `payment.reference_failed` (KAM-343, critério
 * 12; decisão A do fundador): a loja sem conta que cobre e o tecto. O `confirmacao_dono`
 * espera pelo dono, e o `encomenda_fechada` já teve o seu aviso pelo `order.cancelled`.
 */
export const RECUSAS_AO_CLIENTE = ["sem_conta", "tecto"] as const;

/** A versão do `payment.reference_failed` que o `pay` emite: a `v3` tem a `falha_tecnica`. */
export const VERSAO_DA_RECUSA = 3;

/** A loja aceitou a encomenda, e só agora se cobra (KAM-432). */
export const EVENTO_DA_ACEITACAO = "order.owner_confirmed";

/** Os eventos que o consumidor `pay` consome. */
export const EVENTOS_DO_PAY = [
  "order.created",
  EVENTO_DA_ACEITACAO,
  ...EVENTOS_DO_CANCELAMENTO,
  EVENTO_DA_MUDANCA,
] as const;

export type DependenciasDoConsumo = {
  /**
   * O adaptador RPS está ligado (a *flag* e a suite verde). Sem ele, só o que
   * chamaria o facilitador volta à fila: a conta manual (KAM-318) emite na mesma,
   * e uma cobrança sem referência não tem nada a cancelar.
   */
  readonly activo: boolean;
  readonly emissao: Pick<DependenciasDaEmissao, "transaccao" | "adaptador" | "agora">;
  /** A volta limpa da fila antes de anular uma referência (KAM-400): ver `mudanca.ts`. */
  readonly reconciliar: DependenciasDaMudanca["reconciliar"];
  /** O `outcome` de cada consumo, para o *logger*. */
  readonly relatar: (outcome: string) => void;
  readonly alertar: (alerta: string) => void;
};

export function criarEfeito(deps: DependenciasDoConsumo): Efeito {
  const emissao: DependenciasDoConsumo["emissao"] = deps.activo
    ? deps.emissao
    : {
        ...deps.emissao,
        adaptador: () => {
          throw new Error("o adaptador nao esta activo: o evento volta a fila");
        },
      };
  return async (bd, envelope) => {
    if (!(EVENTOS_DO_PAY as readonly string[]).includes(envelope.tipo)) {
      // Fail-closed: uma subscrição que não é uma destas é configuração errada.
      throw new Error(`o servico de pagamentos nao consome ${envelope.tipo}`);
    }
    if ((EVENTOS_DO_CANCELAMENTO as readonly string[]).includes(envelope.tipo)) {
      // KAM-297: uma falha do facilitador levanta e o evento repete-se; a
      // encomenda já está cancelada, expirada ou paga no COM, e nada aqui a bloqueia.
      const cancelado = await consumirFechoDaEncomenda(bd as unknown as Sql, envelope, {
        ...emissao,
        reconciliar: deps.reconciliar,
        alertar: deps.alertar,
      });
      const anulada = envelope.tipo === "order.expired" ? "referencia_cancelada" : "cobranca_cancelada";
      // A paga pela última cobrança é o normal, e não é um cancelamento que ficou por fazer.
      const nada = envelope.tipo === EVENTO_DE_PAGA ? "paga" : "cancelamento";
      deps.relatar(cancelado.tipo === "cancelada" ? anulada : `${nada}_${cancelado.motivo}`);
      return;
    }
    const recusar = async (orderId: string, motivo: string): Promise<void> => {
      deps.alertar(`pay_cobranca_recusada_${motivo}`);
      if (!(RECUSAS_AO_CLIENTE as readonly string[]).includes(motivo)) return;
      const payload = { order_id: orderId, motivo };
      validarPayload("payment.reference_failed", VERSAO_DA_RECUSA, payload);
      // Na transacção do consumo: um evento que repete não emite duas vezes.
      await (bd as unknown as Sql).query(SQL_EMITIR_RECUSA, [envelope.tenant_id, orderId, JSON.stringify(payload)]);
    };
    if (envelope.tipo === EVENTO_DA_MUDANCA) {
      const mudanca = await consumirMudancaDeMeio(envelope, { ...emissao, reconciliar: deps.reconciliar, alertar: deps.alertar });
      if (mudanca.tipo === "recusada") {
        await recusar(String((envelope.payload as { order_id: unknown }).order_id), mudanca.motivo);
      }
      deps.relatar(mudanca.tipo === "mudada" ? "meio_mudado" : `mudanca_de_meio_${mudanca.motivo}`);
      return;
    }
    validarPayload(envelope.tipo, envelope.versao, envelope.payload);
    const orderId = String((envelope.payload as { order_id: unknown }).order_id);
    const resultado = await emitirReferencia(bd as unknown as Sql, envelope.tenant_id, orderId, emissao);
    // KAM-432: esperar pela loja não é uma falha. Quando ela aceitar, o `order.owner_confirmed` cobra.
    if (resultado.tipo === "recusada" && resultado.motivo !== "confirmacao_dono") {
      await recusar(orderId, resultado.motivo);
    }
    deps.relatar(`referencia_${resultado.tipo}`);
  };
}

/**
 * O aviso da falha técnica (KAM-343, decisão «avaria técnica A» do fundador): o
 * `order.created` que esgotou as tentativas, ou que não tem tentativa que o resolva, e
 * abriu a DLQ — o adaptador em baixo, ou um erro que não é recusa. O cliente recebe o
 * mesmo aviso das recusas, pelo `payment.reference_failed` com o motivo
 * `falha_tecnica`. O fecho dos outros eventos não avisa ninguém: a encomenda já fechou.
 *
 * Corre **na transacção que abre a entrada** (`OpcoesDaDlq.naDlq`), com o contexto do
 * tenant já posto: sem intervalo entre a entrada e o aviso. Uma falha alerta e sobe, e
 * a entrada reverte com ela; o evento volta à fila.
 *
 * **Não avisa se a cobrança já tem referência.** A referência grava-se numa
 * transacção própria antes de o consumo confirmar (`ReferenciasDaEncomenda`): um
 * consumo que falha depois dela deixa uma referência pagável, e dizer ao cliente que
 * falhou era mandá-lo embora de uma encomenda que ainda pode pagar. Fica o alerta.
 */
export function criarNaDlq(deps: Pick<DependenciasDoConsumo, "alertar">) {
  return async (bd: ClienteSql, envelope: Envelope): Promise<void> => {
    // Uma mudança de meio que falhou também se diz: a referência antiga pode já não servir (KAM-400).
    const mudanca = envelope.tipo === EVENTO_DA_MUDANCA;
    if (envelope.tipo !== "order.created" && envelope.tipo !== EVENTO_DA_ACEITACAO && !mudanca) return;
    const orderId = String((envelope.payload as { order_id: unknown }).order_id);
    const payload = { order_id: orderId, motivo: "falha_tecnica" };
    try {
      validarPayload("payment.reference_failed", VERSAO_DA_RECUSA, payload);
      const { rows } = await bd.query(SQL_COBRANCA_DA_ENCOMENDA, [orderId]);
      if (!mudanca && rows.some((c) => c["referencia"] !== null && c["referencia"] !== undefined)) {
        deps.alertar("pay_falha_tecnica_com_referencia");
        return;
      }
      await bd.query(SQL_EMITIR_RECUSA, [envelope.tenant_id, orderId, JSON.stringify(payload)]);
    } catch (erro) {
      deps.alertar("pay_aviso_de_falha_tecnica_falhou");
      throw erro;
    }
    deps.alertar("pay_cobranca_recusada_falha_tecnica");
  };
}
