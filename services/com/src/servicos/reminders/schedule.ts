/**
 * Quando é que o lembrete de uma marcação sai, e quando não sai (KAM-048,
 * critério 1; a fila é a do KAM-438, em `../../lembretes/`).
 *
 * Uma função pura: a antecedência é a que a loja escolheu
 * (`lembretes.marcacao_antecedencia_h`), e o instante calcula-se uma vez, ao
 * marcar. Mudar a definição vale para as marcações seguintes.
 */

import type { Marcacao } from "../contrato.ts";
import { MINIMO_PARA_ENVIO_MS } from "./contrato.ts";

/** O estado em que uma marcação gera lembrete. Só um — ver o critério 4. */
export const ESTADO_QUE_LEMBRA = "confirmada";

/**
 * Porque é que uma marcação **não** leva lembrete agendado.
 *
 *     nao_confirmada     o estado não é `confirmada`
 *     inicio_invalido    o `inicio_at` não é uma data
 *     ja_comecou         o início já passou
 *     antecedencia_curta o início está a menos de 2 h (critério 1, 2.ª metade)
 */
export const MOTIVOS_DE_NAO_AGENDAR = [
  "nao_confirmada",
  "inicio_invalido",
  "ja_comecou",
  "antecedencia_curta",
] as const;
export type MotivoDeNaoAgendar = (typeof MOTIVOS_DE_NAO_AGENDAR)[number];

/** O que a política decide para uma marcação. */
export type Agendamento =
  | { readonly agenda: true; readonly enviarAt: Date }
  | { readonly agenda: false; readonly motivo: MotivoDeNaoAgendar };

/**
 * **O critério 1 inteiro.** Quando sai o lembrete de uma marcação, ou porque não sai.
 *
 * A antecedência curta é um tecto sobre o **início** e não sobre o instante do
 * lembrete: a pergunta é «falta tempo suficiente para isto ser útil». Quem marca já
 * dentro da antecedência, mas a mais de 2 h, recebe o lembrete **agora** — e o
 * `enviarAt` é `agora`, e nunca um instante que já passou: o atraso que o *job*
 * regista mede-se dele.
 */
export function agendamentoDaMarcacao(
  agora: Date,
  marcacao: Pick<Marcacao, "inicioAt" | "estado">,
  antecedenciaMs: number,
): Agendamento {
  if (marcacao.estado !== ESTADO_QUE_LEMBRA) {
    return { agenda: false, motivo: "nao_confirmada" };
  }
  const inicio = new Date(marcacao.inicioAt).getTime();
  if (Number.isNaN(inicio)) return { agenda: false, motivo: "inicio_invalido" };

  const falta = inicio - agora.getTime();
  if (falta <= 0) return { agenda: false, motivo: "ja_comecou" };
  if (falta <= MINIMO_PARA_ENVIO_MS) return { agenda: false, motivo: "antecedencia_curta" };

  return { agenda: true, enviarAt: new Date(Math.max(agora.getTime(), inicio - antecedenciaMs)) };
}
