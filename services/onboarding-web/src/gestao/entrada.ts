/**
 * Entrar, continuar e sair da página dos gestores (KAM-652).
 *
 * As sessões vivem na memória do processo: um reinício manda toda a gente entrar outra vez, e não fica nada para roubar na
 * base. A lista de pessoas lê-se em cada pedido, e por isso tirar uma chave acaba com a sessão que ela abriu.
 * O contador de cada chave também é da memória, e depois de um reinício aceita-se o primeiro valor que vier.
 * shortcut: a memória só serve com uma cópia do processo, rever se a página passar a ter duas.
 */

import { createHash, createHmac, randomBytes, timingSafeEqual } from "node:crypto";
import { isIP } from "node:net";

import { type Pessoa, type Pessoas, type Recusa, type RespostaDaChave, type Sitio, type ChaveNova, conferir, linhaDaChave } from "./chaves.ts";
import type { Consultavel, Gestor } from "./leituras.ts";

type Fim = "entrar" | "inscrever";

/** *Proposta*, todos. Inscrever demora mais: a pessoa escreve o código e escolhe um PIN. */
export const PRAZO_DO_DESAFIO_MS: Readonly<Record<Fim, number>> = { entrar: 2 * 60_000, inscrever: 10 * 60_000 };
export const SEM_USO_MS = 15 * 60_000;
export const SESSAO_MAXIMA_MS = 4 * 60 * 60_000;
export const SESSOES_POR_CHAVE = 3;
/** Falhas sem pessoa que se escrevem por minuto. As outras só se contam: quem não tem chave não gasta a base nem o registo. */
export const ANONIMAS_POR_MINUTO = 20;

/** O prefixo obriga o navegador a prendê-lo a este nome exacto, por HTTPS: não vale no painel das lojas nem no registo. */
export const COOKIE = "__Host-kamba_gestao";

export type Facto = "entrou" | "falhou" | "saiu";
/** Escreve na base quem entrou, falhou ou saiu. `pessoa` é `null` quando não se sabe quem tentou. */
export type Escrever = (facto: Facto, pessoa: string | null, sessao: string | null) => Promise<void>;
export const SQL_REGISTAR_ENTRADA = "SELECT platform.gestao_entrada_registar($1, $2, $3)";
export const registoNaBase = (base: Consultavel): Escrever => async (facto, pessoa, sessao) => {
  await base.query(SQL_REGISTAR_ENTRADA, [facto, pessoa, sessao]);
};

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
  readonly escrever: Escrever;
  /** Uma recusa, para o registo do serviço. Sem dados de quem tentou. */
  readonly recusou?: (porque: Recusa | "anonimas_a_mais") => void;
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
  #anonimas = { desde: 0, quantas: 0 };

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
    return idade >= 0 && idade <= PRAZO_DO_DESAFIO_MS[fim] && !this.#gastos.has(tudo.toString("base64url"));
  }

  /** Lê a lista, e acaba com as sessões das chaves que já lá não estão. */
  async #pessoas(): Promise<Pessoas> {
    const pessoas = await this.#o.pessoas();
    for (const [chave, s] of this.#sessoes) if (pessoas.get(s.credencial)?.pessoa !== s.pessoa) this.#sessoes.delete(chave);
    return pessoas;
  }

  /** Uma falha de quem não se sabe quem é. Passado o tecto do minuto, diz-se uma vez e mais nada. */
  async recusar(porque: Recusa): Promise<void> {
    const agora = this.#agora();
    if (agora - this.#anonimas.desde >= 60_000) this.#anonimas = { desde: agora, quantas: 0 };
    this.#anonimas.quantas += 1;
    if (this.#anonimas.quantas === ANONIMAS_POR_MINUTO + 1) this.#o.recusou?.("anonimas_a_mais");
    if (this.#anonimas.quantas > ANONIMAS_POR_MINUTO) return;
    this.#o.recusou?.(porque);
    await this.#o.escrever("falhou", null, null);
  }

  /** O cookie de uma sessão nova, ou `null`. Sem a entrada escrita na base não há sessão. `anterior` é o que o navegador trazia. */
  async entrar(r: RespostaDaChave, anterior: string | null = null): Promise<string | null> {
    const pessoas = await this.#pessoas();
    let desafio = "";
    const lido = conferir(r, pessoas, this.sitio, (d) => this.#desafioServe("entrar", (desafio = d)));
    const recusa = "recusa" in lido ? lido.recusa : this.#contadorAndou(lido.pessoa, lido.contador) ? null : "contador";
    if (lido.pessoa !== null) this.#gastar(desafio);
    if (lido.pessoa === null) {
      await this.recusar(recusa ?? "forma");
      return null;
    }
    if (recusa !== null) {
      this.#o.recusou?.(recusa);
      await this.#o.escrever("falhou", lido.pessoa.pessoa, null);
      return null;
    }
    const { pessoa, credencial } = lido.pessoa;
    const segredo = randomBytes(32).toString("base64url");
    const agora = this.#agora();
    const sessao: Sessao = { credencial, pessoa, id: randomBytes(16).toString("hex"), nasceu: agora, vista: agora };
    await this.#o.escrever("entrou", pessoa, sessao.id);
    if (anterior !== null) this.#sessoes.delete(resumo(anterior));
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
    this.#gastos.set(Buffer.from(desafio, "base64url").toString("base64url"), agora + PRAZO_DO_DESAFIO_MS.entrar);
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
    const inscrita = (await this.#pessoas()).get(sessao.credencial);
    // A mesma chave passada para outro código é outra pessoa: o `#pessoas` já a tirou.
    if (this.#acabou(sessao) || inscrita === undefined || !this.#sessoes.has(chave)) {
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
    if (this.#acabou(sessao)) return;
    await this.#o.escrever("saiu", sessao.pessoa, sessao.id);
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
  const numero = isIP(u.hostname) !== 0 || u.hostname.startsWith("[");
  if (u.origin !== endereco || numero || (u.protocol !== "https:" && u.hostname !== "localhost")) {
    throw new Error("o endereco da pagina tem de ser https, um nome, e so a origem");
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
