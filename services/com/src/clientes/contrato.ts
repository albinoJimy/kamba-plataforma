/**
 * Os dados que o cliente dá de si (KAM-394): o vocabulário.
 *
 *     contrato.ts   os campos, a flag e o que cada valor tem de ser
 *     dados.ts      o que falta, guardar, apagar e ler; e as observações presas à encomenda
 *
 * Quem pergunta é o AGR, e **nunca recebe um valor de volta**: a API interna diz que campos
 * faltam, e mais nada. Quem lê é o dono, pelo painel, com uma linha de auditoria.
 */

import {
  CLIENTE_EMAIL,
  CLIENTE_NIF,
  CLIENTE_OBSERVACOES,
  CLIENTE_SEGUNDO_CONTACTO,
  type Definicao,
} from "@kamba/core-ts/definicoes";
import type { CampoCifrado } from "@kamba/core-ts/identity";

import type { Ctx, Resultado } from "../port/index.ts";

/** A flag da identificação do cliente, no COM e no AGR. Desligada, as rotas dão 501. */
export const VARIAVEL_DA_IDENTIFICACAO = "KAMBA_IDENTIFICACAO_DO_CLIENTE";

export const identificacaoLigada = (ambiente: Readonly<Record<string, string | undefined>>): boolean =>
  (ambiente[VARIAVEL_DA_IDENTIFICACAO] ?? "").trim() === "ligada";

/** Os campos, pela ordem em que se perguntam. O `CHECK` da `contact_details`. */
export const CAMPOS = ["nome", "numero", "nif", "segundo_contacto", "email", "observacoes"] as const;
export type Campo = (typeof CAMPOS)[number];

export const eCampo = (valor: unknown): valor is Campo => (CAMPOS as readonly unknown[]).includes(valor);

/** O que o cliente pode saltar. O NIF não: a loja só o pede quando precisa dele para facturar. */
export const CAMPOS_QUE_SE_SALTAM: readonly Campo[] = ["segundo_contacto", "email", "observacoes"];

/** Os que só se pedem quando a loja os liga. O nome e o número pedem-se sempre. */
export const DEFINICAO_DO_CAMPO: Readonly<Partial<Record<Campo, Definicao>>> = {
  nif: CLIENTE_NIF,
  segundo_contacto: CLIENTE_SEGUNDO_CONTACTO,
  email: CLIENTE_EMAIL,
  observacoes: CLIENTE_OBSERVACOES,
};

/** O campo no contexto autenticado da cifra: um nome copiado para o lugar do NIF não abre. */
export const CIFRA_DO_CAMPO: Readonly<Record<Campo, CampoCifrado>> = {
  nome: "detalhe_nome",
  numero: "detalhe_numero",
  nif: "detalhe_nif",
  segundo_contacto: "detalhe_segundo_contacto",
  email: "detalhe_email",
  observacoes: "detalhe_observacoes",
};

/**
 * Durante quanto tempo umas observações ainda são as da encomenda que vem a seguir. *Proposta*.
 * Passada uma hora, o cliente está noutra compra, e perguntam-se outra vez.
 *
 * shortcut: as que ficam sem encomenda não se apagam sozinhas ao fim da hora, só com a seguinte,
 * com o «cancelar» ou com o contacto; revê-se quando o parecer do KAM-104 fixar a conservação.
 */
export const MINUTOS_DAS_OBSERVACOES = 60;

/** Tecto do nome e das observações, em caracteres. *Proposta*; a cifra leva até 512. */
export const MAXIMO_DO_NOME = 120;
export const MAXIMO_DAS_OBSERVACOES = 500;

