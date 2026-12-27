import type { Logger } from "@kamba/core-ts/logger";

/**
 * Uma linha por falha. O `error_code` leva um código só: juntos com vírgula, o *logger* deita-os
 * fora e a linha sai sem dizer o que falhou, e no modo estrito lança (KAM-517).
 */
export function umaLinhaPorFalha(log: Pick<Logger, "error">, outcome: string, falhas: readonly string[]): void {
  for (const falha of falhas) log.error({ outcome, error_code: falha });
}
