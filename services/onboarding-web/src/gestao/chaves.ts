/**
 * As pessoas que entram na página dos gestores, e a conferência da chave de cada uma (KAM-652).
 *
 * **Verifica-se o WebAuthn aqui, sem biblioteca, e a razão é esta.** O que as bibliotecas trazem é sobretudo a atestação do
 * fabricante e a leitura de CBOR, com uma dúzia de dependências. Não usamos atestação, e o navegador já dá a chave pública em
 * SPKI e os dados do autenticador em octetos. Sobra comparar campos de tamanho fixo e uma assinatura, que é do `node:crypto`.
 */

import { type KeyObject, createHash, createPublicKey, verify } from "node:crypto";

import { LISTAS_DO_PERFIL, type Perfil } from "./textos.ts";

export interface Pessoa {
  /** O código da consola. A mesma pessoa não pode contar por duas. */
  readonly pessoa: string;
  readonly perfil: Perfil;
  readonly credencial: string;
  readonly chave: KeyObject;
  /** A chave pública como está na lista, para se guardar ao lado do que ela assinou (KAM-654). */
  readonly publica: Buffer;
}
export type Pessoas = ReadonlyMap<string, Pessoa>;

/** Uma linha da lista que não serve. Leva a razão e o número dela, num código que o registo aceita, e nunca o conteúdo. */
export class ListaInvalidaError extends Error {
  override readonly name = "ListaInvalidaError";
  constructor(porque: string, linha: number) {
    super(`lista_${porque}_linha_${linha}`);
  }
}

/** O nome de um erro, para o registo. O da lista leva a razão e a linha. */
export const codigoDoErro = (erro: unknown): string =>
  erro instanceof ListaInvalidaError ? erro.message : erro instanceof Error ? erro.name : "desconhecido";

const PESSOA = /^[a-z][a-z0-9-]{1,31}$/;
const BASE64URL = /^[A-Za-z0-9_-]{16,2048}$/;
const octetos = (texto: string): Buffer => Buffer.from(texto, "base64url");
/** Só a forma que o Node escreve: a mesma credencial não entra escrita de duas maneiras. */
const igualA = (texto: string): boolean => octetos(texto).toString("base64url") === texto;

/** A chave pública, se for de um dos dois algoritmos que pedimos: o das chaves físicas e o do Windows. */
export function chaveDe(alg: string, spki: string): KeyObject | null {
  try {
    const chave = createPublicKey({ key: octetos(spki), format: "der", type: "spki" });
    const detalhes = chave.asymmetricKeyDetails;
    const serve = {
      "-7": chave.asymmetricKeyType === "ec" && detalhes?.namedCurve === "prime256v1",
      "-257": chave.asymmetricKeyType === "rsa" && (detalhes?.modulusLength ?? 0) >= 2048,
    }[alg];
    return serve === true ? chave : null;
  } catch {
    return null;
  }
}

/**
 * Lê a lista do servidor: uma chave por linha, `<pessoa> <perfil> <credencial> <algoritmo> <chave pública>`, e `#` comenta.
 * **Uma linha que não serve recusa a lista toda.** Saltá-la escondia uma chave mal escrita, ou uma pessoa que conta por duas.
 */
