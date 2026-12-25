/** A rota da API interna do COM sobre os indicadores de vendas (KAM-412). O caminho está no `interna.ts`. */

import type { Tratador } from "./comum.ts";

/** `POST /internal/sales-indicators` */
export const ler: Tratador = async (ctx, _corpo, deps) =>
  deps.indicadores === undefined ? { tipo: "erro", erro: "NOT_IMPLEMENTED" } : await deps.indicadores.ler(ctx);
