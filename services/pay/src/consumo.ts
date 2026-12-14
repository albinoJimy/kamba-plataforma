/**
 * O efeito do consumidor `pay`: que evento faz o quê. Vive fora do `server.ts`
 * para se poder ensaiar a **ligação**, e não só as funções que ela chama
 * (KAM-297): um ramo apagado aqui mandava cada `order.cancelled` para a DLQ, com
 * os ensaios do `cancelamento.ts` verdes.
 *
 * ```text
 * order.created                     emite a referência (KAM-278)
 * order.cancelled, order.expired    cancela a referência ainda pagável (KAM-297)
 * ```
 *
 * `EVENTOS_DO_PAY` é a lista que as subscrições de `staging`
 * (`db/subscricoes_staging.py`) têm de ter para o consumidor `pay`, e o ensaio
 * cruza as duas nos dois sentidos.
 */

import { type ClienteSql, type Efeito, type Envelope, validarPayload } from "@kamba/core-ts/eventos";

import { EVENTOS_DO_CANCELAMENTO, consumirFechoDaEncomenda } from "./cancelamento.ts";
import { type DependenciasDaEmissao, emitirReferencia } from "./emissao.ts";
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

/** Os eventos que o consumidor `pay` consome. */
export const EVENTOS_DO_PAY = ["order.created", ...EVENTOS_DO_CANCELAMENTO] as const;

export type DependenciasDoConsumo = {
  /**
   * O adaptador RPS está ligado (a *flag* e a suite verde). Sem ele, só o que
   * chamaria o facilitador volta à fila: a conta manual (KAM-318) emite na mesma,
   * e uma cobrança sem referência não tem nada a cancelar.
   */
  readonly activo: boolean;
  readonly emissao: Pick<DependenciasDaEmissao, "transaccao" | "adaptador" | "agora">;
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
      // encomenda já está cancelada ou expirada no COM, e nada aqui a bloqueia.
      const cancelado = await consumirFechoDaEncomenda(bd as unknown as Sql, envelope, emissao);
      deps.relatar(cancelado.tipo === "cancelada" ? "referencia_cancelada" : `cancelamento_${cancelado.motivo}`);
      return;
    }
    validarPayload(envelope.tipo, envelope.versao, envelope.payload);
    const orderId = String((envelope.payload as { order_id: unknown }).order_id);
    const resultado = await emitirReferencia(bd as unknown as Sql, envelope.tenant_id, orderId, emissao);
    if (resultado.tipo === "recusada") {
      deps.alertar(`pay_cobranca_recusada_${resultado.motivo}`);
      if ((RECUSAS_AO_CLIENTE as readonly string[]).includes(resultado.motivo)) {
        const payload = { order_id: orderId, motivo: resultado.motivo };
        validarPayload("payment.reference_failed", VERSAO_DA_RECUSA, payload);
        // Na transacção do consumo: um evento que repete não emite duas vezes.
        await (bd as unknown as Sql).query(SQL_EMITIR_RECUSA, [envelope.tenant_id, orderId, JSON.stringify(payload)]);
      }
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
    if (envelope.tipo !== "order.created") return;
    const orderId = String((envelope.payload as { order_id: unknown }).order_id);
    const payload = { order_id: orderId, motivo: "falha_tecnica" };
    try {
      validarPayload("payment.reference_failed", VERSAO_DA_RECUSA, payload);
      const { rows } = await bd.query(SQL_COBRANCA_DA_ENCOMENDA, [orderId]);
      if (rows.some((c) => c["referencia"] !== null && c["referencia"] !== undefined)) {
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
