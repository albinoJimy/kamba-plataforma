/**
 * O leitor da folha de produtos, preços e stock em CSV (KAM-390).
 *
 * **Puro**: recebe os bytes e devolve as linhas lidas e as recusadas. Não vai à
 * base, não sabe de tenants e não decide se um produto existe — quem aplica as
 * linhas é a importação, uma a uma, cada uma na sua transacção.
 *
 * ## O modelo
 *
 * ```text
 * sku;nome;categoria;preco_tipo;preco_kz;stock
 * ARR-5;Arroz 5 kg;mercearia;fixo;12500;40
 * ```
 *
 * Com a `COM_CODIGO_DE_BARRAS` ligada (KAM-385), aceita-se também a coluna `codigo_barras`.
 *
 * E com a `COM_FICHA_DO_PRODUTO` ligada (KAM-668), a coluna `tipo`: «Portátil», «Impressora». É a
 * característica «Tipo de produto» da ficha, por onde o cliente procura.
 *
 * Só o `sku` é obrigatório, e a ordem das colunas é livre. **Uma célula vazia ou
 * uma coluna ausente quer dizer «não mexer»**, nunca zero: o dono que só quer
 * actualizar o stock manda `sku;stock`, e um stock por preencher não esgota o
 * produto. Uma coluna que não é do modelo recusa o ficheiro inteiro — um
 * `Stok` ignorado em silêncio dizia «importado» sem importar nada.
 *
 * ## O que as folhas de cálculo fazem a um CSV, e como se lê
 *
 * - O Excel em português separa por `;`, porque a vírgula é a decimal. Aceita-se
 *   `;`, `,` e tabulação, e quem decide é a linha do cabeçalho.
 * - O «CSV» simples do Excel sai em Windows-1252, e o «CSV UTF-8» traz BOM.
 *   Tenta-se UTF-8 estrito e, se não for, Windows-1252.
 * - Um código de barras numa célula numérica sai `5,60123E+12`: os algarismos do
 *   fim perderam-se. Esse `sku`, ou esse código, recusa-se, porque dois produtos diferentes
 *   passavam a ter o mesmo.
 *
 * ## O preço escreve-se em Kz inteiros e sai em unidade menor
 *
 * É a regra do painel (`onboarding-web`, `painel/validacao.ts`). Aceita-se o
 * espaço dos milhares (`12 500`) e **recusam-se a vírgula e o ponto**: `12.500`
 * é doze mil e quinhentos numa folha portuguesa e doze e meio numa inglesa, e
 * adivinhar era pôr à venda por mil vezes menos.
 *
 * ## Um `sku` repetido recusa todas as linhas em que aparece
 *
 * O ficheiro diz duas coisas sobre o mesmo produto e nada diz qual vale. Ficar
 * com a primeira (ou a última) era escolher pelo dono em silêncio. O mesmo código de barras em
 * dois produtos recusa os dois, pela mesma razão.
 */

import { CATEGORIAS_DE_PRODUTO, codigoComparavel, eCategoriaDeProduto, lerCodigoDeBarras } from "@kamba/core-ts/trust";

import { PRECO_TIPOS, SOB_CONSULTA, type CategoriaDeProduto, type PrecoTipo } from "./contrato.ts";
import { lerTipo } from "./ficha.ts";

/** As colunas do modelo publicado. *Proposta*. */
export const COLUNAS_DA_FOLHA = ["sku", "nome", "categoria", "preco_tipo", "preco_kz", "stock"] as const;
/** A coluna que só existe com a `COM_CODIGO_DE_BARRAS` (KAM-385). */
export const COLUNA_DO_CODIGO = "codigo_barras";
/** A coluna que só existe com a `COM_FICHA_DO_PRODUTO` (KAM-668). *Proposta*. */
export const COLUNA_DO_TIPO = "tipo";
export type ColunaDaFolha = (typeof COLUNAS_DA_FOLHA)[number] | typeof COLUNA_DO_CODIGO | typeof COLUNA_DO_TIPO;

/** O tecto do ficheiro, em octetos. ***Proposta***: 1 MiB. */
export const BYTES_MAXIMOS_DA_FOLHA = 1024 * 1024;

/** O tecto de linhas de dados. ***Proposta***: 5 000. */
export const LINHAS_MAXIMAS_DA_FOLHA = 5_000;

/** O tecto de um `sku` e de um nome, em caracteres. ***Proposta***. */
export const CARACTERES_MAXIMOS_DO_SKU = 100;
export const CARACTERES_MAXIMOS_DO_NOME = 200;

/** O tecto da quantidade. ***Proposta***: separa um stock de um código de barras na coluna errada. */
export const STOCK_MAXIMO_DA_FOLHA = 1_000_000;

