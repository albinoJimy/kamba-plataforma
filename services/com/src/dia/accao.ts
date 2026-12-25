/**
 * O passo seguinte de cada encomenda da fila (KAM-410). **É o único sítio que o escolhe**: um passo
 * novo entra aqui, e o painel só o traduz.
 */

import type { EstadoDaPreparacao } from "../preparacao/index.ts";

export const ACCOES_DO_DIA = [
  "confirmar_pagamento",
  "esperar_segunda_pessoa",
  "esperar_verificacao",
  "resolver_falta",
  "comecar",
  "conferir",
  "dar_por_pronta",
  "entregar",
] as const;
export type AccaoDoDia = (typeof ACCOES_DO_DIA)[number];

/** O que se sabe de uma encomenda da fila, para lhe escolher o passo. */
export interface PontoDaEncomenda {
  /** O cliente disse que pagou, e a loja ainda não fechou a resposta. */
  readonly aConfirmar: boolean;
  /** A loja já confirmou, e falta outra pessoa dela (`exige_segunda`) ou a KAMBÁ (`retem`). */
  readonly faltaAlguem: "exige_segunda" | "retem" | null;
  readonly paga: boolean;
  readonly meioPagamento: string | null;
  /** Há o que preparar, e a loja prepara pela plataforma. */
  readonly prepara: boolean;
  readonly preparacao: EstadoDaPreparacao | null;
  readonly comFalta: boolean;
  /** A loja confere antes de dar por pronta. */
  readonly conferencia: boolean;
}

const porQuemEspera = (falta: PontoDaEncomenda["faltaAlguem"]): AccaoDoDia =>
  falta === "retem" ? "esperar_verificacao" : "esperar_segunda_pessoa";

function daPreparacao(p: PontoDaEncomenda): AccaoDoDia {
  if (p.comFalta) return "resolver_falta";
  if (p.preparacao === null) return "comecar";
  if (p.preparacao === "em_preparacao") return p.conferencia ? "conferir" : "dar_por_pronta";
  if (p.preparacao === "em_conferencia") return "dar_por_pronta";
  // Quem levanta e paga em dinheiro paga ao balcão, antes de levar a encomenda.
  if (p.paga || p.meioPagamento !== "numerario_loja") return "entregar";
  return p.faltaAlguem === null ? "confirmar_pagamento" : porQuemEspera(p.faltaAlguem);
}

/** O que o dono pode fazer vai à frente do que só se espera. O dinheiro à frente do resto. */
export function accaoSeguinte(p: PontoDaEncomenda): AccaoDoDia {
  if (p.aConfirmar && p.faltaAlguem === null) return "confirmar_pagamento";
  return p.prepara ? daPreparacao(p) : porQuemEspera(p.faltaAlguem);
}
