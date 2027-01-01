/**
 * Entrar, continuar e sair da página dos gestores (KAM-652).
 *
 * As sessões vivem na memória do processo: um reinício manda toda a gente entrar outra vez, e não fica nada para roubar na
 * base. A lista de pessoas lê-se em cada pedido, e por isso tirar uma chave acaba com a sessão que ela abriu.
 * shortcut: a memória só serve com uma cópia do processo, rever se a página passar a ter duas.
 */

import { createHash, createHmac, randomBytes, timingSafeEqual } from "node:crypto";

import { type Pessoa, type Pessoas, type Recusa, type RespostaDaChave, type Sitio, type ChaveNova, conferir, linhaDaChave } from "./chaves.ts";
import type { Consultavel, Gestor } from "./leituras.ts";

/** *Proposta*, os quatro. */
export const PRAZO_DO_DESAFIO_MS = 2 * 60_000;
export const SEM_USO_MS = 15 * 60_000;
export const SESSAO_MAXIMA_MS = 4 * 60 * 60_000;
export const SESSOES_POR_CHAVE = 3;

/** O prefixo obriga o navegador a prendê-lo a este nome exacto, por HTTPS: não vale no painel das lojas nem no registo. */
export const COOKIE = "__Host-kamba_gestao";

export type Facto = "entrou" | "falhou" | "saiu";
/** Escreve na base quem entrou, falhou ou saiu. `pessoa` é `null` quando não se sabe quem tentou. */
export type Registar = (facto: Facto, pessoa: string | null, sessao: string | null) => Promise<void>;
export const SQL_REGISTAR_ENTRADA = "SELECT platform.gestao_entrada_registar($1, $2, $3)";
export const registoNaBase = (base: Consultavel): Registar => async (facto, pessoa, sessao) => {
  await base.query(SQL_REGISTAR_ENTRADA, [facto, pessoa, sessao]);
};

type Fim = "entrar" | "inscrever";

interface Sessao {
  readonly credencial: string;
  readonly pessoa: string;
  readonly id: string;
  readonly nasceu: number;
  vista: number;
}

export interface OpcoesDaEntrada {
  readonly sitio: Sitio;
  /** Lê a lista agora. Se falhar ou não servir, levanta, e ninguém entra nem continua. */
  readonly pessoas: () => Promise<Pessoas>;
  readonly registar: Registar;
  /** Uma recusa, para o registo do serviço. Sem dados de quem tentou. */
  readonly recusou?: (porque: Recusa) => void;
  readonly agora?: () => number;
}

const resumo = (texto: string): string => createHash("sha256").update(texto).digest("hex");

export class Entrada {
  readonly sitio: Sitio;
  readonly #o: OpcoesDaEntrada;
  readonly #agora: () => number;
  readonly #segredo = randomBytes(32);
  /** Os desafios já gastos, com a hora em que deixam de valer por si. Só entra aqui o que uma chave inscrita assinou. */
  readonly #gastos = new Map<string, number>();
  readonly #contadores = new Map<string, number>();
  readonly #sessoes = new Map<string, Sessao>();

  constructor(opcoes: OpcoesDaEntrada) {
    this.#o = opcoes;
    this.sitio = opcoes.sitio;
    this.#agora = opcoes.agora ?? Date.now;
  }

