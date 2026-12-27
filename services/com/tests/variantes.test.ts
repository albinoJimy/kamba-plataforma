/**
 * As variantes de um produto (KAM-389): o que se aceita do que o dono escreve, e como se chamam as combinações.
 *
 * O que se grava, se vende e se recusa mede-se contra a base, em `db/tests_entrada/test_variantes.py`.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import { arrumarVariantes, chaveSimples, type GravacaoDeVariantes, LIMITES_DAS_VARIANTES } from "../src/produtos/index.ts";

type Combinacao = GravacaoDeVariantes["combinacoes"][number];
const venda = (...valores: string[]): Combinacao => ({ valores, stock: 1, precoMinor: null });
const pedido = (campos: Partial<GravacaoDeVariantes> = {}): GravacaoDeVariantes => ({
  sku: "POLO",
  nome: "Polo",
  eixos: [{ nome: "Cor", valores: ["Azul céu", "preto"] }, { nome: "Tamanho", valores: ["M", "42"] }],
  combinacoes: [venda("azul céu", "M"), venda("preto", "42")],
  versao: "v",
  ...campos,
});
const umEixo = (valores: readonly string[], nome = "Cor"): Partial<GravacaoDeVariantes> => ({
  eixos: [{ nome, valores }],
  combinacoes: valores.slice(0, 1).map((v) => venda(v)),
});

test("o código e o nome de cada combinação saem dos valores", () => {
  const arrumadas = arrumarVariantes(pedido({ nome: "  Polo   clássico " }));
  assert.ok(typeof arrumadas !== "string", String(arrumadas));
  assert.deepEqual(
    arrumadas.combinacoes.map((c) => [c.sku, c.nome]),
    [["POLO-azul-ceu-m", "Polo clássico (Azul céu, M)"], ["POLO-preto-42", "Polo clássico (preto, 42)"]],
  );
  assert.deepEqual(arrumadas.eixos.map((e) => [e.chave, e.valores.map((v) => v.chave)]), [["cor", ["azul-ceu", "preto"]], ["tamanho", ["m", "42"]]]);
});

test("a forma simples distingue o que o cliente distingue", () => {
  for (const [texto, chave] of [["Azul-Céu", "azul-ceu"], ["42.5", "42-5"], ["42½", "42-1-2"], ["P+", "p-mais"], ["1ª", "1a"], ["½", "1-2"]] as const) {
    assert.equal(chaveSimples(texto), chave);
  }
});

for (const [campo, porque, campos] of [
  ["nome", "sem nome", { nome: "  " }],
  ["nome", "nome comprido", { nome: "a".repeat(LIMITES_DAS_VARIANTES.nome + 1) }],
  ["eixos", "quatro eixos", { eixos: ["a", "b", "c", "d"].map((nome) => ({ nome, valores: ["x"] })), combinacoes: [venda("x", "x", "x", "x")] }],
  ["eixos", "dois eixos com o mesmo nome", { eixos: [{ nome: "Cor", valores: ["x"] }, { nome: "côr", valores: ["y"] }], combinacoes: [venda("x", "y")] }],
  ["eixos", "eixo com dois pontos", umEixo(["x"], "Cor: azul")],
  ["valores", "eixo sem valores", { eixos: [{ nome: "Cor", valores: [] }], combinacoes: [venda("x")] }],
  ["valores", "trinta e um valores", umEixo(Array.from({ length: 31 }, (_, i) => `v${i}`))],
  ["valores", "dois valores iguais", umEixo(["Azul", "azul"])],
  ["valores", "valor comprido", umEixo(["a".repeat(21)])],
  ["valores", "um preço", umEixo(["5000"])],
  ["valores", "um preço com milhares", umEixo(["5.000"])],
  ["valores", "um preço com moeda", umEixo(["50 Kz"])],
  ["valores", "parênteses, que juntam os valores no nome", umEixo(["azul (claro)"])],
  ["valores", "só sinais", umEixo(["--"])],
  ["combinacoes", "eixos sem combinações", { combinacoes: [] }],
  ["combinacoes", "combinações sem eixos", { eixos: [] }],
  ["combinacoes", "um valor que não é do eixo", { combinacoes: [venda("verde", "M")] }],
  ["combinacoes", "um valor a menos", { combinacoes: [venda("preto")] }],
  ["stock", "stock negativo", { combinacoes: [{ ...venda("preto", "M"), stock: -1 }] }],
  ["stock", "stock com vírgula", { combinacoes: [{ ...venda("preto", "M"), stock: 1.5 }] }],
  ["preco", "preço zero", { combinacoes: [{ ...venda("preto", "M"), precoMinor: 0n }] }],
  ["sku", "a mesma combinação duas vezes", { combinacoes: [venda("preto", "M"), venda("Preto", "m")] }],
  ["sku", "código comprido", { sku: "A".repeat(60) }],
  ["sku", "código com espaços", { sku: "POLO A" }],
] as readonly [string, string, Partial<GravacaoDeVariantes>][]) {
  test(`recusa-se: ${porque}`, () => assert.equal(arrumarVariantes(pedido(campos)), campo));
}

test("os limites cabem", () => {
  const valores = (n: number, letra: string): string[] => Array.from({ length: n }, (_, i) => `${letra}${i}`);
  const eixos = [{ nome: "Cor", valores: valores(10, "c") }, { nome: "Tamanho", valores: valores(11, "t") }];
  const todas = eixos[0]!.valores.flatMap((c) => eixos[1]!.valores.map((t) => venda(c, t)));
  assert.equal(typeof arrumarVariantes(pedido({ eixos, combinacoes: todas.slice(0, 100) })), "object");
  assert.equal(arrumarVariantes(pedido({ eixos, combinacoes: todas.slice(0, 101) })), "combinacoes");
  assert.equal(typeof arrumarVariantes(pedido({ eixos: [], combinacoes: [] })), "object");
});

test("dois conjuntos de valores com o mesmo código recusam-se", () => {
  const eixos = [{ nome: "Cor", valores: ["a-b", "a"] }, { nome: "Tamanho", valores: ["c", "b-c"] }];
  assert.equal(arrumarVariantes(pedido({ eixos, combinacoes: [venda("a-b", "c"), venda("a", "b-c")] })), "sku");
});
