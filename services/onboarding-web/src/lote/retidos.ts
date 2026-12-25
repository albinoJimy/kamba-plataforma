/**
 * Há quanto tempo espera o pagamento retido mais antigo (KAM-433).
 *
 * ```text
 * manual_retido_age_seconds   gauge   a idade do mais antigo; 0 sem nenhum
 * ```
 *
 * Um limite da loja reteve-o, o dono leu que a KAMBÁ verifica, e a encomenda fica por pagar até alguém
 * decidir com a `db/retidos.py`. Lê-se da `platform.pagamentos_retidos()` (revisão `0129`), que é também
 * o que a lista mostra. Sem etiquetas: qual é a loja lê-se na lista (`OBS-I`).
 *
 * **Uma leitura que falha tira a série**, em vez de deixar o último valor: um zero velho dizia que não
 * havia nada retido. A regra `pagamentos_retidos_por_ler` vê a falta dela.
 */

import type { Logger } from "@kamba/core-ts/logger";
import type { ConjuntoDoLote } from "@kamba/core-ts/qualidade";

export const METRICA_DOS_RETIDOS = "manual_retido_age_seconds";
export const SQL_IDADE_DOS_RETIDOS = `
  SELECT coalesce(max(EXTRACT(EPOCH FROM (now() - r.retido_at))), 0)::float8 AS idade
    FROM platform.pagamentos_retidos() r
`;

export class MetricaDosRetidos {
  #idade: number | null = null;

  async ler(lote: Pick<ConjuntoDoLote, "query">, log: Pick<Logger, "error">): Promise<void> {
    try {
      this.#idade = Number((await lote.query(SQL_IDADE_DOS_RETIDOS)).rows[0]?.["idade"]);
    } catch (erro) {
      this.#idade = null;
      log.error({ outcome: "retidos_por_ler", error_code: (erro as { code?: string }).code ?? "leitura_falhou" });
    }
  }

  exposicao(): string {
    const cabeca = `# HELP ${METRICA_DOS_RETIDOS} Idade do pagamento retido mais antigo, em segundos.\n# TYPE ${METRICA_DOS_RETIDOS} gauge\n`;
    return this.#idade === null ? cabeca : `${cabeca}${METRICA_DOS_RETIDOS} ${this.#idade}\n`;
  }
}

/** A do processo: a volta escreve-a e o `/metrics` serve-a. */
export const RETIDOS = new MetricaDosRetidos();
