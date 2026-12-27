/**
 * GERADO por `python -m subprocessadores` a partir de `docs/seguranca/mapa_aprovacao.yaml`
 * e de `gov/subprocessadores.yaml` (KAM-513). Nao se edita: o gate 2 recusa um
 * gerado que nao corresponda as fontes.
 */

import type { MapaDeTratamentos } from "./golive.ts";

export const MAPA_DE_TRATAMENTOS: MapaDeTratamentos = {
  aprovada: null,
  viva: "1.0+dd526557cda0",
};
