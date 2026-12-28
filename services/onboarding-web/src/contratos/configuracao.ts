/** O interruptor do ecrã em que o dono aceita os contratos (KAM-444). Desligado por omissão, e em produção só por ordem do fundador. */
export const FLAG_DOS_CONTRATOS = "KAMBA_CONTRATOS_DA_LOJA";

export function contratosLigados(env: Readonly<Record<string, string | undefined>>): boolean {
  return env["KAMBA_CONTRATOS_DA_LOJA"]?.trim() === "ligada";
}
