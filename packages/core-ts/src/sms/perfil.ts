/**
 * O que distingue um fornecedor de SMS de outro, em dados e não em código (KAM-609).
 *
 * Cada fornecedor é uma entrada do `fornecedores.json`: o endereço, onde vão a chave, o número e o texto, e como se
 * lê a resposta. Quem manda é sempre o mesmo código (`por_http.ts`). Trocar de fornecedor é escrever a entrada, pôr a
 * chave no cofre e mudar a `KAMBA_SMS_PROVIDER`: os passos estão em `docs/runbooks/trocar-fornecedor-de-sms.md`.
 *
 * ## O que cabe aqui, e o que não cabe
 *
 * Cabe um fornecedor que receba **um `POST` por SMS**, em JSON ou em formulário, com uma chave fixa no corpo ou num
 * cabeçalho. Não cabe um que use SMPP, que assine cada pedido, que peça primeiro um *token*, ou que só aceite `GET`
 * (a chave e o número iam no endereço, e um endereço acaba em registos). Esse pede código, uma vez.
 *
 * Uma entrada mal escrita recusa-se ao arrancar e diz qual é o campo. O que ela não apanha é uma leitura errada da
 * documentação do fornecedor: isso só o vê o primeiro SMS verdadeiro.
 */

import type { SecretRingTuple } from "../secrets/port.ts";
import FORNECEDORES from "./fornecedores.json" with { type: "json" };

/** O que um corpo pode levar: texto, com marcas, ou objectos e listas dele. */
export type Molde = string | number | boolean | readonly Molde[] | { readonly [campo: string]: Molde };

/** O que se troca no corpo e nos cabeçalhos. Uma marca que não esteja aqui recusa a entrada. */
export const MARCAS = {
  "{chave}": "a chave do fornecedor",
  "{nacional}": "os nove algarismos do numero",
  "{internacional}": "244 e os nove algarismos",
  "{e164}": "+244 e os nove algarismos",
  "{texto}": "o texto do SMS",
} as const;
export type Marca = keyof typeof MARCAS;

export interface PerfilDeSms {
  /** O nome na `KAMBA_SMS_PROVIDER` e nas métricas. */
  readonly nome: string;
  readonly url: string;
  readonly formato: "json" | "formulario";
  readonly cabecalhos: Readonly<Record<string, string>>;
  readonly corpo: Readonly<Record<string, Molde>>;
  readonly resposta: {
    readonly aceite_http: readonly number[];
    /** Onde a resposta diz o que aconteceu, com pontos: `messages.0.status`. Sem ele conta só o HTTP. */
    readonly campo?: string;
    readonly aceite?: readonly (string | number | boolean)[];
    /** O que, com um HTTP de aceite, quer dizer «não mandei». O que não estiver em nenhuma das duas é incerto. */
    readonly recusado?: "negativo" | readonly (string | number | boolean)[];
    readonly chave_recusada_http: readonly number[];
    /** Só dá nome ao alerta, e não decide nada. */
    readonly sem_saldo?: { readonly campo: string; readonly palavras: readonly string[] };
  };
  /** De quem o telefone diz que vem o SMS, e as redes em que diz outra coisa. */
  readonly remetente: string;
  readonly remetente_por_rede: Readonly<Record<string, string>>;
  /** A chave guardada sem o nome do fornecedor à frente é deste. Só um pode dizer que sim. */
  readonly chave_sem_nome: boolean;
}

/** A entrada não serve. Diz o fornecedor e o campo; nunca leva um valor do cofre, que aqui não entra. */
export class PerfilInvalidoError extends Error {
  override readonly name = "PerfilInvalidoError";
  constructor(nome: string, problemas: readonly string[]) {
    super(`fornecedor de SMS ${nome}: ${problemas.join("; ")}`);
  }
}

