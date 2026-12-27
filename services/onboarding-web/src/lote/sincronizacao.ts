/** A montagem da sincronização das lojas (KAM-543): o *token* de cada loja, a versão da Graph e o registo do processo. */

import { METRICAS_DA_COEXISTENCIA } from "@kamba/core-ts/coexistencia";
import { sincronizarLojas, type VoltaDaSincronizacao } from "@kamba/core-ts/guia";
import type { Logger } from "@kamba/core-ts/logger";
import { tokenDoWabaPeloCofre, type CofreDoToken } from "@kamba/core-ts/offboarding";
import { versaoDaGraph } from "@kamba/core-ts/onboarding";
import type { ConjuntoSql } from "@kamba/core-ts/revisao";

export function sincronizacaoDasLojas(o: {
  readonly lote: ConjuntoSql;
  readonly cofreDosTokens: CofreDoToken;
  readonly env: Readonly<Record<string, string | undefined>>;
  readonly log: Logger;
  /** O `fetch` da Graph. Porta para os ensaios. */
  readonly buscar?: typeof fetch;
  readonly agora?: () => Date;
}): () => Promise<VoltaDaSincronizacao> {
  const doWaba = tokenDoWabaPeloCofre({ bd: o.lote, cofre: o.cofreDosTokens });
  const versao = versaoDaGraph(o.env);
  return () =>
    sincronizarLojas({
      lote: o.lote,
      tokenDoWaba: doWaba,
      versao,
      log: o.log,
      metricas: METRICAS_DA_COEXISTENCIA,
      ...(o.buscar === undefined ? {} : { buscar: o.buscar }),
      ...(o.agora === undefined ? {} : { agora: o.agora }),
    });
}
