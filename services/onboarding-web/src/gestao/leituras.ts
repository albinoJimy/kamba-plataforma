/**
 * Como a página dos gestores lê (KAM-651): abre a leitura, que fica na auditoria, e só depois a lê.
 *
 * São dois pedidos e duas transacções, pela razão da revisão `0224`: a base só mostra uma lista a quem a abriu noutra
 * transacção já confirmada. Se a abertura falhar, não há leitura.
 */

import type { Leitura, Linha } from "./textos.ts";

/** Quem está a ler. O código é o da consola: a mesma pessoa não pode contar por duas. */
export interface Gestor {
  readonly pessoa: string;
  readonly perfil: string;
  /** 32 hexadecimais, um por sessão. */
  readonly sessao: string;
}

export type Ler = (lista: Leitura, gestor: Gestor) => Promise<readonly Linha[]>;

/** O que um `pg.Pool` do papel `kamba_gestao` oferece. Cada `query` fora de uma transacção é uma transacção. */
export interface Consultavel {
  query(texto: string, valores: readonly unknown[]): Promise<{ readonly rows: readonly Record<string, unknown>[] }>;
}

export const SQL_ABRIR = "SELECT platform.gestao_leitura_abrir($1, $2, $3) AS chave";
export const SQL_LINHAS = "SELECT platform.gestao_leitura_linhas($1, $2) AS linhas";

export function leiturasDaBase(base: Consultavel): Ler {
  return async (lista, gestor) => {
    const chave = (await base.query(SQL_ABRIR, [gestor.pessoa, lista, gestor.sessao])).rows[0]?.["chave"];
    const linhas = (await base.query(SQL_LINHAS, [lista, chave])).rows[0]?.["linhas"];
    if (!Array.isArray(linhas)) throw new Error("a leitura nao devolveu uma lista");
    return linhas as readonly Linha[];
  };
}
