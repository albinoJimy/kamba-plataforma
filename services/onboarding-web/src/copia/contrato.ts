/**
 * O que a página da cópia e o lote partilham (KAM-576). Está à parte para o processo da página não carregar o código do
 * lote, que apaga dados.
 */

/** A mesma no AGR, que percebe o pedido, no `onboarding-web`, que serve a página, e no `onboarding-lote`, que a escreve. */
export const VARIAVEL_DA_COPIA = "KAMBA_COPIA_DOS_DADOS";
export const copiaLigada = (env: Readonly<Record<string, string | undefined>>): boolean => env[VARIAVEL_DA_COPIA]?.trim() === "ligada";

/** A `CAMINHO_DA_COPIA` do `core-ts`, por extenso: a borda lê as rotas do texto. O `copia.test.ts` compara as duas. */
export const CAMINHO_DA_PAGINA = "/os-meus-dados";

export type Linhas = readonly Readonly<Record<string, unknown>>[];
export interface CopiaDosDados {
  readonly formato: 1;
  readonly loja: string;
  readonly escrita_em: string;
  readonly contactos: { readonly telefones: readonly string[]; readonly dados: Linhas; readonly moradas: Linhas };
  readonly encomendas: Linhas;
  readonly carrinhos: Linhas;
  readonly orcamentos: Linhas;
  readonly marcacoes: Linhas;
  readonly autorizacoes: Linhas;
  readonly ficheiros: Linhas;
  readonly mensagens: Linhas;
  /** Havia mais mensagens do que as que aqui estão. */
  readonly mensagens_cortadas: boolean;
  readonly nao_incluido: readonly string[];
}

/** A cópia de quem tem esta chave, ou `null`: passou o prazo, houve outra depois, ou nunca existiu. */
export type LerCopia = (chave: string) => Promise<CopiaDosDados | null>;
