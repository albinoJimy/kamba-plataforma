/** A montagem da vigia do pagamento à Meta (KAM-544): quem confirma o cartão, o *token* de cada loja e a versão da Graph. */

import { quemConfirmaOCartao, vigiarPagamentos, type VoltaDoPagamento } from "@kamba/core-ts/guia";
import type { Logger } from "@kamba/core-ts/logger";
import { tokenDoWabaPeloCofre, type CofreDoToken } from "@kamba/core-ts/offboarding";
import { versaoDaGraph } from "@kamba/core-ts/onboarding";
import type { ConjuntoSql } from "@kamba/core-ts/revisao";

/** `null` com a variável desligada: o passo fica vermelho, como antes, e nenhuma conta se lê. */
export function vigiaDosPagamentos(o: {
  readonly lote: ConjuntoSql;
  readonly cofreDosTokens: CofreDoToken;
  readonly env: Readonly<Record<string, string | undefined>>;
  readonly log: Pick<Logger, "info">;
  /** O `fetch` da Graph. Porta para os ensaios. */
  readonly buscar?: typeof fetch;
}): (() => Promise<VoltaDoPagamento>) | null {
  const quem = quemConfirmaOCartao(o.env);
  if (quem === null) {
    o.log.info({ outcome: "cartao_da_meta_desligado" });
    return null;
  }
  const doWaba = tokenDoWabaPeloCofre({ bd: o.lote, cofre: o.cofreDosTokens });
  const versao = versaoDaGraph(o.env);
  return () =>
    vigiarPagamentos({ lote: o.lote, quem, tokenDoWaba: doWaba, versao, ...(o.buscar === undefined ? {} : { buscar: o.buscar }) });
}