/** Porque se recusa o ficheiro inteiro. Lista fechada. */
export const RECUSAS_DA_FOLHA = [
  "demasiado_grande",
  "nao_e_csv",
  "sem_sku",
  "coluna_desconhecida",
  "coluna_repetida",
  "sem_linhas",
  "linhas_a_mais",
] as const;
export type RecusaDaFolha = (typeof RECUSAS_DA_FOLHA)[number];

/** Porque se recusa uma linha. Lista fechada. */
export const RECUSAS_DA_LINHA = [
  "colunas_a_mais",
  "sku_em_falta",
  "sku_invalido",
  "sku_em_notacao_cientifica",
  "sku_repetido",
  "nome_invalido",
  "categoria_desconhecida",
  "preco_tipo_desconhecido",
  "preco_invalido",
  "preco_acima_do_maximo",
  "preco_em_falta",
  "preco_em_sob_consulta",
  "stock_invalido",
  "codigo_barras_invalido",
  "codigo_barras_em_notacao_cientifica",
  "codigo_barras_repetido",
  "tipo_invalido",
  "nada_a_mudar",
] as const;
export type RecusaDaLinha = (typeof RECUSAS_DA_LINHA)[number];

/** Uma linha lida. O que falta é «não mexer». O preço vem com o modo, ou não vem. */
export interface LinhaDaFolha {
  /** A linha do **ficheiro**, a contar de 1: a que o dono vê na folha de cálculo. */
  readonly numero: number;
  readonly sku: string;
  readonly nome?: string;
  readonly categoria?: CategoriaDeProduto;
  readonly preco?: { readonly tipo: PrecoTipo; readonly minor: bigint | null };
  readonly stock?: number;
  readonly codigoBarras?: string;
  /** KAM-668: já arrumado como característica da ficha. */
  readonly tipo?: string;
}

export interface LinhaRecusada {
  readonly numero: number;
  readonly sku: string | null;
  readonly motivo: RecusaDaLinha;
}

export type LeituraDaFolha =
  | { readonly tipo: "recusada"; readonly motivo: RecusaDaFolha; readonly coluna?: string }
  | {
      readonly tipo: "lida";
      readonly linhas: readonly LinhaDaFolha[];
      readonly recusadas: readonly LinhaRecusada[];
    };

/** Corta por caracteres inteiros: meio par UTF-16 não entra num `jsonb`. */
function cortar(texto: string, maximo: number): string {
  return Array.from(texto).slice(0, maximo).join("");
}

/** Um número que a folha de cálculo encurtou: os algarismos do fim perderam-se. */
const EM_NOTACAO_CIENTIFICA = /^\d+([.,]\d+)?E\+?\d+$/i;