export function lerPessoas(texto: string): Pessoas {
  const pessoas = new Map<string, Pessoa>();
  const impressoes = new Set<string>();
  const perfis = new Map<string, string>();
  for (const [i, linha] of texto.split(/\r?\n/).entries()) {
    const campos = linha.replace(/#.*$/, "").trim().split(/\s+/);
    if (campos[0] === "") continue;
    const falha = (porque: string): never => {
      throw new ListaInvalidaError(porque, i + 1);
    };
    const [pessoa = "", perfil = "", credencial = "", alg = "", spki = ""] = campos;
    if (campos.length !== 5) falha("sem_cinco_campos");
    if (!PESSOA.test(pessoa)) falha("codigo_invalido");
    if (!Object.hasOwn(LISTAS_DO_PERFIL, perfil)) falha("perfil_desconhecido");
    if (!BASE64URL.test(credencial) || !igualA(credencial)) falha("credencial_invalida");
    const chave = BASE64URL.test(spki) ? chaveDe(alg, spki) : null;
    if (chave === null) throw new ListaInvalidaError("chave_publica_invalida", i + 1);
    // Pelos números da chave, e não pelos octetos: a mesma chave escreve-se de mais do que uma forma.
    const { x, y, n, e } = chave.export({ format: "jwk" });
    const impressao = [x, y, n, e].join("|");
    if (pessoas.has(credencial) || impressoes.has(impressao)) falha("chave_repetida");
    if ((perfis.get(pessoa) ?? perfil) !== perfil) falha("perfil_diferente");
    perfis.set(pessoa, perfil);
    impressoes.add(impressao);
    pessoas.set(credencial, { pessoa, perfil: perfil as Perfil, credencial, chave, publica: octetos(spki) });
  }
  return pessoas;
}

/** Porque é que uma chave ou uma resposta se recusa. Vai para o registo; a pessoa lê sempre a mesma frase. */
export type Recusa =
  | "origem" | "desafio" | "tipo" | "nome_da_pagina" | "sem_pessoa" | "copia_se" | "forma" | "desconhecida" | "assinatura" | "contador";

const PRESENTE = 0x01;
const PROVOU_SER_ELA = 0x04;
const PODE_COPIAR_SE = 0x08;
const ESTA_COPIADA = 0x10;

/** Onde a página vive. O nome a que a chave fica presa é o nome completo, e não o domínio da KAMBÁ. */
export interface Sitio {
  readonly origem: string;
  readonly nome: string;
}

/** Os dados do autenticador: resumo do nome (32), marcas (1) e contador (4). `contador` só existe se nada se recusou. */
export function lerAutenticador(dados: Buffer, sitio: Sitio): { readonly recusa: Recusa } | { readonly contador: number } {
  if (dados.length < 37) return { recusa: "forma" };
  if (!dados.subarray(0, 32).equals(createHash("sha256").update(sitio.nome).digest())) return { recusa: "nome_da_pagina" };
  const marcas = dados[32] as number;
  if ((marcas & PRESENTE) === 0 || (marcas & PROVOU_SER_ELA) === 0) return { recusa: "sem_pessoa" };
  if ((marcas & (PODE_COPIAR_SE | ESTA_COPIADA)) !== 0) return { recusa: "copia_se" };
  return { contador: dados.readUInt32BE(33) };
}

/** O que o navegador assinou sobre este pedido. `desafioServe` diz se fomos nós que o demos, para isto, há pouco. */
export function lerCliente(dados: Buffer, tipo: "webauthn.get" | "webauthn.create", sitio: Sitio, desafioServe: (d: string) => boolean): Recusa | null {
  let cliente: Record<string, unknown>;
  try {
    cliente = JSON.parse(dados.toString("utf8")) as Record<string, unknown>;
  } catch {
    return "forma";
  }
  if (typeof cliente !== "object" || cliente === null) return "forma";
  if (cliente["type"] !== tipo) return "tipo";
  if (cliente["origin"] !== sitio.origem || cliente["crossOrigin"] === true) return "origem";
  return typeof cliente["challenge"] === "string" && desafioServe(cliente["challenge"]) ? null : "desafio";
}

export interface RespostaDaChave {
  readonly credencial: string;
  readonly cliente: string;
  readonly autenticador: string;
  readonly assinatura: string;
}

/** Confere a resposta de uma chave inscrita. `pessoa` vem também na recusa, quando a chave é conhecida, para a auditoria. */
export function conferir(
  r: RespostaDaChave, pessoas: Pessoas, sitio: Sitio, desafioServe: (d: string) => boolean,
): { readonly recusa: Recusa; readonly pessoa: Pessoa | null } | { readonly pessoa: Pessoa; readonly contador: number } {
  const pessoa = pessoas.get(r.credencial) ?? null;
  const cliente = octetos(r.cliente);
  const autenticador = octetos(r.autenticador);
  const doCliente = lerCliente(cliente, "webauthn.get", sitio, desafioServe);
  if (doCliente !== null) return { recusa: doCliente, pessoa: null };
  if (pessoa === null) return { recusa: "desconhecida", pessoa: null };
  const lido = lerAutenticador(autenticador, sitio);
  // A assinatura vê-se antes das marcas: sem ela, qualquer um punha uma falha no nome de outra pessoa.
  const assinado = Buffer.concat([autenticador, createHash("sha256").update(cliente).digest()]);
  if (!assinaturaCerta(pessoa.chave, assinado, octetos(r.assinatura))) return { recusa: "assinatura", pessoa: null };
  return "recusa" in lido ? { recusa: lido.recusa, pessoa } : { pessoa, contador: lido.contador };
}

function assinaturaCerta(chave: KeyObject, dados: Buffer, assinatura: Buffer): boolean {
  try {
    return verify("sha256", dados, chave, assinatura);
  } catch {
    return false;
  }
}

export interface ChaveNova {
  readonly pessoa: string;
  readonly perfil: string;
  readonly credencial: string;
  readonly algoritmo: string;
  readonly publica: string;
  readonly cliente: string;
  readonly autenticador: string;
}

/** A linha a escrever na lista do servidor, se a chave servir. Não a escreve ninguém daqui. */
export function linhaDaChave(n: ChaveNova, sitio: Sitio, desafioServe: (d: string) => boolean): { readonly recusa: Recusa } | { readonly linha: string } {
  const doCliente = lerCliente(octetos(n.cliente), "webauthn.create", sitio, desafioServe);
  if (doCliente !== null) return { recusa: doCliente };
  const autenticador = octetos(n.autenticador);
  const lido = lerAutenticador(autenticador, sitio);
  if ("recusa" in lido) return lido;
  // A credencial que o autenticador diz ter criado: 16 octetos do modelo dele, o tamanho dela, e ela.
  const tamanho = autenticador.length >= 55 ? autenticador.readUInt16BE(53) : 0;
  if (tamanho === 0 || autenticador.subarray(55, 55 + tamanho).toString("base64url") !== n.credencial) return { recusa: "forma" };
  const linha = [n.pessoa, n.perfil, n.credencial, n.algoritmo, n.publica].join(" ");
  try {
    // O que se lê da linha tem de ser o que se pediu: um espaço ou um `#` num campo metiam lá outra chave.
    const [lida, ...mais] = lerPessoas(linha).values();
    const igual = lida?.pessoa === n.pessoa && lida.perfil === n.perfil && mais.length === 0;
    return igual ? { linha } : { recusa: "forma" };
  } catch {
    return { recusa: "forma" };
  }
}
