/** O leitor da folha CSV (KAM-390), sem base de dados: é uma função pura. */

import assert from "node:assert/strict";
import { test } from "node:test";

import {
  BYTES_MAXIMOS_DA_FOLHA,
  LINHAS_MAXIMAS_DA_FOLHA,
  MODELO_DA_FOLHA,
  lerFolha,
  type LeituraDaFolha,
} from "../src/produtos/index.ts";

const MAXIMO = 10_000_000_000n;
const ler = (texto: string): LeituraDaFolha => lerFolha(new TextEncoder().encode(texto), MAXIMO);

function lida(l: LeituraDaFolha): Extract<LeituraDaFolha, { tipo: "lida" }> {
  if (l.tipo !== "lida") assert.fail(`recusada: ${l.motivo}`);
  return l;
}

/** O motivo da única linha de dados. */
function motivo(cabecalho: string, linha: string): string | undefined {
  const l = lida(ler(`${cabecalho}\n${linha}\n`));
  assert.equal(l.linhas.length + l.recusadas.length, 1);
  return l.recusadas[0]?.motivo;
}

test("KAM-390: o modelo publicado le-se sem recusas, com o preco em unidade menor", () => {
  const l = lida(ler(MODELO_DA_FOLHA));
  assert.deepEqual(l.recusadas, []);
  assert.deepEqual(l.linhas, [
    { numero: 2, sku: "ARR-5", nome: "Arroz 5 kg", categoria: "mercearia", preco: { tipo: "fixo", minor: 1_250_000n }, stock: 40 },
    { numero: 3, sku: "BOLO-1", nome: "Bolo de aniversário", categoria: "restauracao", preco: { tipo: "sob_consulta", minor: null } },
  ]);
});

test("KAM-390: o mesmo ficheiro da sempre a mesma leitura", () => {
  assert.deepEqual(ler(MODELO_DA_FOLHA), ler(MODELO_DA_FOLHA));
});

test("KAM-390: celula vazia e coluna ausente sao «nao mexer», e zero e zero", () => {
  assert.deepEqual(lida(ler("sku;stock\nA;0\n")).linhas, [{ numero: 2, sku: "A", stock: 0 }]);
  assert.deepEqual(lida(ler("sku;preco_kz;stock\nA;500;\n")).linhas, [
    { numero: 2, sku: "A", preco: { tipo: "fixo", minor: 50_000n } },
  ]);
  assert.equal(motivo("sku;stock", "A;"), "nada_a_mudar");
});

test("KAM-390: separador, ordem das colunas, aspas, CRLF e linhas em branco", () => {
  const esperado = [{ numero: 2, sku: "A", nome: 'Caixa "grande", 2', stock: 3 }];
  assert.deepEqual(lida(ler('sku,stock,nome\r\nA,3,"Caixa ""grande"", 2"\r\n\r\n')).linhas, esperado);
  assert.deepEqual(lida(ler('SKU;Nome;Stock\nA;"Caixa ""grande"", 2";3')).linhas, esperado);
  assert.deepEqual(lida(ler('sku\tnome\tstock\rA\t"Caixa ""grande"", 2"\t3\r')).linhas, esperado);
});

test("KAM-390: o numero da linha e o do ficheiro, com linhas em branco e celulas partidas pelo meio", () => {
  const l = lida(ler('sku;nome;stock\n\nA;"duas\nlinhas";1\nB;b;x\n'));
  assert.deepEqual(l.recusadas, [
    { numero: 3, sku: "A", motivo: "nome_invalido" },
    { numero: 5, sku: "B", motivo: "stock_invalido" },
  ]);
});

test("KAM-390: o CSV simples do Excel (Windows-1252) le os acentos", () => {
  const bytes = Uint8Array.from([..."sku;nome\nA;Feij"].map((c) => c.charCodeAt(0)).concat(0xe3, 0x6f));
  assert.deepEqual(lida(lerFolha(bytes, MAXIMO)).linhas, [{ numero: 2, sku: "A", nome: "Feijão" }]);
});

