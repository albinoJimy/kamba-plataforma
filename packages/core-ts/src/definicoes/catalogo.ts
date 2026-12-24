/**
 * O catálogo das definições da loja (KAM-425).
 *
 * A fonte é `policy/definicoes_da_loja.yaml`; isto é a cópia que o COM (a recusa
 * de uma escrita fora do catálogo), o painel e os leitores em TypeScript usam. O
 * `libs/py-core/tests/test_definicoes_da_loja.py` recusa esta cópia se divergir,
 * como recusa a de Python.
 *
 * **Uma definição nova** é uma entrada no YAML, outra aqui e outra em Python, com
 * o leitor dela no mesmo PR. Não pede migração, rota nem página: o COM e o painel
 * servem o que estiver no catálogo.
 */

/** A versão do catálogo, a do ficheiro da política. */
export const VERSAO_DO_CATALOGO = "1.2.0";

/** O valor de uma definição: sim ou não, um inteiro, ou o código de uma opção. */
export type ValorDaDefinicao = boolean | number | string;

export type Definicao =
  | { readonly chave: string; readonly tipo: "booleano"; readonly omissao: boolean }
  | {
      readonly chave: string;
      readonly tipo: "inteiro";
      readonly unidade: string;
      readonly omissao: number;
      readonly minimo: number;
      readonly maximo: number;
    }
  | {
      readonly chave: string;
      readonly tipo: "escolha";
      readonly omissao: string;
      readonly opcoes: readonly string[];
    };

/** Os minutos sem o dono escrever que devolvem a conversa ao Assistente (`docs/tecnica/01` §10.2). */
export const SILENCIO_DO_DONO = {
  chave: "atendimento.silencio_dono_min",
  tipo: "inteiro",
  unidade: "minutos",
  omissao: 30,
  minimo: 5,
  maximo: 240,
} as const satisfies Definicao;

/** Se a loja lembra as marcações ao cliente (KAM-438). */
export const LEMBRAR_MARCACOES = {
  chave: "lembretes.marcacao",
  tipo: "booleano",
  omissao: true,
} as const satisfies Definicao;

/** Quantas horas antes da marcação sai o lembrete (KAM-438). */
export const ANTECEDENCIA_DO_LEMBRETE = {
  chave: "lembretes.marcacao_antecedencia_h",
  tipo: "inteiro",
  unidade: "horas",
  omissao: 24,
  minimo: 2,
  maximo: 72,
} as const satisfies Definicao;

/** Quantos dias se guarda o carrinho que o cliente deixou a meio (KAM-393). */
export const CARRINHO_GUARDAR_DIAS = {
  chave: "carrinho.guardar_dias",
  tipo: "inteiro",
  unidade: "dias",
  omissao: 7,
  minimo: 1,
  maximo: 30,
} as const satisfies Definicao;

/** Se a loja lembra ao cliente o carrinho que ele deixou (KAM-393). */
export const CARRINHO_LEMBRAR = {
  chave: "carrinho.lembrar",
  tipo: "booleano",
  omissao: true,
} as const satisfies Definicao;

/** Quantos minutos sem o cliente escrever até ao lembrete do carrinho (KAM-393). */
export const CARRINHO_LEMBRAR_APOS = {
  chave: "carrinho.lembrar_apos_min",
  tipo: "inteiro",
  unidade: "minutos",
  omissao: 120,
  minimo: 60,
  maximo: 720,
} as const satisfies Definicao;

/** Todas, pela ordem da política. */
export const CATALOGO: readonly Definicao[] = [
  SILENCIO_DO_DONO,
  LEMBRAR_MARCACOES,
  ANTECEDENCIA_DO_LEMBRETE,
  CARRINHO_GUARDAR_DIAS,
  CARRINHO_LEMBRAR,
  CARRINHO_LEMBRAR_APOS,
];

/** A definição com esta chave, ou `undefined` se não está no catálogo. */
export function definicaoDe(chave: string, catalogo: readonly Definicao[] = CATALOGO): Definicao | undefined {
  return catalogo.find((d) => d.chave === chave);
}

/** `true` se o valor é do tipo da definição e cabe nos limites dela. */
export function valorAceite(definicao: Definicao, valor: unknown): valor is ValorDaDefinicao {
  switch (definicao.tipo) {
    case "booleano":
      return typeof valor === "boolean";
    case "inteiro":
      return (
        typeof valor === "number" &&
        Number.isInteger(valor) &&
        valor >= definicao.minimo &&
        valor <= definicao.maximo
      );
    case "escolha":
      return typeof valor === "string" && definicao.opcoes.includes(valor);
  }
}
