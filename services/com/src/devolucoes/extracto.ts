/**
 * A leitura do extracto do banco que o dono carrega (KAM-404), sem base.
 *
 * ```text
 * data;valor_kz;referencia
 * 24/12/2026;12500,00;TRF000123
 * ```
 *
 * O formato é **nosso** e não o de um banco: não há fonte confirmada para as
 * exportações dos bancos angolanos. O dono copia três colunas para o modelo.
 *
 * ## Sem nomes de pessoas
 *
 * A descrição de um extracto traz quem transferiu. Uma coluna que não conhecemos
 * recusa o ficheiro, e uma referência com um nome, um telefone ou um IBAN recusa a linha
 * (`referenciaServe`). O motivo leva o número da linha e nunca o que lá estava escrito.
 *
 * shortcut: passam um nome de três letras colado a um número (`ANA-12`) e uma palavra de
 * oito letras com a forma de um número de encomenda; rever quando houver exportações
 * reais de bancos no Piloto.
 */

import { eNumeroPublico } from "../orders/index.ts";
import { descodificar, registosDoCsv, separadorDe } from "../produtos/index.ts";

export const COLUNAS_DO_EXTRACTO = ["data", "valor_kz", "referencia"] as const;
type Coluna = (typeof COLUNAS_DO_EXTRACTO)[number];

/** O maior ficheiro, em octetos. ***Proposta***: folgado para as linhas máximas. */
export const BYTES_MAXIMOS_DO_EXTRACTO = 256 * 1024;

/** As linhas de um ficheiro. ***Proposta***: um mês de uma loja do Piloto. */
export const LINHAS_MAXIMAS_DO_EXTRACTO = 2_000;

export const REFERENCIA_MAXIMA = 40;

/** Porque se recusa o ficheiro inteiro. Nada se grava. */
export const RECUSAS_DO_EXTRACTO = [
  "demasiado_grande",
  "nao_e_csv",
  "coluna_desconhecida",
  "coluna_repetida",
  "coluna_em_falta",
  "sem_linhas",
  "linhas_a_mais",
] as const;
export type RecusaDoExtracto = (typeof RECUSAS_DO_EXTRACTO)[number];

/** Porque se recusa uma linha. As outras entram. */
export const RECUSAS_DA_ENTRADA = [
  "colunas_a_mais",
  "data_invalida",
  "data_no_futuro",
  "valor_invalido",
  "valor_de_saida",
  "referencia_invalida",
] as const;
export type RecusaDaEntrada = (typeof RECUSAS_DA_ENTRADA)[number];

/** Uma entrada, com a data em `AAAA-MM-DD`. */
export interface EntradaLida {
  readonly data: string;
  readonly valorMinor: bigint;
  readonly referencia: string;
  /** A posição entre as linhas iguais do ficheiro: duas transferências iguais no mesmo dia são duas. */
  readonly ordem: number;
}

export type LeituraDoExtracto =
  | {
      readonly tipo: "lido";
      readonly entradas: readonly EntradaLida[];
      readonly recusadas: readonly { readonly numero: number; readonly motivo: RecusaDaEntrada }[];
    }
  | { readonly tipo: "recusado"; readonly motivo: RecusaDoExtracto; readonly coluna?: string };

/** O modelo que o painel dá a descarregar. Com BOM, para o Excel o abrir em colunas. */
export const MODELO_DO_EXTRACTO =
  `\ufeff${COLUNAS_DO_EXTRACTO.join(";")}\r\n` + "24/12/2026;12500,00;TRF000123\r\n";

/** Lê o ficheiro. `hoje` é a data em Luanda, em `AAAA-MM-DD`. */
export function lerExtracto(bytes: Uint8Array, hoje: string): LeituraDoExtracto {
  if (bytes.byteLength > BYTES_MAXIMOS_DO_EXTRACTO) return { tipo: "recusado", motivo: "demasiado_grande" };
  const texto = descodificar(bytes);
  const registos = texto === null ? null : registosDoCsv(texto);
  if (registos === null) return { tipo: "recusado", motivo: "nao_e_csv" };

  const [cabecalho, ...dados] = registos;
  if (cabecalho === undefined) return { tipo: "recusado", motivo: "sem_linhas" };
  const colunas: Coluna[] = [];
  const nomeadas = cabecalho.celulas.slice(0, cabecalho.celulas.findLastIndex((c) => c.trim() !== "") + 1);
  for (const celula of nomeadas) {
    const nome = celula.trim().toLowerCase();
    if (!(COLUNAS_DO_EXTRACTO as readonly string[]).includes(nome)) {
      return { tipo: "recusado", motivo: "coluna_desconhecida", coluna: Array.from(celula.trim()).slice(0, 40).join("") };
    }
    if (colunas.includes(nome as Coluna)) return { tipo: "recusado", motivo: "coluna_repetida", coluna: nome };
    colunas.push(nome as Coluna);
  }
  const emFalta = COLUNAS_DO_EXTRACTO.find((c) => !colunas.includes(c));
  if (emFalta !== undefined) return { tipo: "recusado", motivo: "coluna_em_falta", coluna: emFalta };
  if (dados.length === 0) return { tipo: "recusado", motivo: "sem_linhas" };
  if (dados.length > LINHAS_MAXIMAS_DO_EXTRACTO) return { tipo: "recusado", motivo: "linhas_a_mais" };

  const entradas: EntradaLida[] = [];
  const recusadas: { numero: number; motivo: RecusaDaEntrada }[] = [];
  const iguais = new Map<string, number>();
  const comVirgulas = separadorDe(texto!) === ",";
  for (const { numero, celulas } of dados) {
    const valor = (coluna: Coluna): string => (celulas[colunas.indexOf(coluna)] ?? "").trim();
    const lida = celulas.slice(colunas.length).some((c) => c.trim() !== "")
      ? "colunas_a_mais"
      : comVirgulas && partidoPelaVirgula(celulas, colunas.indexOf("valor_kz"))
      ? "valor_invalido"
      : lerEntrada(valor("data"), valor("valor_kz"), valor("referencia"), hoje);
    if (typeof lida === "string") {
      recusadas.push({ numero, motivo: lida });
      continue;
    }
    const chave = `${lida.data}|${lida.valorMinor}|${lida.referencia}`;
    const ordem = (iguais.get(chave) ?? 0) + 1;
    iguais.set(chave, ordem);
    entradas.push({ ...lida, ordem });
  }
  return { tipo: "lido", entradas, recusadas };
}

