/**
 * A leitura das definições de uma loja (KAM-425).
 *
 * ```text
 * sem linha, ou valor nulo               a omissão do catálogo
 * valor gravado que o catálogo aceita    esse valor
 * valor gravado que já não aceita        a omissão, e `foraDoCatalogo: true`
 * a base falha                           levanta
 * ```
 *
 * O terceiro caso existe porque os limites podem apertar depois de a loja ter
 * gravado: usar o valor antigo era aplicar um que hoje se recusa, e levantar
 * parava a loja. Quem lê regista-o.
 *
 * **Corre na transacção de quem chama**, já com o tenant no contexto
 * (`tenant_guard`): a RLS da tabela é a segunda barreira, e o `tenant_id = $1` a
 * primeira. Não há cache: uma alteração vale no pedido seguinte.
 */

import { CATALOGO, type Definicao, type ValorDaDefinicao, valorAceite } from "./catalogo.ts";

/** O mínimo de um cliente SQL de que este módulo depende. */
export interface ClienteDasDefinicoes {
  query(
    sql: string,
    parametros?: readonly unknown[],
  ): Promise<{ readonly rows: readonly Readonly<Record<string, unknown>>[] }>;
}

/** Uma definição, como vale para a loja agora. */
export interface DefinicaoDaLoja {
  readonly chave: string;
  /** O que se aplica: o da loja, ou a omissão. */
  readonly valor: ValorDaDefinicao;
  /** A versão da última linha gravada, ou 0. Quem altera devolve-a. */
  readonly versao: number;
  /** `true` se o valor foi escolhido pela loja. */
  readonly daLoja: boolean;
  /** `true` se há um valor gravado que o catálogo já não aceita. */
  readonly foraDoCatalogo: boolean;
}

/**
 * A versão mais alta de cada chave pedida.
 *
 * Por `LATERAL` e não por `DISTINCT ON`: cada chave é uma descida no índice da
 * chave primária, por mais versões que a loja tenha gravado.
 */
export const SQL_LER_DEFINICOES = `
  SELECT k.chave, s.versao, s.valor
    FROM unnest($2::text[]) AS k(chave)
    CROSS JOIN LATERAL (
      SELECT versao, valor
        FROM platform.tenant_settings
       WHERE tenant_id = $1 AND chave = k.chave
       ORDER BY versao DESC
       LIMIT 1
    ) s
`;

/** O que vale para uma definição, dada a última linha dela (ou nenhuma). */
export function resolver(
  definicao: Definicao,
  linha: { readonly versao: number; readonly valor: unknown } | undefined,
): DefinicaoDaLoja {
  const gravado = linha?.valor ?? null;
  const daLoja = valorAceite(definicao, gravado);
  return {
    chave: definicao.chave,
    valor: daLoja ? gravado : definicao.omissao,
    versao: linha?.versao ?? 0,
    daLoja,
    foraDoCatalogo: gravado !== null && !daLoja,
  };
}

/** As definições pedidas (todas, por omissão), pela ordem em que se pedem. */
export async function lerDefinicoes(
  cliente: ClienteDasDefinicoes,
  tenantId: string,
  definicoes: readonly Definicao[] = CATALOGO,
): Promise<readonly DefinicaoDaLoja[]> {
  const { rows } = await cliente.query(SQL_LER_DEFINICOES, [tenantId, definicoes.map((d) => d.chave)]);
  const porChave = new Map(rows.map((l) => [String(l["chave"]), { versao: Number(l["versao"]), valor: l["valor"] }]));
  return definicoes.map((d) => resolver(d, porChave.get(d.chave)));
}
