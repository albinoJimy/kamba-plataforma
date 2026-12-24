/**
 * Os contadores do `pay` (KAM-463): o que falha entre o cliente pagar e a loja saber.
 *
 *     pay_callback_rejeitado_total            avisos recusados por assinatura
 *     pay_reconciliacao_falhada_total         voltas de 5 min que nao foram limpas
 *     pay_reconciliacao_recuperado_total      pagamentos escritos sem aviso tratado na margem
 *
 * Sem etiquetas: a loja, a conta e a encomenda nao entram em metricas (`OBS-I`).
 * Nascem a zero, para que a primeira falha seja uma subida e nao uma serie nova.
 *
 * ## Um pagamento «recuperado» so se conta passada a margem
 *
 * A volta de 5 min le a fila do facilitador, e um pagamento acabado de fazer esta la
 * antes de o aviso dele chegar. Contado logo, cada coincidencia dessas era um alerta P1
 * falso. Por isso espera `MARGEM_DO_AVISO_MS`: se o aviso chegar e ficar tratado, nao
 * conta. O que espera vive em memoria, e um processo que morre a meio perde-o: a falha
 * e para o lado de nao contar.
 */

import * as pagamentos from "@kamba/core-ts/pagamentos";

import type { Alertar } from "./recepcao.ts";

export const METRICA_AVISOS_RECUSADOS = "pay_callback_rejeitado_total";
export const METRICA_VOLTAS_FALHADAS = "pay_reconciliacao_falhada_total";
export const METRICA_RECUPERADOS = "pay_reconciliacao_recuperado_total";

/** Quanto se espera pelo aviso de um pagamento que a reconciliação escreveu. *Proposta*. */
export const MARGEM_DO_AVISO_MS = 5 * 60_000;

const AJUDA: readonly (readonly [string, string])[] = [
  [METRICA_AVISOS_RECUSADOS, "Avisos de pagamento recusados por assinatura invalida."],
  [METRICA_VOLTAS_FALHADAS, "Voltas de reconciliacao que falharam ou deixaram um pagamento por tratar."],
  [METRICA_RECUPERADOS, "Pagamentos que so a reconciliacao encontrou, sem aviso tratado na margem."],
];

/** Uma instância por processo; os ensaios criam a sua. */
export class MetricasDoPay {
  readonly #valores = new Map<string, number>(AJUDA.map(([nome]) => [nome, 0]));
  readonly #aEsperaDoAviso = new Map<string, number>();
  readonly #agora: () => number;

  constructor(agora: () => number = Date.now) {
    this.#agora = agora;
  }

  /** O `alertar` do serviço, a contar também cada recusa do `hooks.ts`. */
  contarRecusas(alertar: Alertar): Alertar {
    return (alerta, detalhe) => {
      if (alerta === pagamentos.ALERTA_HMAC) this.#somar(METRICA_AVISOS_RECUSADOS);
      alertar(alerta, detalhe);
    };
  }

  voltaFalhada(): void {
    this.#somar(METRICA_VOLTAS_FALHADAS);
  }

  /** A reconciliação escreveu este pagamento antes de o aviso dele o fazer. */
  encontrado(accountId: string, providerEventId: string): void {
    this.#aEsperaDoAviso.set(`${accountId}:${providerEventId}`, this.#agora() + MARGEM_DO_AVISO_MS);
  }

  avisoTratado(accountId: string, providerEventId: string): void {
    this.#vencer();
    this.#aEsperaDoAviso.delete(`${accountId}:${providerEventId}`);
  }

  ler(metrica: string): number {
    this.#vencer();
    return this.#valores.get(metrica) ?? 0;
  }

  exposicao(): string {
    return AJUDA.map(
      ([nome, ajuda]) => `# HELP ${nome} ${ajuda}\n# TYPE ${nome} counter\n${nome} ${this.ler(nome)}\n`,
    ).join("");
  }

  /** Conta os que passaram a margem. Corre em cada recolha, que é a de 30 em 30 s. */
  #vencer(): void {
    const agora = this.#agora();
    for (const [chave, limite] of this.#aEsperaDoAviso) {
      if (agora < limite) continue;
      this.#aEsperaDoAviso.delete(chave);
      this.#somar(METRICA_RECUPERADOS);
    }
  }

  #somar(metrica: string): void {
    this.#valores.set(metrica, (this.#valores.get(metrica) ?? 0) + 1);
  }
}

/** As métricas do processo. */
export const METRICAS_DO_PAY = new MetricasDoPay();