/** Lê a folha. `precoMaximoMinor` é o do painel (`PAINEL_PRECO_MAXIMO_KZ`). */
export function lerFolha(bytes: Uint8Array, precoMaximoMinor: bigint, codigoDeBarras = false, comTipo = false): LeituraDaFolha {
  if (bytes.byteLength > BYTES_MAXIMOS_DA_FOLHA) return { tipo: "recusada", motivo: "demasiado_grande" };
  const texto = descodificar(bytes);
  if (texto === null) return { tipo: "recusada", motivo: "nao_e_csv" };
  const registos = registosDoCsv(texto);
  if (registos === null) return { tipo: "recusada", motivo: "nao_e_csv" };

  const [cabecalho, ...dados] = registos;
  if (cabecalho === undefined) return { tipo: "recusada", motivo: "sem_linhas" };
  const aceites: readonly string[] = [...COLUNAS_DA_FOLHA, ...(codigoDeBarras ? [COLUNA_DO_CODIGO] : []), ...(comTipo ? [COLUNA_DO_TIPO] : [])];
  const colunas: ColunaDaFolha[] = [];
  // Uma folha com células formatadas à direita sai com `;;` no fim. Um valor por
  // baixo de um cabeçalho vazio recusa-se na linha (`colunas_a_mais`).
  const nomeadas = cabecalho.celulas.slice(0, cabecalho.celulas.findLastIndex((c) => c.trim() !== "") + 1);
  for (const celula of nomeadas) {
    const nome = celula.trim().toLowerCase();
    if (!aceites.includes(nome)) {
      return { tipo: "recusada", motivo: "coluna_desconhecida", coluna: cortar(celula.trim(), 40) };
    }
    if (colunas.includes(nome as ColunaDaFolha)) return { tipo: "recusada", motivo: "coluna_repetida", coluna: nome };
    colunas.push(nome as ColunaDaFolha);
  }
  if (!colunas.includes("sku")) return { tipo: "recusada", motivo: "sem_sku" };
  if (dados.length === 0) return { tipo: "recusada", motivo: "sem_linhas" };
  if (dados.length > LINHAS_MAXIMAS_DA_FOLHA) return { tipo: "recusada", motivo: "linhas_a_mais" };

  const vezes = new Map<string, number>();
  const vezesDoCodigo = new Map<string, number>();
  const lidas = dados.map((registo) => {
    const valores: Partial<Record<ColunaDaFolha, string>> = {};
    colunas.forEach((coluna, i) => {
      const valor = (registo.celulas[i] ?? "").trim();
      if (valor !== "") valores[coluna] = valor;
    });
    // Conta-se antes de validar: uma linha recusada por outra razão continua a
    // contradizer a linha boa com o mesmo `sku`.
    if (valores.sku !== undefined) vezes.set(valores.sku, (vezes.get(valores.sku) ?? 0) + 1);
    const codigo = lerCodigoDeBarras(valores.codigo_barras ?? "");
    const comparavel = codigo === null ? "" : codigoComparavel(codigo);
    if (codigo !== null) vezesDoCodigo.set(comparavel, (vezesDoCodigo.get(comparavel) ?? 0) + 1);
    return { numero: registo.numero, valores, comparavel, aMais: registo.celulas.slice(colunas.length).some((c) => c.trim() !== "") };
  });

  const linhas: LinhaDaFolha[] = [];
  const recusadas: LinhaRecusada[] = [];
  for (const { numero, valores, comparavel, aMais } of lidas) {
    const repetido = valores.sku !== undefined && (vezes.get(valores.sku) ?? 0) > 1;
    const codigoRepetido = (vezesDoCodigo.get(comparavel) ?? 0) > 1;
    const lida = aMais
      ? "colunas_a_mais"
      : repetido
        ? "sku_repetido"
        : codigoRepetido
          ? "codigo_barras_repetido"
          : lerLinha(numero, valores, precoMaximoMinor);
    if (typeof lida === "string") {
      recusadas.push({ numero, sku: valores.sku === undefined ? null : cortar(valores.sku, CARACTERES_MAXIMOS_DO_SKU), motivo: lida });
    } else {
      linhas.push(lida);
    }
  }
  return { tipo: "lida", linhas, recusadas };
}

function lerLinha(
  numero: number,
  v: Readonly<Partial<Record<ColunaDaFolha, string>>>,
  precoMaximoMinor: bigint,
): LinhaDaFolha | RecusaDaLinha {
  if (v.sku === undefined) return "sku_em_falta";
  if (EM_NOTACAO_CIENTIFICA.test(v.sku)) return "sku_em_notacao_cientifica";
  if (v.sku.length > CARACTERES_MAXIMOS_DO_SKU || TEM_CONTROLO.test(v.sku)) return "sku_invalido";
  if (v.nome !== undefined && (v.nome.length > CARACTERES_MAXIMOS_DO_NOME || TEM_CONTROLO.test(v.nome))) {
    return "nome_invalido";
  }
  const categoria = v.categoria?.toLowerCase();
  if (categoria !== undefined && !eCategoriaDeProduto(categoria)) return "categoria_desconhecida";

  const preco = lerPreco(v.preco_tipo?.toLowerCase(), v.preco_kz, precoMaximoMinor);
  if (typeof preco === "string") return preco;

  let stock: number | undefined;
  if (v.stock !== undefined) {
    const inteiro = inteiroDe(v.stock);
    if (inteiro === null || inteiro > BigInt(STOCK_MAXIMO_DA_FOLHA)) return "stock_invalido";
    stock = Number(inteiro);
  }
  let codigoBarras: string | undefined;
  if (v.codigo_barras !== undefined) {
    if (EM_NOTACAO_CIENTIFICA.test(v.codigo_barras)) return "codigo_barras_em_notacao_cientifica";
    codigoBarras = lerCodigoDeBarras(v.codigo_barras) ?? undefined;
    if (codigoBarras === undefined) return "codigo_barras_invalido";
  }
  const tipo = v.tipo === undefined ? undefined : lerTipo(v.tipo);
  if (tipo === null) return "tipo_invalido";
  const mudancas = [v.nome, categoria, preco ?? undefined, stock, codigoBarras, tipo];
  if (mudancas.every((m) => m === undefined)) return "nada_a_mudar";
  return {
    numero,
    sku: v.sku,
    ...(v.nome === undefined ? {} : { nome: v.nome }),
    ...(categoria === undefined ? {} : { categoria }),
    ...(preco === null ? {} : { preco }),
    ...(stock === undefined ? {} : { stock }),
    ...(codigoBarras === undefined ? {} : { codigoBarras }),
    ...(tipo === undefined ? {} : { tipo }),
  };
}