/**
 * Num ficheiro separado por vírgulas, `12500,50` sem aspas são duas células: lia-se 12 500
 * com a referência `50`. Uma referência verdadeira de dois ou três algarismos recusa-se
 * também: o dono corrige a linha, e o contrário era dinheiro mal lido em silêncio.
 */
function partidoPelaVirgula(celulas: readonly string[], valor: number): boolean {
  return !celulas[valor]?.includes(",") && /^\d{2,3}$/.test((celulas[valor + 1] ?? "").trim());
}

/**
 * Um número de movimento, e não quem o fez. Cada parte é um número de encomenda, ou tem no
 * máximo três letras seguidas (`TRF`, `MCX`), e alguma traz algarismos. Um telefone de
 * Angola, um IBAN ou um NIB identificam uma pessoa, e recusam-se também partidos por sinais.
 */
export function referenciaServe(referencia: string): boolean {
  if (referencia.length > REFERENCIA_MAXIMA || !/^[0-9A-Z./_-]+$/.test(referencia)) return false;
  const partes = referencia.split(/[./_-]+/);
  const junta = partes.join("");
  return (
    partes.some((p) => /\d/.test(p) || eNumeroPublico(p)) &&
    !partes.some((p) => /[A-Z]{4}/.test(p) && !eNumeroPublico(p)) &&
    ![...partes, junta].some((p) => /^(00)?(244)?9\d{8}$/.test(p)) &&
    !/AO\d{10}|\d{21}/.test(junta)
  );
}

/** Uma entrada, do ficheiro ou escrita à mão, ou porque não serve. */
export function lerEntrada(
  data: string,
  valorKz: string,
  referencia: string,
  hoje: string,
): Omit<EntradaLida, "ordem"> | RecusaDaEntrada {
  const dia = lerData(data);
  if (dia === null) return "data_invalida";
  if (dia > hoje) return "data_no_futuro";
  const valorMinor = lerValor(valorKz);
  if (typeof valorMinor === "string") return valorMinor;
  const limpa = referencia.toUpperCase();
  if (limpa !== "" && !referenciaServe(limpa)) return "referencia_invalida";
  return { data: dia, valorMinor, referencia: limpa };
}

/** `24/12/2026`, `24-12-2026` ou `2026-12-24`, e só um dia que existe. */
function lerData(texto: string): string | null {
  const pt = /^(\d{1,2})[/-](\d{1,2})[/-](\d{4})$/.exec(texto);
  const iso = pt === null ? texto : `${pt[3]}-${pt[2]!.padStart(2, "0")}-${pt[1]!.padStart(2, "0")}`;
  if (!/^20\d{2}-\d{2}-\d{2}$/.test(iso)) return null;
  const lida = new Date(`${iso}T00:00:00Z`);
  // O `Date` aceita 31 de Fevereiro e devolve 3 de Março.
  return !Number.isNaN(lida.getTime()) && lida.toISOString().slice(0, 10) === iso ? iso : null;
}

/**
 * Kwanzas em cêntimos: `12500`, `12500,50`, `12 500,00` ou `12.500,00`.
 *
 * `12500.00` e `12,500` recusam-se: lidos ao contrário, valiam cem ou mil vezes outro
 * dinheiro.
 */
function lerValor(texto: string): bigint | RecusaDaEntrada {
  const sinal = /^[-−–(]/.test(texto) || texto.endsWith("-");
  const corpo = texto.replace(/^[-−–(+]\s*|\s*[-)]$/g, "").replace(/\s*(kz|aoa)$/i, "");
  const m = /^(\d{1,12}|\d{1,3}(?:[ \u00a0\u202f]\d{3}){1,3}|\d{1,3}(?:\.\d{3}){1,3})(?:,(\d{2}))?$/.exec(corpo);
  if (m === null) return "valor_invalido";
  if (sinal) return "valor_de_saida";
  const minor = BigInt(m[1]!.replace(/\D/g, "")) * 100n + BigInt(m[2] ?? "0");
  return minor === 0n ? "valor_invalido" : minor;
}

/** O dia de hoje em Luanda, em `AAAA-MM-DD`. */
export function hojeEmLuanda(agora: Date = new Date()): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Africa/Luanda" }).format(agora);
}