const NOME = /^[a-z][a-z0-9_-]{1,62}$/;
/** Têm outro sentido na `KAMBA_SMS_PROVIDER` ou no `id` de um envio. */
const RESERVADOS = new Set(["fake", "pendente", "desligado"]);
/** Vai para uma página: só o que um remetente de SMS pode ter. */
const REMETENTE = /^[A-Za-z0-9][A-Za-z0-9 ._-]{0,19}$/;
const CABECALHO = /^[A-Za-z0-9-]+$/;
/** O tamanho e o anfitrião são da ligação: mexer-lhes partia o pedido. */
const CABECALHOS_NOSSOS = new Set(["content-type", "content-length", "host", "transfer-encoding", "connection"]);
const CAMPOS = new Set(["nota", "url", "formato", "cabecalhos", "corpo", "resposta", "remetente", "remetente_por_rede", "chave_sem_nome"]);
const CAMPOS_DA_RESPOSTA = new Set(["aceite_http", "campo", "aceite", "recusado", "chave_recusada_http", "sem_saldo"]);

type Objecto = Readonly<Record<string, unknown>>;
const eObjecto = (v: unknown): v is Objecto => typeof v === "object" && v !== null && !Array.isArray(v);
const eTexto = (v: unknown): v is string => typeof v === "string" && v !== "";
const eLista = (v: unknown, serve: (x: unknown) => boolean): v is readonly unknown[] => Array.isArray(v) && v.length > 0 && v.every(serve);
const eHttp = (v: unknown): boolean => Number.isInteger(v) && Number(v) >= 200 && Number(v) < 600;
const eValor = (v: unknown): boolean => ["string", "number", "boolean"].includes(typeof v);

function textosDe(molde: unknown): string[] {
  if (typeof molde === "string") return [molde];
  return typeof molde === "object" && molde !== null ? Object.values(molde).flatMap(textosDe) : [];
}

function eMolde(v: unknown): boolean {
  return eValor(v) || (typeof v === "object" && v !== null && Object.values(v).every(eMolde));
}

function problemasDe(nome: string, p: Objecto): string[] {
  const maus: string[] = [];
  const exigir = (bom: boolean, problema: string): void => void (bom || maus.push(problema));
  exigir(NOME.test(nome) && !RESERVADOS.has(nome), "o nome nao serve");
  for (const campo of Object.keys(p)) exigir(CAMPOS.has(campo), `campo desconhecido: ${campo}`);
  const url = URL.canParse(String(p["url"])) ? new URL(String(p["url"])) : null;
  // Só a porta 443: é a que a saída para a Internet deixa passar.
  exigir(url !== null && url.protocol === "https:" && url.port === "" && url.username === "" && url.password === "", "url: tem de ser https, na porta 443 e sem credenciais");
  exigir(!/[{}]|%7B/i.test(String(p["url"])), "url: nao leva marcas, que um endereco acaba em registos");
  exigir(p["formato"] === "json" || p["formato"] === "formulario", "formato: `json` ou `formulario`");

  const cabecalhos = p["cabecalhos"];
  exigir(eObjecto(cabecalhos) && Object.entries(cabecalhos).every(([c, v]) => CABECALHO.test(c) && !CABECALHOS_NOSSOS.has(c.toLowerCase()) && eTexto(v) && /^[ -~]+$/.test(v)), "cabecalhos: nome ou valor que nao serve");
  const corpo = p["corpo"];
  exigir(eObjecto(corpo) && eMolde(corpo), "corpo: so texto, numeros, sim ou nao, listas e objectos");
  if (p["formato"] === "formulario" && eObjecto(corpo)) exigir(Object.values(corpo).every(eValor), "corpo: um formulario nao tem listas nem objectos");
  const doCorpo = textosDe(corpo).join("\n");
  const doCabecalho = textosDe(cabecalhos).join("\n");
  for (const marca of new Set(`${doCorpo}\n${doCabecalho}`.match(/\{[^{}]*\}/g) ?? [])) exigir(marca in MARCAS, `marca desconhecida: ${marca}`);
  exigir(`${doCorpo}${doCabecalho}`.includes("{chave}"), "falta a marca {chave}");
  exigir(doCorpo.includes("{texto}"), "falta a marca {texto} no corpo");
  exigir(/\{(nacional|internacional|e164)\}/.test(doCorpo), "falta o numero no corpo");
  exigir(!/\{(nacional|internacional|e164|texto)\}/.test(doCabecalho), "cabecalhos: so levam a marca {chave}");

  const r = p["resposta"];
  if (!eObjecto(r)) return [...maus, "falta a resposta"];
  for (const campo of Object.keys(r)) exigir(CAMPOS_DA_RESPOSTA.has(campo), `campo desconhecido: resposta.${campo}`);
  exigir(eLista(r["aceite_http"], (v) => eHttp(v) && Number(v) < 300), "resposta.aceite_http: codigos de 200 a 299");
  // Um 5xx ou um 408 nao provam que nada saiu, e a chave recusada manda outra vez, com a anterior.
  exigir(eLista(r["chave_recusada_http"], (v) => v === 401 || v === 403), "resposta.chave_recusada_http: 401 ou 403");
  exigir((r["campo"] === undefined) === (r["aceite"] === undefined), "resposta: `campo` e `aceite` andam juntos");
  exigir(r["campo"] === undefined || eTexto(r["campo"]), "resposta.campo");
  exigir(r["aceite"] === undefined || eLista(r["aceite"], eValor), "resposta.aceite");
  const recusado = r["recusado"];
  exigir(recusado === undefined || (r["campo"] !== undefined && (recusado === "negativo" || eLista(recusado, eValor))), "resposta.recusado: `negativo` ou uma lista, e pede o `campo`");
  if (Array.isArray(recusado) && Array.isArray(r["aceite"])) exigir(!recusado.some((v) => (r["aceite"] as unknown[]).includes(v)), "resposta: o mesmo valor aceita e recusa");
  const saldo = r["sem_saldo"];
  exigir(saldo === undefined || (eObjecto(saldo) && eTexto(saldo["campo"]) && eLista(saldo["palavras"], eTexto)), "resposta.sem_saldo");

  const porRede = p["remetente_por_rede"];
  exigir(typeof p["remetente"] === "string" && REMETENTE.test(p["remetente"]), "remetente");
  exigir(eObjecto(porRede) && Object.entries(porRede).every(([rede, quem]) => REMETENTE.test(rede) && REMETENTE.test(String(quem))), "remetente_por_rede");
  exigir(typeof p["chave_sem_nome"] === "boolean", "chave_sem_nome: true ou false");
  return maus;
}

