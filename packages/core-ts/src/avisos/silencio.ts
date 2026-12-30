/** As horas em que a KAMBÁ não escreve ao dono (KAM-483), num módulo sem dependências: a régua da mensalidade usa-as. */

/** Em Luanda: as dos lembretes ao cliente (KAM-393). */
export const SILENCIO = { das: 20, as: 8 } as const;

/** Angola está uma hora à frente de UTC, sem hora de Verão. */
export function emSilencio(agora: Date): boolean {
  const hora = (agora.getUTCHours() + 1) % 24;
  return hora >= SILENCIO.das || hora < SILENCIO.as;
}
