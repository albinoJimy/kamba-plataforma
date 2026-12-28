/**
 * A montagem da conferência dos números das lojas (KAM-541): a chave do telefone, o *token* de cada loja e a Graph.
 *
 * **Sem a chave do telefone não se confere nada**, e o processo arranca na mesma: a fila, o encerramento e o resto do
 * lote não dependem dela. O registo di-lo no arranque, e o alerta `numero_da_loja_por_confirmar` toca se houver uma
 * loja à espera.
 */

import { conferirNumeros, type Conferencia } from "@kamba/core-ts/guia";
import { anelDoPepper } from "@kamba/core-ts/inscricao";
import type { Logger } from "@kamba/core-ts/logger";
import { tokenDoWabaPeloCofre, type CofreDoToken } from "@kamba/core-ts/offboarding";
import { versaoDaGraph } from "@kamba/core-ts/onboarding";
import type { ConjuntoSql } from "@kamba/core-ts/revisao";

export async function conferenciaDosNumeros(o: {
  readonly lote: ConjuntoSql;
  readonly cofre: Parameters<typeof anelDoPepper>[0];
  readonly cofreDosTokens: CofreDoToken;
  readonly env: Readonly<Record<string, string | undefined>>;
  readonly log: Pick<Logger, "warn">;
  /** O `fetch` da Graph. Porta para os ensaios. */
  readonly buscar?: typeof fetch;
}): Promise<(() => Promise<Conferencia>) | null> {
  let anel: Awaited<ReturnType<typeof anelDoPepper>>;
  try {
    anel = await anelDoPepper(o.cofre);
  } catch (erro) {
    o.log.warn({ outcome: "numeros_por_conferir_sem_chave", error_code: erro instanceof Error ? erro.name : "desconhecido" });
    return null;
  }
  const versao = versaoDaGraph(o.env);
  const lerDaLoja = tokenDoWabaPeloCofre({ bd: o.lote, cofre: o.cofreDosTokens });
  return () =>
    conferirNumeros({
      lote: o.lote,
      tokenDoWaba: lerDaLoja,
      anelDoPepper: anel,
      versao,
      ...(o.buscar === undefined ? {} : { buscar: o.buscar }),
    });
}
