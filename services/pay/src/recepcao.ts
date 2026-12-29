/**
 * O *callback* do ProxyPay, do *handler* ao *ledger* (KAM-278).
 *
 * O `hooks.ts` do KAM-053 é a ordem do §5.1 — gravar, verificar, responder — e
 * entrega o resto a um `encaminhar` que corre **depois** do 2xx. Este módulo é o
 * que faltava dos dois lados:
 *
 * ```text
 * adaptadorDoHook   a verificação: a conta do token NÃO traz a referência da
 *                   chave, e o adaptador precisa dela (achado do KAM-277)
 * encaminhador      o worker: G2–G7 e a porta do ledger, numa transacção
 * ```
 *
 * ## A referência da chave lê-se depois de resolver o *token*
 *
 * O papel dos *hooks* não vê `credenciais_ref` (`0029`: `GRANT SELECT` por
 * colunas, sem ela), e é bom que não veja. Lê-se com o papel do serviço no tenant que
 * o *token* resolveu — o que o bloco pede, e dentro dos 300 ms do `hooks.ts`.
 *
 * ## Se o processo morrer entre o 2xx e a escrita
 *
 * A entrega fica no *inbox* em `recebido` e **não se consegue verificar outra
 * vez** (a assinatura não se guarda, e não deve). Quem a recupera é a fila do
 * facilitador: o pagamento só sai dela quando a reconciliação o reconhece, e a
 * reconciliação só reconhece depois do *commit* (regra a do §8). Mede-o o
 * `callback.test.ts`, com o *worker* a não correr.
 */

import { eBaseOcupada } from "@kamba/core-ts";
import * as pagamentos from "@kamba/core-ts/pagamentos";

import { eConcorrenciaDoG7, processarPagamento, type ResultadoDoWorker } from "./worker.ts";
import type { TransaccaoDeTenant } from "./emissao.ts";

const { proxypay } = pagamentos;

type PagamentoRps = pagamentos.proxypay.PagamentoRps;
type VerifiedEvent = pagamentos.VerifiedEvent;

/** O alerta de um *callback* autêntico que o adaptador não leu. */
export const ALERTA_CALLBACK_ILEGIVEL = "pay_callback_ilegivel";

/** O alerta de um pagamento ilegível na fila do facilitador. */
export const ALERTA_FILA_ILEGIVEL = "pay_fila_ilegivel";

/** O alerta de um pagamento sem cobrança nossa (F-03). */
export const ALERTA_ORFAO = "pay_pagamento_orfao";
/**
 * Dinheiro numa cobrança anulada: a referência antiga continuava a poder pagar-se, e devia ter
 * acabado com o `DELETE`. O dinheiro não se perde: paga a encomenda (KAM-555) ou, se foi ela que
 * se cancelou, abre a devolução (KAM-399). O alerta diz que o facilitador não está a cancelar.
 */
export const ALERTA_PAGO_DEPOIS_DE_ANULADA = "pay_pagamento_em_cobranca_anulada";

export function pagouUmaAnulada(resultado: ResultadoDoWorker): boolean {
  const { veredicto } = resultado;
  return (veredicto.tipo === "duplo" || veredicto.tipo === "tardio") && veredicto.estadoDaCobranca === pagamentos.ESTADO_ANULADO;
}

/** Os pagamentos lidos dos corpos já verificados, para o *worker*. */
export type Lidos = WeakMap<VerifiedEvent, PagamentoRps>;

export type Alertar = (alerta: string, detalhe: Readonly<Record<string, unknown>>) => void;

/**
 * O adaptador que o `hooks.ts` chama, sobre o RPS.
 *
 * `segredosDaConta` lê a `credenciais_ref` da conta do *token*. Um corpo
 * assinado e ilegível levanta a `ProviderError` do `verify.ts` — o `hooks.ts`
 * guarda a entrega em `erro` e responde 200 —, e **alerta**: é autêntico, o
 * dinheiro pode ser real, e uma pessoa tem de o ver.
 */
