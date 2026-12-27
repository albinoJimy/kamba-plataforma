/**
 * A categoria declarada no registo, decidida sem modelo (KAM-531).
 *
 * O motor do KAM-088 só deixa `permitida` o que um classificador leu, e no registo não há classificador: ler
 * por um modelo de fora está fora deste ticket. Sem ele todos os registos iam a uma pessoa, `moda` incluída.
 * Aqui a leitura é uma comparação: **o que o dono escreveu são só termos da lista permitida, e mais nada**.
 * «Roupa e calçado» segue; «roupa e chás para emagrecer» tem palavras que ninguém leu, e vai a uma pessoa.
 * As proibidas e as condicionais já saíram antes, pelas regras: isto nunca desce uma restrição.
 */

import { normalizar, type ClassificadorDeCategorias, type PoliticaCompilada } from "@kamba/core-ts/screening";

/** O que liga dois termos sem dizer o que se vende. */
const LIGACOES = ["e", "loja de", "venda de"].map((l) => normalizar(l).palavras);

/** `true` se o texto inteiro são termos da lista permitida. */
export function soTermosPermitidos(politica: PoliticaCompilada, categoria: string): boolean {
  const termos = politica.entradas.filter((e) => e.decisao === "permitida").flatMap((e) => e.termos.map((t) => t.palavras));
  const escapar = (t: string): string => t.replace(/[^a-z0-9 ]/g, "\\$&");
  const um = `(?:(?:${LIGACOES.join("|")}) )*(?:${termos.map(escapar).join("|")})s?`;
  return new RegExp(`^${um}(?: ${um})*$`).test(normalizar(categoria.slice(0, 200)).palavras);
}

/** A porta do classificador, com a lista fechada. O que ela não conhece levanta: fica `condicional`. */
export function classificadorPelaLista(politica: PoliticaCompilada): ClassificadorDeCategorias {
  return {
    classificar: async ({ categoria_declarada: categoria }) => {
      if (!soTermosPermitidos(politica, categoria)) throw new Error("categoria com termos fora da lista");
      return { decisao: "permitida", confianca: 1 };
    },
  };
}
