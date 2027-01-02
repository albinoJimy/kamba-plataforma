/**
 * A saída e a entrega de uma encomenda (KAM-408): o vocabulário.
 *
 *     consultas.ts   o SQL
 *     marcar.ts      os passos da loja, e a encomenda que os acompanha
 *     reagendar.ts   os dias que se oferecem, e o que o cliente escolheu
 *     recebeu.ts     o que o cliente respondeu quando se lhe perguntou se recebeu (KAM-675)
 *     index.ts       as operações, com quem as pode pedir
 *
 * **Não é o estado da encomenda.** Uma paga segue pelo grafo (`em_entrega`, `entregue`,
 * `entrega_falhada`), na mesma transacção; uma em numerário na entrega sai por pagar e fica
 * `aguarda_pagamento` até o dinheiro chegar à loja. A entrega diz-se da mesma forma nas duas.
 */

import { preparacaoLigada } from "../preparacao/contrato.ts";

/** A flag, no `com`, no `com-pagamentos` e no `onboarding-web`. Só `1` a liga, e pede a `COM_PREPARACAO`. */
export const BANDEIRA_DA_SAIDA = "COM_SAIDA_E_ENTREGA";

export const saidaLigada = (ambiente: Readonly<Record<string, string | undefined>>): boolean =>
  ambiente[BANDEIRA_DA_SAIDA]?.trim() === "1" && preparacaoLigada(ambiente);

/** A flag da pergunta «Recebeu a sua encomenda?» (KAM-675), só no `com`. Pede a da saída. */
export const BANDEIRA_DA_PERGUNTA = "COM_PERGUNTA_SE_RECEBEU";

export const perguntaLigada = (ambiente: Readonly<Record<string, string | undefined>>): boolean =>
  ambiente[BANDEIRA_DA_PERGUNTA]?.trim() === "1" && saidaLigada(ambiente);

const eUmDe =
  <T extends string>(dominio: readonly T[]) =>
  (valor: unknown): valor is T =>
    (dominio as readonly unknown[]).includes(valor);

export const ESTADOS_DA_ENTREGA = ["em_transito", "falhada", "entregue"] as const;
export type EstadoDaEntrega = (typeof ESTADOS_DA_ENTREGA)[number];
export const eEstadoDaEntrega = eUmDe(ESTADOS_DA_ENTREGA);

/** Porque não se conseguiu entregar. */
export const MOTIVOS_DA_FALHA = ["cliente_ausente", "morada_nao_encontrada", "cliente_recusou", "outro"] as const;
export type MotivoDaFalha = (typeof MOTIVOS_DA_FALHA)[number];
export const eMotivoDaFalha = eUmDe(MOTIVOS_DA_FALHA);

/** Quem recebeu, sem nome: não faz falta para fechar a venda. */
export const QUEM_RECEBE = ["cliente", "outra_pessoa"] as const;
export type QuemRecebe = (typeof QUEM_RECEBE)[number];
export const eQuemRecebe = eUmDe(QUEM_RECEBE);

export const PERIODOS_DA_ENTREGA = ["manha", "tarde", "noite"] as const;
export type PeriodoDaEntrega = (typeof PERIODOS_DA_ENTREGA)[number];
export const ePeriodoDaEntrega = eUmDe(PERIODOS_DA_ENTREGA);

/** À segunda falha já não se propõe outro dia: fala um colega. *Proposta* do ticket. */
export const FALHAS_ATE_AO_COLEGA = 2;

export interface Entrega {
  readonly orderId: string;
  readonly estado: EstadoDaEntrega;
  readonly version: number;
}

/** O que a loja marca. O motivo é de uma falhada, e quem recebeu é de uma entregue. */
export type PassoDaEntrega =
  | { readonly entrega: "em_transito" }
  | { readonly entrega: "falhada"; readonly motivo: MotivoDaFalha }
  | { readonly entrega: "entregue"; readonly recebidoPor: QuemRecebe };

/** Porque um passo certo na forma não se deu. O painel tem um texto para cada um. */
export const RECUSAS_DA_ENTREGA = [
  "ainda_nao_pronta",
  "passo_errado",
  "sem_entrega",
  "por_pagar",
  "cobranca_fechada",
  "cancelamento_pedido",
  "encomenda_nao_sai",
  "entrega_desligada",
] as const;
export type RecusaDaEntregaMarcada = (typeof RECUSAS_DA_ENTREGA)[number];

export type RespostaDaEntrega =
  | { readonly feito: true; readonly entrega: Entrega }
  | { readonly feito: false; readonly motivo: RecusaDaEntregaMarcada };

/** Um dia e uma parte dele, em que a loja pode voltar a tentar. O `dia` é `AAAA-MM-DD`, de Luanda. */
export interface OpcaoDeEntrega {
  readonly dia: string;
  readonly periodo: PeriodoDaEntrega;
}

export const RECUSAS_DO_REAGENDAMENTO = ["ja_nao_se_reagenda", "ja_reagendada", "periodo_indisponivel"] as const;
export type RecusaDoReagendamento = (typeof RECUSAS_DO_REAGENDAMENTO)[number];

/** Repetir a mesma escolha responde o mesmo. Com `ja_reagendada`, a escolha é a que ficou. */
export type RespostaDoReagendamento = { readonly numeroPublico: string } & (
  | { readonly feito: true; readonly escolha: OpcaoDeEntrega }
  | { readonly feito: false; readonly motivo: RecusaDoReagendamento; readonly escolha?: OpcaoDeEntrega }
);

/** Repetir a mesma resposta responde o mesmo. A loja pode ter corrigido a entrega entretanto. */
export type RespostaDoRecebido = { readonly numeroPublico: string } & (
  | { readonly feito: true; readonly recebeu: boolean }
  | { readonly feito: false; readonly motivo: "ainda_nao_entregue" }
);
