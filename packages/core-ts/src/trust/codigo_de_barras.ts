/** O código de barras de um produto (KAM-385): a mesma regra do `CHECK` da revisão `0149`. */

/**
 * Os algarismos do código que o dono escreveu, sem os espaços nem os hífenes, ou `null` se não é um
 * código de barras: 8, 12, 13 ou 14 algarismos (GTIN), com o de controlo certo.
 */
export function lerCodigoDeBarras(texto: string): string | null {
  const codigo = texto.replace(/[\s-]/g, "");
  if (!/^(\d{8}|\d{12,14})$/.test(codigo) || /^0+$/.test(codigo)) return null;
  // Da direita para a esquerda, os pesos são 1 e 3.
  const soma = [...codigo].reverse().reduce((total, c, i) => total + Number(c) * (i % 2 === 0 ? 1 : 3), 0);
  return soma % 10 === 0 ? codigo : null;
}

/** A forma em que dois códigos se comparam: um leitor lê doze algarismos e outro treze, com um zero à frente. */
export function codigoComparavel(codigo: string): string {
  return codigo.padStart(14, "0");
}
