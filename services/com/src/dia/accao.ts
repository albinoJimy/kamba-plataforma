/**
 * O passo seguinte de cada encomenda da fila (KAM-410). **É o único sítio que o escolhe**: um passo
 * novo entra aqui, e o painel só o traduz.
 */

import type { EstadoDaPreparacao } from "../preparacao/index.ts";
import type { EstadoDaEntrega } from "../saida/index.ts";

export const ACCOES_DO_DIA = [
  "confirmar_pagamento",
  "esperar_segunda_pessoa",
  "esperar_verificacao",
  "confirmacoes_paradas",
  "responder_cancelamento",
  "resolver_falta",
  "comecar",
  "conferir",
  "dar_por_pronta",
  "entregar",
  "dizer_como_correu",
  "voltar_a_entregar",
  "fechar_entrega",
] as const;
export type AccaoDoDia = (typeof ACCOES_DO_DIA)[number];

/** O que se sabe de uma encomenda da fila, para lhe escolher o passo. */
export interface PontoDaEncomenda {
  /** O cliente disse que pagou, e a loja ainda não fechou a resposta. */
  readonly aConfirmar: boolean;
  /** A loja já confirmou, e falta outra pessoa dela (`exige_segunda`) ou a KAMBÁ (`retem`). */
  readonly faltaAlguem: "exige_segunda" | "retem" | null;
  /** A KAMBÁ parou as confirmações da loja (KAM-495): ninguém dela confirma este pagamento. */
  readonly paradas: boolean;
  readonly paga: boolean;
  readonly meioPagamento: string | null;
  /** Há o que preparar, e a loja prepara pela plataforma. */
  readonly prepara: boolean;
  readonly preparacao: EstadoDaPreparacao | null;
  readonly comFalta: boolean;
  /** A loja confere antes de dar por pronta. */
  readonly conferencia: boolean;
  /** `null` enquanto não saiu nem se levantou, ou com a entrega desligada (KAM-408). */
  readonly entrega: EstadoDaEntrega | null;
  /** O cliente pediu para a cancelar, e a loja ainda não respondeu (KAM-399). */
  readonly cancelamentoPedido: boolean;
}

const porQuemEspera = (falta: PontoDaEncomenda["faltaAlguem"]): AccaoDoDia =>
  falta === "retem" ? "esperar_verificacao" : "esperar_segunda_pessoa";

function receber(p: PontoDaEncomenda): AccaoDoDia {
  if (p.paradas) return "confirmacoes_paradas";
  return p.faltaAlguem === null ? "confirmar_pagamento" : porQuemEspera(p.faltaAlguem);
}

function daPreparacao(p: PontoDaEncomenda): AccaoDoDia {
  if (p.comFalta) return "resolver_falta";
  if (p.preparacao === null) return "comecar";
  if (p.preparacao === "em_preparacao") return p.conferencia ? "conferir" : "dar_por_pronta";
  if (p.preparacao === "em_conferencia") return "dar_por_pronta";
  // Quem levanta e paga em dinheiro paga ao balcão, antes de levar a encomenda.
  if (p.paga || p.meioPagamento !== "numerario_loja") return "entregar";
  return receber(p);
}

/** Já saiu. Por pagar, uma falhada só volta a sair se ainda for em dinheiro: quem mudou de meio paga primeiro. */
function daEntrega(p: PontoDaEncomenda): AccaoDoDia {
  if (p.entrega === "falhada") return p.paga || p.prepara ? "voltar_a_entregar" : receber(p);
  return p.paga ? "fechar_entrega" : receber(p);
}

/** O que o dono pode fazer vai à frente do que só se espera. O dinheiro à frente do resto. */
export function accaoSeguinte(p: PontoDaEncomenda): AccaoDoDia {
  // Com a encomenda na rua, o dinheiro só chega com quem a levou.
  if (p.entrega === "em_transito") return "dizer_como_correu";
  if (p.aConfirmar && p.faltaAlguem === null && !p.paradas) return "confirmar_pagamento";
  // Com o pedido por responder, a base não a deixa sair.
  if (p.cancelamentoPedido) return "responder_cancelamento";
  if (p.entrega !== null) return daEntrega(p);
  return p.prepara ? daPreparacao(p) : receber(p);
}