export function adaptadorDoHook(
  rps: Pick<pagamentos.proxypay.ProxyPayRps, "verifyCallback">,
  segredosDaConta: (conta: pagamentos.ContaDoToken) => Promise<pagamentos.AccountSecrets>,
  lidos: Lidos,
  alertar: Alertar,
): pagamentos.AdaptadorDoHook {
  return {
    callbackAuth: "hmac",
    async verifyCallback(raw, conta) {
      const segredos = await segredosDaConta(conta);
      let eventos: readonly VerifiedEvent[];
      try {
        eventos = await rps.verifyCallback(raw, segredos);
      } catch (erro) {
        if (erro instanceof pagamentos.ProviderError) {
          // A assinatura já verificou (o `verifyCallback` só lê o corpo depois):
          // o corpo é genuíno e a forma é que é nova.
          alertar(ALERTA_CALLBACK_ILEGIVEL, { account_id: conta.accountId, motivo: erro.message });
        }
        throw erro;
      }
      const pagamento = proxypay.lerPagamentoRps(JSON.parse(new TextDecoder().decode(raw.corpo)));
      for (const evento of eventos) lidos.set(evento, pagamento);
      return eventos;
    },
  };
}

export type DependenciasDoEncaminhador = {
  readonly transaccao: TransaccaoDeTenant;
  readonly inbox: pagamentos.Inbox;
  readonly lidos: Lidos;
  readonly alertar: Alertar;
  /** O aviso deste pagamento chegou e ficou tratado (KAM-463). */
  readonly aoTratarAviso?: (accountId: string, providerEventId: string) => void;
  /** O fim de cada trabalho, para o *log* e para os ensaios. */
  readonly aoTerminar?: (recibo: bigint, resultado: ResultadoDoWorker | Error) => void;
};

/**
 * O `encaminhar` do `hooks.ts`. Não é esperado antes do 2xx: devolve logo, e o
 * trabalho corre a seguir. Uma falha deixa a entrega em `erro` e o pagamento na
 * fila do facilitador, de onde a reconciliação o tira.
 */
export function encaminhador(deps: DependenciasDoEncaminhador): (trabalho: pagamentos.TrabalhoDoWorker) => void {
  return (trabalho) => {
    void _trabalhar(trabalho, deps);
  };
}

async function _trabalhar(trabalho: pagamentos.TrabalhoDoWorker, deps: DependenciasDoEncaminhador): Promise<void> {
  const { conta, recibo } = trabalho;
  try {
    if (conta.tenantId === null) {
      throw new Error("a conta do token nao e de uma loja: o servico de pagamentos so cobra encomendas");
    }
    let ultimo: ResultadoDoWorker | undefined;
    for (const evento of trabalho.eventos) {
      ultimo = await processarComRepeticao(deps.transaccao, conta.tenantId, {
        accountId: conta.accountId,
        provider: conta.provider,
        entidade: conta.entidade,
        posId: conta.posId,
      }, evento, deps.lidos.get(evento));
      deps.aoTratarAviso?.(conta.accountId, evento.providerEventId);
      if (ultimo.veredicto.tipo === "orfao") {
        deps.alertar(ALERTA_ORFAO, { account_id: conta.accountId });
      }
      if (pagouUmaAnulada(ultimo)) deps.alertar(ALERTA_PAGO_DEPOIS_DE_ANULADA, { account_id: conta.accountId });
    }
    const estado = ultimo === undefined ? "processado" : pagamentos.reciboDoVeredicto(ultimo.veredicto);
    await deps.inbox.marcar(recibo, estado, { authnOk: true });
    if (ultimo !== undefined) deps.aoTerminar?.(recibo, ultimo);
  } catch (erro) {
    const falha = erro instanceof Error ? erro : new Error(String(erro));
    try {
      await deps.inbox.marcar(recibo, "erro", { authnOk: true, erro: falha.message });
    } catch {
      // A marcação é registo; o pagamento continua na fila do facilitador.
    }
    deps.aoTerminar?.(recibo, falha);
  }
}

/**
 * Uma transacção do *worker*, repetida **uma** vez se a outra via escreveu o
 * mesmo facto primeiro (`23505`): a repetição lê o G7 e sai `duplicado`. Ou se a
 * base não respondeu a tempo (KAM-539): o aviso já teve o 2xx, e o facilitador não o
 * torna a mandar. Falhada também a segunda, recolhe-o a reconciliação.
 */
export async function processarComRepeticao(
  transaccao: TransaccaoDeTenant,
  tenantId: string,
  conta: Parameters<typeof processarPagamento>[1],
  evento: VerifiedEvent,
  pagamento: PagamentoRps | undefined,
): Promise<ResultadoDoWorker> {
  try {
    return await transaccao(tenantId, (bd) => processarPagamento(bd, conta, evento, pagamento));
  } catch (erro) {
    if (!eConcorrenciaDoG7(erro) && !eBaseOcupada(erro)) throw erro;
    return transaccao(tenantId, (bd) => processarPagamento(bd, conta, evento, pagamento));
  }
}