/** O fornecedor com este nome, conferido, ou `null` se não há nenhum. */
export function perfilDeSms(nome: string, fornecedores: Objecto = FORNECEDORES): PerfilDeSms | null {
  const entrada = Object.hasOwn(fornecedores, nome) ? fornecedores[nome] : undefined;
  if (entrada === undefined) return null;
  const problemas = eObjecto(entrada) ? problemasDe(nome, entrada) : ["nao e um objecto"];
  const semNome = Object.values(fornecedores).filter((f) => eObjecto(f) && f["chave_sem_nome"] === true);
  if (semNome.length > 1) problemas.push("chave_sem_nome: so um fornecedor a pode ter");
  if (problemas.length > 0) throw new PerfilInvalidoError(nome, problemas);
  return { nome, ...(entrada as unknown as Omit<PerfilDeSms, "nome">) };
}

/** Os nomes que a `KAMBA_SMS_PROVIDER` pode ter. */
export const NOMES_DE_FORNECEDOR: readonly string[] = Object.keys(FORNECEDORES);

const COM_NOME = /^([a-z][a-z0-9_-]{1,62})::(.+)$/s;

/**
 * As chaves do anel que são deste fornecedor, a actual primeiro. No cofre guardam-se `<fornecedor>::<chave>`.
 *
 * Na troca de um fornecedor para outro o anel tem as duas, uma de cada. Sem o nome à frente, a chave de um ia parar
 * ao outro, no pedido ou na segunda tentativa depois de um 401.
 */
export function chavesDoFornecedor(anel: SecretRingTuple, perfil: PerfilDeSms): readonly string[] {
  return anel.flatMap((valor) => {
    if (valor === null) return [];
    const partes = COM_NOME.exec(valor.trim());
    // Um `::` com um nome mal escrito não é de ninguém: por «sem nome» ia parar ao fornecedor de hoje.
    if (partes === null) return perfil.chave_sem_nome && !valor.includes("::") ? [valor] : [];
    return partes[1] === perfil.nome ? [partes[2] ?? ""] : [];
  });
}
