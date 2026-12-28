/**
 * O que mudou entre a versão que o dono aceitou e a que está em vigor (KAM-444), linha a linha.
 *
 * Compara linhas com texto: uma linha em branco a mais não é uma mudança. Uma linha reescrita sai como uma
 * tirada e uma nova, com os dois textos inteiros, e quem lê vê a diferença sem confiar num resumo nosso.
 */

export interface Mudanca {
  readonly o: "nova" | "tirada";
  readonly texto: string;
}

/** Quantas comparações se fazem no máximo. Acima disso, o meio inteiro sai como trocado: mostra-se a mais, nunca a menos. */
const COMPARACOES_MAXIMAS = 250_000;

const linhasDe = (texto: string): string[] => texto.split("\n").map((l) => l.trimEnd()).filter((l) => l.trim() !== "");

export function mudancas(antes: string, agora: string): readonly Mudanca[] {
  let [a, b] = [linhasDe(antes), linhasDe(agora)];
  let inicio = 0;
  while (inicio < a.length && inicio < b.length && a[inicio] === b[inicio]) inicio += 1;
  let fim = 0;
  while (fim < a.length - inicio && fim < b.length - inicio && a[a.length - 1 - fim] === b[b.length - 1 - fim]) fim += 1;
  [a, b] = [a.slice(inicio, a.length - fim), b.slice(inicio, b.length - fim)];
  const tirada = (texto: string): Mudanca => ({ o: "tirada", texto });
  const nova = (texto: string): Mudanca => ({ o: "nova", texto });
  if (a.length * b.length > COMPARACOES_MAXIMAS) return [...a.map(tirada), ...b.map(nova)];

  // `comuns[i][j]`: quantas linhas têm em comum, pela ordem, o que falta de `a` a partir de `i` e de `b` a partir de `j`.
  const comuns = Array.from({ length: a.length + 1 }, () => new Uint32Array(b.length + 1));
  const em = (i: number, j: number): number => comuns[i]?.[j] ?? 0;
  for (let i = a.length - 1; i >= 0; i -= 1) {
    for (let j = b.length - 1; j >= 0; j -= 1) {
      (comuns[i] as Uint32Array)[j] = a[i] === b[j] ? em(i + 1, j + 1) + 1 : Math.max(em(i + 1, j), em(i, j + 1));
    }
  }
  const saida: Mudanca[] = [];
  let [i, j] = [0, 0];
  while (i < a.length || j < b.length) {
    if (i < a.length && j < b.length && a[i] === b[j]) [i, j] = [i + 1, j + 1];
    else if (j >= b.length || (i < a.length && em(i + 1, j) >= em(i, j + 1))) saida.push(tirada(a[i++] as string));
    else saida.push(nova(b[j++] as string));
  }
  return saida;
}