test("KAM-390: colunas vazias no fim, de celulas formatadas, nao recusam o ficheiro", () => {
  assert.deepEqual(lida(ler("sku;stock;;\nA;3;;\n")).linhas, [{ numero: 2, sku: "A", stock: 3 }]);
  assert.equal(motivo("sku;stock;", "A;3;x"), "colunas_a_mais");
  assert.equal(ler("sku;;stock\nA;;3\n").tipo, "recusada");
});

test("KAM-390: um sku longo corta-se por caracteres inteiros no relatorio", () => {
  const l = lida(ler(`sku;stock\n${"a".repeat(99)}😀😀;3\n`));
  assert.equal(l.recusadas[0]?.sku, `${"a".repeat(99)}😀`);
});

test("KAM-390: preco com virgula ou ponto recusa-se; o espaco dos milhares le-se", () => {
  for (const mau of ["12,50", "12.500", "-5", "12 50", "abc", "1e3", "0", "000"]) {
    assert.equal(motivo("sku;preco_kz", `A;${mau}`), "preco_invalido", mau);
  }
  for (const bom of ["12500", "12 500", "12\u00a0500"]) {
    assert.deepEqual(lida(ler(`sku;preco_kz\nA;${bom}`)).linhas[0]?.preco, { tipo: "fixo", minor: 1_250_000n }, bom);
  }
  assert.equal(motivo("sku;preco_kz", "A;100000001"), "preco_acima_do_maximo");
  assert.equal(motivo("sku;preco_kz", "A;100000000"), undefined);
});

test("KAM-390: o par modo/preco", () => {
  assert.equal(motivo("sku;preco_tipo;preco_kz", "A;sob_consulta;5"), "preco_em_sob_consulta");
  assert.equal(motivo("sku;preco_tipo;preco_kz", "A;a_partir_de;"), "preco_em_falta");
  assert.equal(motivo("sku;preco_tipo;preco_kz", "A;gratis;5"), "preco_tipo_desconhecido");
});

test("KAM-390: um sku repetido recusa todas as linhas dele, e as outras seguem", () => {
  const l = lida(ler("sku;stock\nA;1\nB;2\nA;3\nC;x\nC;4\n"));
  assert.deepEqual(l.linhas, [{ numero: 3, sku: "B", stock: 2 }]);
  assert.deepEqual(l.recusadas.map((r) => [r.numero, r.motivo]), [
    [2, "sku_repetido"], [4, "sku_repetido"], [5, "sku_repetido"], [6, "sku_repetido"],
  ]);
});

test("KAM-390: as outras recusas de linha", () => {
  assert.equal(motivo("sku;stock", ";3"), "sku_em_falta");
  assert.equal(motivo("sku;stock", "5,60123E+12;3"), "sku_em_notacao_cientifica");
  assert.equal(motivo("sku;stock", `${"x".repeat(101)};3`), "sku_invalido");
  assert.equal(motivo("sku;categoria", "A;carros"), "categoria_desconhecida");
  assert.equal(motivo("sku;stock", "A;3;sobra"), "colunas_a_mais");
  assert.equal(motivo("sku;stock", "A;3;;"), undefined);
  for (const mau of ["-1", "1,5", "5601234567890"]) assert.equal(motivo("sku;stock", `A;${mau}`), "stock_invalido", mau);
});