/** O par modo/preço. Um preço sem modo é `fixo`; `null` quando não vem nenhum dos dois. */
function lerPreco(
  tipo: string | undefined,
  kz: string | undefined,
  maximoMinor: bigint,
): NonNullable<LinhaDaFolha["preco"]> | RecusaDaLinha | null {
  if (tipo === undefined && kz === undefined) return null;
  const modo = tipo ?? "fixo";
  if (!(PRECO_TIPOS as readonly string[]).includes(modo)) return "preco_tipo_desconhecido";
  if (modo === SOB_CONSULTA) return kz === undefined ? { tipo: SOB_CONSULTA, minor: null } : "preco_em_sob_consulta";
  if (kz === undefined) return "preco_em_falta";
  const inteiro = inteiroDe(kz);
  if (inteiro === null || inteiro === 0n) return "preco_invalido"; // KAM-630: zero não é um preço
  const minor = inteiro * 100n;
  if (minor > maximoMinor) return "preco_acima_do_maximo";
  return { tipo: modo as PrecoTipo, minor };
}

/** Um inteiro não negativo, com ou sem o espaço dos milhares. O resto é `null`. */
function inteiroDe(texto: string): bigint | null {
  if (!/^(\d{1,15}|\d{1,3}([ \u00a0\u202f]\d{3}){1,4})$/.test(texto)) return null;
  return BigInt(texto.replace(/\D/g, ""));
}

/** Caracteres de controlo, incluindo a mudança de linha dentro de uma célula. */
const TEM_CONTROLO = /[\u0000-\u001f\u007f-\u009f]/;

/** O texto do ficheiro, ou `null` se não é texto. Um `.xlsx` é um ZIP e tem octetos nulos. */
export function descodificar(bytes: Uint8Array): string | null {
  if (bytes.includes(0)) return null;
  try {
    // O `TextDecoder` tira o BOM sozinho.
    return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    return new TextDecoder("windows-1252").decode(bytes);
  }
}

export interface Registo {
  readonly numero: number;
  readonly celulas: readonly string[];
}

/**
 * Os registos do CSV (RFC 4180), sem as linhas em branco, ou `null` se umas aspas
 * ficam por fechar: daí em diante o ficheiro inteiro era uma célula só.
 */
export function registosDoCsv(texto: string): Registo[] | null {
  const separador = separadorDe(texto);
  const registos: Registo[] = [];
  let celulas: string[] = [];
  let celula = "";
  let entreAspas = false;
  let linha = 1;
  let inicio = 1;
  const fechar = (): void => {
    celulas.push(celula);
    if (celulas.some((c) => c.trim() !== "")) registos.push({ numero: inicio, celulas });
    celulas = [];
    celula = "";
  };
  for (let i = 0; i < texto.length; i++) {
    const c = texto[i]!;
    const fimDeLinha = c === "\n" || (c === "\r" && texto[i + 1] !== "\n");
    if (fimDeLinha) linha++;
    if (entreAspas) {
      if (c !== '"') celula += c;
      else if (texto[i + 1] === '"') {
        celula += '"';
        i++;
      } else entreAspas = false;
    } else if (c === '"' && celula.trim() === "") {
      celula = "";
      entreAspas = true;
    } else if (c === separador) {
      celulas.push(celula);
      celula = "";
    } else if (fimDeLinha) {
      fechar();
      inicio = linha;
    } else if (c !== "\r") {
      celula += c;
    }
  }
  if (entreAspas) return null;
  fechar();
  return registos;
}

/** O separador que mais aparece no cabeçalho; sem nenhum, a folha tem uma coluna. */
export function separadorDe(texto: string): string {
  const cabecalho = texto.trimStart().split(/[\r\n]/, 1)[0]!;
  const conta = (s: string): number => cabecalho.split(s).length;
  return [";", ",", "\t"].reduce((a, b) => (conta(b) > conta(a) ? b : a));
}

/** O modelo que o painel dá a descarregar. Com BOM, para o Excel ler os acentos. */
export const MODELO_DA_FOLHA =
  `\ufeff${COLUNAS_DA_FOLHA.join(";")}\r\n` +
  "ARR-5;Arroz 5 kg;mercearia;fixo;12500;40\r\n" +
  "BOLO-1;Bolo de aniversário;restauracao;sob_consulta;;\r\n";

/** As categorias que a coluna aceita, para o texto de ajuda do painel. */
export const CATEGORIAS_DA_FOLHA: readonly string[] = CATEGORIAS_DE_PRODUTO;