const LETRA = /\p{L}/gu;
const EMAIL = /^[^\s@<>",;:]{1,64}@[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,24}$/i;

/**
 * O NIF angolano: dez algarismos, ou o número do bilhete de identidade (nove algarismos, duas
 * letras, três algarismos). **INDÍCIO**, de fontes secundárias (`docs/minimizacao.md` §5): a
 * AGT não publica a regra nem um dígito de controlo, e por isso só se confere a forma.
 */
const NIF = /^(\d{10}|\d{9}[A-Z]{2}\d{3})$/;

/** Um número angolano, com ou sem o indicativo: nove algarismos, móvel (9) ou fixo (2). */
const DE_ANGOLA = /^(?:\+?244)?([29]\d{8})$/;
/** De fora, só com o `+` ou o `00`: dez algarismos soltos são um NIF, e não um telefone. */
const DE_FORA = /^\+([1-9]\d{8,14})$/;

function telefone(bruto: string): string | null {
  const numero = bruto.replace(/[\s().-]/g, "").replace(/^00/, "+");
  const nacional = DE_ANGOLA.exec(numero)?.[1];
  return nacional === undefined ? (DE_FORA.exec(numero)?.[1] ?? null) : `244${nacional}`;
}

/** O valor como se guarda, ou `null` se não serve para o campo. */
export function normalizar(campo: Campo, bruto: string): string | null {
  // eslint-disable-next-line no-control-regex
  // Os caracteres de formato saem: um `U+202E` virava o nome ao contrário no ecrã do dono.
  const texto = bruto.normalize("NFC").replace(/\p{Cf}/gu, "").replace(/[\u0000-\u001f\u007f\u2028\u2029]+/g, " ").replace(/ {2,}/g, " ").trim();
  switch (campo) {
    case "nome":
      return (texto.match(LETRA) ?? []).length >= 2 && !/[\d@/]/.test(texto) && texto.length <= MAXIMO_DO_NOME
        ? texto
        : null;
    case "numero":
    case "segundo_contacto":
      return telefone(texto);
    case "nif": {
      const nif = texto.replace(/[\s.-]/g, "").toUpperCase();
      return NIF.test(nif) ? nif : null;
    }
    case "email":
      return EMAIL.test(texto) ? texto : null;
    case "observacoes":
      return texto.length >= 1 && texto.length <= MAXIMO_DAS_OBSERVACOES ? texto : null;
  }
}

/** O que o cliente respondeu a um campo. */
export type Resposta =
  | { readonly tipo: "dado"; readonly valor: string }
  | { readonly tipo: "whatsapp" }
  | { readonly tipo: "saltado" };

/** O que o dono vê, com os dois números mascarados (KAM-206). */
export interface DadosDoCliente {
  readonly nome: string | null;
  readonly outroNumeroMascarado: string | null;
  readonly segundoContactoMascarado: string | null;
  readonly nif: string | null;
  readonly email: string | null;
  readonly observacoes: string | null;
  /** Só quando o dono pediu este número inteiro: só algarismos, com o indicativo. */
  readonly numeroInteiro?: { readonly campo: NumeroDeixado; readonly numero: string };
}

/** Os números que o cliente deixa, e que o dono pode pedir por inteiro na encomenda. */
export const NUMEROS_DEIXADOS = ["numero", "segundo_contacto"] as const satisfies readonly Campo[];
export type NumeroDeixado = (typeof NUMEROS_DEIXADOS)[number];

export function eNumeroDeixado(valor: unknown): valor is NumeroDeixado {
  return (NUMEROS_DEIXADOS as readonly unknown[]).includes(valor);
}

export interface OperacoesDosClientes {
  /** Os campos que ainda se têm de perguntar, pela ordem. **Só os nomes deles.** */
  falta(ctx: Ctx, contactId: string): Promise<Resultado<{ readonly falta: readonly Campo[] }>>;
  /** `guardado: false` se o valor não serve para o campo; nada se escreve. */
  guardar(ctx: Ctx, contactId: string, campo: Campo, resposta: Resposta): Promise<Resultado<{ readonly guardado: boolean }>>;
  /** Tudo o que o cliente deu, ou só as observações ainda sem encomenda. */
  apagar(ctx: Ctx, contactId: string, soObservacoes: boolean): Promise<Resultado<{ readonly apagados: number }>>;
}
