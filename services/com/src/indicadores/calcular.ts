/**
 * As contas dos indicadores (KAM-412): uma transacção por loja, e a volta por todas.
 *
 * Uma loja que falhe não pára as outras. Repetir a volta dá as mesmas linhas: as chaves são o dia e o
 * tamanho da janela, e os valores saem todos das fontes.
 */

import type { ClienteSql } from "../orders/contrato.ts";
import { SQL_CALCULAR, SQL_LIMPAR, SQL_LOJAS, SQL_PESSOAS } from "./consultas.ts";

/** Uma transacção como `kamba_batch`. */
export type NoLote = <T>(trabalho: (c: ClienteSql) => Promise<T>) => Promise<T>;

export interface Volta {
  readonly lojas: number;
  readonly falhadas: number;
}

/** O que a `SQL_PESSOAS` devolve de uma loja, em JSON: vai como veio para a conta. */
export interface Pessoas {
  readonly fundidos: string;
  readonly donos: string;
}

export const listarLojas = async (c: ClienteSql): Promise<string[]> => (await c.query(SQL_LOJAS, [])).rows.map((l) => String(l["id"]));

export async function lerPessoas(c: ClienteSql, loja: string): Promise<Pessoas> {
  const { rows } = await c.query(SQL_PESSOAS, [loja]);
  return { fundidos: String(rows[0]!["fundidos"]), donos: String(rows[0]!["donos"]) };
}

/** O dia de Luanda em que `agora` calha, `AAAA-MM-DD`. Luanda é UTC+1, sem hora de Verão (§2). */
export function diaDeLuanda(agora: Date): string {
  return new Date(agora.getTime() + 3_600_000).toISOString().slice(0, 10);
}

export async function darVolta(
  noLote: NoLote,
  pessoas: ReadonlyMap<string, Pessoas>,
  opcoes: { readonly hoje: string; readonly carrinhoLigado: boolean; readonly falhou: (tenantId: string, erro: unknown) => void },
): Promise<Volta> {
  let falhadas = 0;
  for (const [loja, { fundidos, donos }] of pessoas) {
    try {
      await noLote(async (c) => {
        await c.query(SQL_CALCULAR, [loja, opcoes.hoje, opcoes.carrinhoLigado, fundidos, donos]);
        for (const sql of SQL_LIMPAR) await c.query(sql, [loja, opcoes.hoje]);
      });
    } catch (erro) {
      falhadas += 1;
      opcoes.falhou(loja, erro);
    }
  }
  return { lojas: pessoas.size, falhadas };
}
