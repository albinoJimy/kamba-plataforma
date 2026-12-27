/**
 * A tranca da conversa, com o prazo dela (KAM-462, KAM-466).
 *
 * O AGR segura-a o turno inteiro, e quem a pede espera por ele de propósito (ADR-L004). Numa ligação com limites, o
 * prazo de uma tranca qualquer cortava essa espera: por isso esta tem prazo próprio, só para ela.
 */

import { eLimiteDeEspera } from "../ligacoes_pg.ts";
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

/** Toma a tranca, dentro de uma transacção. Sem `espera`, espera o que a ligação deixar. */
export async function trancarConversa(
  cliente: ClienteSql,
  tenantId: string,
  contactId: string,
  espera?: number | EsperaPorConversa,
): Promise<void> {
  if (espera instanceof EsperaPorConversa) return espera.trancar(cliente, tenantId, contactId);
  const esperaMs = espera;
  if (esperaMs !== undefined) {
    await cliente.query(SQL_PRAZO_DA_CONVERSA, [String(esperaMs), String(esperaMs + FOLGA_DA_INSTRUCAO_MS)]);
  }
  await cliente.query(SQL_TRANCAR_CONVERSA, [tenantId, contactId]);
  if (esperaMs !== undefined) {
    await cliente.query(SQL_REPOR_A_TRANCA);
    await cliente.query(SQL_REPOR_A_INSTRUCAO);
  }
}

/** Durante quanto tempo se lembra que uma conversa estava presa: mais do que o intervalo entre duas voltas da fila. */
const MEMORIA_DE_UMA_PRESA_MS = 180_000;

/**
 * Quanto se espera por cada conversa, num processo que as trata uma a uma (KAM-466). A que esgotou o prazo há pouco
 * só tem direito a uma espera curta: cada mensagem dela volta à fila, e o prazo inteiro por cada uma parava as outras.
 */
export class EsperaPorConversa {
  readonly #presas = new Map<string, number>();
  readonly #esperaMs: number;
  readonly #curtaMs: number;
  readonly #agora: () => number;

  constructor(esperaMs: number, curtaMs: number, agora: () => number = Date.now) {
    this.#esperaMs = esperaMs;
    this.#curtaMs = curtaMs;
    this.#agora = agora;
  }

  async trancar(cliente: ClienteSql, tenantId: string, contactId: string): Promise<void> {
    const chave = `${tenantId}:${contactId}`;
    const agora = this.#agora();
    for (const [outra, ate] of this.#presas) if (ate <= agora) this.#presas.delete(outra);
    try {
      await trancarConversa(cliente, tenantId, contactId, this.#presas.has(chave) ? this.#curtaMs : this.#esperaMs);
      this.#presas.delete(chave);
    } catch (erro) {
      if (eLimiteDeEspera(erro)) this.#presas.set(chave, this.#agora() + MEMORIA_DE_UMA_PRESA_MS);
      throw erro;
    }
  }
}
