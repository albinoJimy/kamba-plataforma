/** A volta que regista na Meta os números novos, no `gwy-canais` (KAM-548). O que ela faz está no `registo.ts` do core. */

import type { Logger } from "@kamba/core-ts/logger";

/** Entre o fim de uma volta e o princípio da seguinte (*proposta*). */
export const ENTRE_REGISTOS_MS = 60_000;

/** Repete `registar` até ao `parar`, uma volta de cada vez. Uma que falha diz-se no registo e não pára as outras. */
export function repetirRegisto(registar: () => Promise<unknown>, log: Logger, entreMs = ENTRE_REGISTOS_MS): { parar(): Promise<void> } {
  const fim = new AbortController();
  const corrida = (async () => {
    while (!fim.signal.aborted) {
      try {
        await registar();
      } catch (erro) {
        log.excepcao(erro, "registo_dos_numeros_falhou");
      }
      await new Promise<void>((resolver) => {
        if (fim.signal.aborted) return resolver();
        const relogio = setTimeout(resolver, entreMs);
        fim.signal.addEventListener("abort", () => (clearTimeout(relogio), resolver()), { once: true });
      });
    }
  })();
  return {
    parar: () => {
      fim.abort();
      return corrida;
    },
  };
}