  /** Um desafio que só nós damos: hora, acaso e selo. Não se guarda, e por isso pedir muitos não enche nada. */
  desafio(fim: Fim): string {
    const corpo = Buffer.alloc(24);
    corpo.writeBigUInt64BE(BigInt(this.#agora()));
    randomBytes(16).copy(corpo, 8);
    return Buffer.concat([corpo, this.#selo(fim, corpo)]).toString("base64url");
  }

  #selo(fim: Fim, corpo: Buffer): Buffer {
    return createHmac("sha256", this.#segredo).update(`${fim}:`).update(corpo).digest();
  }

  #desafioServe(fim: Fim, desafio: string): boolean {
    const tudo = Buffer.from(desafio, "base64url");
    if (tudo.length !== 56 || !timingSafeEqual(tudo.subarray(24), this.#selo(fim, tudo.subarray(0, 24)))) return false;
    const idade = this.#agora() - Number(tudo.readBigUInt64BE(0));
    return idade >= 0 && idade <= PRAZO_DO_DESAFIO_MS && !this.#gastos.has(tudo.toString("base64url"));
  }

  /** O cookie de uma sessão nova, ou `null`. Sem a entrada escrita na base não há sessão. */
  async entrar(r: RespostaDaChave): Promise<string | null> {
    const pessoas = await this.#o.pessoas();
    let desafio = "";
    const lido = conferir(r, pessoas, this.sitio, (d) => this.#desafioServe("entrar", (desafio = d)));
    const recusa = "recusa" in lido ? lido.recusa : this.#contadorAndou(lido.pessoa, lido.contador) ? null : "contador";
    if (lido.pessoa !== null) this.#gastar(desafio);
    if (recusa !== null || lido.pessoa === null) {
      this.#o.recusou?.(recusa ?? "forma");
      await this.#o.registar("falhou", lido.pessoa?.pessoa ?? null, null);
      return null;
    }
    const { pessoa, credencial } = lido.pessoa;
    const segredo = randomBytes(32).toString("base64url");
    const agora = this.#agora();
    const sessao: Sessao = { credencial, pessoa, id: randomBytes(16).toString("hex"), nasceu: agora, vista: agora };
    await this.#o.registar("entrou", pessoa, sessao.id);
    this.#arrumar(credencial);
    this.#sessoes.set(resumo(segredo), sessao);
    return segredo;
  }

  /** Um contador que não anda é sinal de uma chave copiada. As que não o têm dizem sempre zero. */
  #contadorAndou(p: Pessoa, contador: number): boolean {
    const antes = this.#contadores.get(p.credencial) ?? 0;
    if (contador <= antes && (contador !== 0 || antes !== 0)) return false;
    this.#contadores.set(p.credencial, contador);
    return true;
  }

  #gastar(desafio: string): void {
    const agora = this.#agora();
    for (const [d, ate] of this.#gastos) if (ate < agora) this.#gastos.delete(d);
    this.#gastos.set(Buffer.from(desafio, "base64url").toString("base64url"), agora + PRAZO_DO_DESAFIO_MS);
  }

  #acabou(s: Sessao): boolean {
    const agora = this.#agora();
    return agora - s.vista > SEM_USO_MS || agora - s.nasceu > SESSAO_MAXIMA_MS;
  }

  /** Tira as que acabaram, e a mais antiga desta chave se já tiver o máximo. */
  #arrumar(credencial: string): void {
    for (const [chave, s] of this.#sessoes) if (this.#acabou(s)) this.#sessoes.delete(chave);
    const dela = [...this.#sessoes].filter(([, s]) => s.credencial === credencial);
    for (const [chave] of dela.slice(0, Math.max(0, dela.length - SESSOES_POR_CHAVE + 1))) this.#sessoes.delete(chave);
  }

  async quemE(segredo: string | null): Promise<Gestor | null> {
    const chave = segredo === null ? "" : resumo(segredo);
    const sessao = this.#sessoes.get(chave);
    if (sessao === undefined) return null;
    const inscrita = (await this.#o.pessoas()).get(sessao.credencial);
    // A mesma chave passada para outro código é outra pessoa: entra outra vez.
    if (this.#acabou(sessao) || inscrita === undefined || inscrita.pessoa !== sessao.pessoa) {
      this.#sessoes.delete(chave);
      return null;
    }
    sessao.vista = this.#agora();
    return { pessoa: sessao.pessoa, perfil: inscrita.perfil, sessao: sessao.id };
  }

  /** A sessão acaba mesmo que a base não deixe escrever a saída. */
  async sair(segredo: string | null): Promise<void> {
    const chave = segredo === null ? "" : resumo(segredo);
    const sessao = this.#sessoes.get(chave);
    if (sessao === undefined) return;
    this.#sessoes.delete(chave);
    await this.#o.registar("saiu", sessao.pessoa, sessao.id);
  }

  /** A linha de uma chave nova, para quem administra o servidor a escrever na lista. */
  inscrever(n: ChaveNova): { readonly recusa: Recusa } | { readonly linha: string } {
    const feito = linhaDaChave(n, this.sitio, (d) => this.#desafioServe("inscrever", d));
    if ("recusa" in feito) this.#o.recusou?.(feito.recusa);
    return feito;
  }
}

/** O nome e a origem a partir do endereço. Só HTTPS: o navegador não assina noutro lado, salvo no próprio computador. */
export function sitioDe(endereco: string): Sitio {
  const u = new URL(endereco);
  if (u.origin !== endereco || (u.protocol !== "https:" && u.hostname !== "localhost")) {
    throw new Error("o endereco da pagina tem de ser https, e so a origem");
  }
  return { origem: u.origin, nome: u.hostname };
}

export function segredoDoCookie(cabecalho: string | null): string | null {
  for (const parte of (cabecalho ?? "").split(";")) {
    const [nome, valor = ""] = parte.trim().split("=", 2);
    if (nome === COOKIE && /^[A-Za-z0-9_-]{43}$/.test(valor)) return valor;
  }
  return null;
}
