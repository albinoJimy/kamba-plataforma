/**
 * Passa as leituras da página dos gestores para a cadeia de auditoria (KAM-651), a cada volta do lote.
 *
 * A página não escreve na cadeia, porque quem lá escreve pode prendê-la, e a consola precisa dela. Se isto parar quinze
 * minutos com leituras por passar, a base deixa de abrir leituras novas: a página fecha, e não há um alerta à parte.
 */

import { codigoDaBase, type Logger } from "@kamba/core-ts/logger";
import type { ConjuntoDoLote } from "@kamba/core-ts/qualidade";

export const SQL_ENCADEAR_LEITURAS = "SELECT platform.gestao_leituras_encadear()";

export async function encadearLeituras(lote: Pick<ConjuntoDoLote, "query">, log: Pick<Logger, "error">): Promise<void> {
  try {
    await lote.query(SQL_ENCADEAR_LEITURAS);
  } catch (erro) {
    log.error({ outcome: "leituras_da_gestao_por_encadear", error_code: codigoDaBase((erro as { code?: string }).code ?? "escrita_falhou") });
  }
}