test("KAM-390: o ficheiro inteiro recusa-se com o motivo", () => {
  const recusa = (l: LeituraDaFolha): unknown => (l.tipo === "recusada" ? l.motivo : l.tipo);
  assert.equal(recusa(lerFolha(new Uint8Array(BYTES_MAXIMOS_DA_FOLHA + 1).fill(65), MAXIMO)), "demasiado_grande");
  assert.equal(recusa(lerFolha(Uint8Array.from([0x50, 0x4b, 3, 4, 0, 0]), MAXIMO)), "nao_e_csv");
  assert.equal(recusa(ler('sku;nome\nA;"aberta\nB;b\n')), "nao_e_csv");
  assert.equal(recusa(ler("nome;stock\nA;1\n")), "sem_sku");
  assert.deepEqual(ler("sku;Stok\nA;1\n"), { tipo: "recusada", motivo: "coluna_desconhecida", coluna: "Stok" });
  assert.equal(recusa(ler("sku;sku\nA;1\n")), "coluna_repetida");
  assert.equal(recusa(ler("sku;stock\n")), "sem_linhas");
  assert.equal(recusa(ler("")), "sem_linhas");
  const muitas = Array.from({ length: LINHAS_MAXIMAS_DA_FOLHA + 1 }, (_, i) => `A${i};1`).join("\n");
  assert.equal(recusa(ler(`sku;stock\n${muitas}`)), "linhas_a_mais");
});

test("KAM-385: o codigo de barras le-se so com a bandeira, sem espacos nem hifenes", () => {
  const comCodigo = (texto: string): LeituraDaFolha => lerFolha(new TextEncoder().encode(texto), MAXIMO, true);
  const folha = "sku;codigo_barras\nA;4 006381-333931\nB;036000291452\n";
  const desligada = ler(folha);
  assert.deepEqual(desligada, { tipo: "recusada", motivo: "coluna_desconhecida", coluna: "codigo_barras" });
  assert.deepEqual(lida(comCodigo(folha)).linhas, [
    { numero: 2, sku: "A", codigoBarras: "4006381333931" },
    { numero: 3, sku: "B", codigoBarras: "036000291452" },
  ]);
  for (const [celula, porque] of [
    ["4006381333930", "codigo_barras_invalido"],
    ["36000291452", "codigo_barras_invalido"],
    ["CAM-1", "codigo_barras_invalido"],
    ["4,00638E+12", "codigo_barras_em_notacao_cientifica"],
    ["", "nada_a_mudar"],
  ]) {
    assert.deepEqual(lida(comCodigo(`sku;codigo_barras\nA;${celula}\n`)).recusadas, [{ numero: 2, sku: "A", motivo: porque }], celula);
  }
});

test("KAM-385: o mesmo codigo em dois produtos recusa os dois, tambem com o zero a frente", () => {
  const texto = "sku;codigo_barras;stock\nA;036000291452;1\nB;0036000291452;2\nC;;3\nD;;4\n";
  const l = lida(lerFolha(new TextEncoder().encode(texto), MAXIMO, true));
  assert.deepEqual(l.recusadas.map((r) => [r.sku, r.motivo]), [["A", "codigo_barras_repetido"], ["B", "codigo_barras_repetido"]]);
  assert.deepEqual(l.linhas.map((x) => x.sku), ["C", "D"]);
});

test("KAM-668: o tipo le-se so com a bandeira, e vem arrumado como na ficha", () => {
  const comTipo = (texto: string): LeituraDaFolha => lerFolha(new TextEncoder().encode(texto), MAXIMO, false, true);
  const folha = "sku;tipo\nA;  Disco   externo \nB;Impressora\n";
  assert.deepEqual(ler(folha), { tipo: "recusada", motivo: "coluna_desconhecida", coluna: "tipo" });
  assert.deepEqual(lida(comTipo(folha)).linhas, [
    { numero: 2, sku: "A", tipo: "Disco externo" },
    { numero: 3, sku: "B", tipo: "Impressora" },
  ]);
  for (const [celula, porque] of [
    ["x".repeat(61), "tipo_invalido"],
    ["Rato 5000 Kz", "tipo_invalido"],
    ["loja.com", "tipo_invalido"],
    ["923 456 789", "tipo_invalido"],
    ["", "nada_a_mudar"],
  ]) {
    assert.deepEqual(lida(comTipo(`sku;tipo\nA;${celula}\n`)).recusadas, [{ numero: 2, sku: "A", motivo: porque }], celula);
  }
});
