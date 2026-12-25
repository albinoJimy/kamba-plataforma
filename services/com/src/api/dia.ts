/** A rota da API interna do COM sobre o painel do dia (KAM-410). O caminho está no `interna.ts`. */

import type { Tratador } from "./comum.ts";

/** `POST /internal/day-board` */
export const ler: Tratador = async (ctx, _corpo, deps) =>
  deps.dia === undefined ? { tipo: "erro", erro: "NOT_IMPLEMENTED" } : await deps.dia.ler(ctx);
