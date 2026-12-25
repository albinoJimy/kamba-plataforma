/**
 * A fila de lembretes: o vocabulário (KAM-438).
 *
 * Uma linha da `platform.reminders` por coisa a lembrar, guardada na base. Quem
 * marca escreve-a na transacção do próprio acto (a marcação confirmada, ou o
 * carrinho do KAM-393); o *job* `lembretes` lê as vencidas de cinco em cinco
 * minutos e escreve a mensagem na `agent_replies`; o consumidor `outbound`, que já
 * entrega as respostas do Assistente, envia-a.
 *
 *     consultas.ts   o SQL
 *     fila.ts        marcar e desmarcar
 *     saida.ts       a mensagem, escrita como uma resposta do Assistente
 *     volta.ts       uma volta do *job*
 *     marcacoes.ts   o que é próprio de uma marcação
 *     varrer.ts      o ponto de entrada do *job*
 *
 * **Um tipo novo** (o carrinho) é um `Tratador` novo na lista do `varrer.ts`: a
 * tabela, a volta e a saída servem-lhe como estão.
 */

import type { ClienteSql } from "../servicos/contrato.ts";

export type { ClienteSql };

/** O que se lembra. Igual ao `reminders_tipo_ck` da base; o `carrinho` é do KAM-393. */
export const TIPOS_DE_LEMBRETE = ["marcacao", "carrinho"] as const;
export type TipoDeLembrete = (typeof TIPOS_DE_LEMBRETE)[number];

/** Uma linha por par `(tipo, referenciaId)`. */
export interface ALembrar {
  readonly contactId: string;
  readonly tipo: TipoDeLembrete;
  readonly referenciaId: string;
  readonly enviarAt: Date;
  /** A partir daqui já não sai: numa marcação, um quarto de hora antes dela. */
  readonly validadeAte: Date;
}

/** Um lembrete vencido, trancado pela volta. */
export interface LembreteVencido extends ALembrar {
  readonly reminderId: string;
  readonly tenantId: string;
  /** A razão do último adiamento, ou `null`. */
  readonly motivo: string | null;
}

/** O que um tratador diz de um lembrete vencido. */
export type Desfecho =
  /** A resposta ficou escrita, com esta chave. */
  | { readonly tipo: "emitido"; readonly chave: string }
  /** Agora não, talvez daqui a pouco: a pausa, a janela, o consentimento, o *template*. */
  | { readonly tipo: "adiado"; readonly motivo: string }
  /** Nunca mais: o que se ia lembrar deixou de existir. */
  | { readonly tipo: "saltado"; readonly motivo: string };

/** O que cada tipo de lembrete sabe fazer. Corre tudo na transacção da volta. */
export interface Tratador {
  /**
   * Tranca o que se vai lembrar, **antes** de a volta trancar o lembrete: é a ordem
   * de quem cancela (a marcação e depois o lembrete), e a outra dava um impasse.
   */
  trancar(cliente: ClienteSql, tenantId: string, referenciaId: string): Promise<void>;
  tratar(cliente: ClienteSql, lembrete: LembreteVencido, agora: Date): Promise<Desfecho>;
}

/** Os motivos que não vêm do Outbound nem dos portões do KAM-048. */
export const FORA_DE_TEMPO = "FORA_DE_TEMPO";
export const FALHA_TECNICA = "FALHA_TECNICA";
export const LOJA_DESLIGOU = "LOJA_DESLIGOU";
export const CONTACTO_PAROU = "CONTACTO_PAROU";
export const CONVERSA_PAUSADA = "CONVERSA_PAUSADA";
export const CONVERSA_COM_PESSOA = "CONVERSA_COM_PESSOA";

/** A flag da plataforma. Desligada, nada se marca, nada sai e nada se promete. */
export const VARIAVEL_DOS_LEMBRETES = "KAMBA_LEMBRETES";

export type Ambiente = Readonly<Record<string, string | undefined>>;

/** `true` só com `KAMBA_LEMBRETES=ligada`: nasce desligada. */
export function lembretesLigados(ambiente: Ambiente): boolean {
  return (ambiente[VARIAVEL_DOS_LEMBRETES] ?? "").trim() === "ligada";
}
