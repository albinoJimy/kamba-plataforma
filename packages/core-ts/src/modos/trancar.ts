/**
 * A tranca da conversa, com o prazo dela (KAM-462, KAM-466).
 *
 * O AGR segura-a o turno inteiro, e quem a pede espera por ele de propósito (ADR-L004). Numa ligação com limites, o
 * prazo de uma tranca qualquer cortava essa espera: por isso esta tem prazo próprio, só para ela.
 */

import type { ClienteSql } from "./contrato.ts";
import { SQL_TRANCAR_CONVERSA } from "./consultas.ts";

/** Quanto a instrução dura além da espera pela tranca. */
const FOLGA_DA_INSTRUCAO_MS = 5_000;

/** O prazo de uma instrução, só nesta transacção: o da tranca, e o da instrução com folga. */
const SQL_PRAZO_DA_CONVERSA = `
  SELECT set_config('lock_timeout', $1::text, true), set_config('statement_timeout', $2::text, true)`;

/** Repõe os da ligação: o `DEFAULT` de um valor dado ao ligar é esse valor. */
const SQL_REPOR_A_TRANCA = "SET LOCAL lock_timeout TO DEFAULT";
const SQL_REPOR_A_INSTRUCAO = "SET LOCAL statement_timeout TO DEFAULT";

/** Toma a tranca, dentro de uma transacção. Sem `esperaMs`, espera o que a ligação deixar. */
export async function trancarConversa(
  cliente: ClienteSql,
  tenantId: string,
  contactId: string,
  esperaMs?: number,
): Promise<void> {
  if (esperaMs !== undefined) {
    await cliente.query(SQL_PRAZO_DA_CONVERSA, [String(esperaMs), String(esperaMs + FOLGA_DA_INSTRUCAO_MS)]);
  }
  await cliente.query(SQL_TRANCAR_CONVERSA, [tenantId, contactId]);
  if (esperaMs !== undefined) {
    await cliente.query(SQL_REPOR_A_TRANCA);
    await cliente.query(SQL_REPOR_A_INSTRUCAO);
  }
}
