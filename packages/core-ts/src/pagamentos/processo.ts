/**
 * As duas voltas da mensalidade (KAM-058 e KAM-059, postas a correr pelo KAM-534).
 *
 * ## Dois processos, dois papéis
 *
 *     serviço `pay`       `kamba_pay`     abre os meses e dá por pago o que duas pessoas aprovaram
 *     `onboarding-lote`   `kamba_batch`   a régua: assinaturas, avisos, paragem e retoma
 *
 * A conta de receita própria e o *ledger* de um mês só o `kamba_pay` os alcança; as lojas todas e a assinatura, só o
 * `kamba_batch`. Um papel com as duas coisas era um papel com mais do que qualquer das duas precisa.
 *
 * Cada volta diz na `billing_checks` quando correu e quando correu bem. É por aí que a régua sabe que o `pay` está em
 * baixo, e que não pára ninguém enquanto estiver, e é daí que sai o alerta de uma volta que deixou de correr.
 */

import type { ClienteSql } from "../eventos/publicador.ts";
import {
  type RelatorioDasAprovacoes,
  type RelatorioDeAbertura,
  abrirCiclos,
  concluirAprovadas,
  registarTarefa,
} from "./billing.ts";
import type { Uuid } from "./tipos.ts";

/** Um terço do alvo de 60 s da retoma: a aprovação espera por uma volta do `pay`, e a retoma por uma da régua. *Proposta*. */
export const INTERVALO_DA_REGUA_MS = 20_000;
/** Abrir meses é idempotente, e uma loja nova ou um preço novo não esperam pelo dia seguinte. *Proposta*. */
export const INTERVALO_DA_ABERTURA_MS = 10 * 60_000;

/** A flag da cobrança, a mesma no `pay`, no `onboarding-lote`, no `com` e no painel. Só `ligada` a liga. */
export const VARIAVEL_DA_MENSALIDADE = "KAMBA_MENSALIDADE";
/**
 * A flag da paragem do assistente, separada: no `onboarding-lote`, que o pára, e no `worker-canal`, que se cala. Só vale
 * com a da cobrança ligada no mesmo processo: sem ninguém a retomar, uma loja parada ficava muda para sempre.
 */
export const VARIAVEL_DA_PARAGEM = "KAMBA_PARAGEM_DO_ASSISTENTE";

type Ambiente = Readonly<Record<string, string | undefined>>;
export const mensalidadeLigada = (env: Ambiente): boolean => env[VARIAVEL_DA_MENSALIDADE]?.trim() === "ligada";
export const paragemLigada = (env: Ambiente): boolean => mensalidadeLigada(env) && env[VARIAVEL_DA_PARAGEM]?.trim() === "ligada";

export type RelatorioDaCobranca = {
  readonly aprovacoes: RelatorioDasAprovacoes;
  /** `null` quando ainda não passou o intervalo. */
  readonly abertura: RelatorioDeAbertura | null;
};

/** A volta do `pay`. As aprovações primeiro: um mês pago não deve abrir outro com a loja ainda em dívida. */
export class VoltaDaCobranca {
  #proximaAbertura = 0;

  async correr(bd: ClienteSql, o: { readonly agora: Date; readonly gerarId: () => Uuid }): Promise<RelatorioDaCobranca> {
    const aprovacoes = await concluirAprovadas(bd);
    await registarTarefa(bd, "aprovacoes", o.agora, aprovacoes.falhas.length === 0);
    if (o.agora.getTime() < this.#proximaAbertura) return { aprovacoes, abertura: null };
    const abertura = await abrirCiclos(bd, o);
    await registarTarefa(bd, "abertura", o.agora, !abertura.semConta && abertura.falhas.length === 0);
    this.#proximaAbertura = o.agora.getTime() + INTERVALO_DA_ABERTURA_MS;
    return { aprovacoes, abertura };
  }
}

/**
 * Corre `volta` já, e depois de `intervaloMs` em `intervaloMs`, sem voltas sobrepostas: a seguinte agenda-se no fim da
 * anterior. Uma volta que falha não pára as seguintes. Devolve a função que pára, e que espera pela que está a meio.
 */
export function agendar(volta: () => Promise<unknown>, intervaloMs: number, aoFalhar: (erro: unknown) => void): () => Promise<void> {
  let parado = false;
  let temporizador: ReturnType<typeof setTimeout> | undefined;
  let emCurso: Promise<void> = Promise.resolve();
  const correr = (): void => {
    emCurso = volta()
      .catch(aoFalhar)
      .then(() => {
        if (!parado) temporizador = setTimeout(correr, intervaloMs);
      });
  };
  correr();
  return () => {
    parado = true;
    clearTimeout(temporizador);
    return emCurso;
  };
}
