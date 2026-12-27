/**
 * O projecto dos segredos do atendimento, espelhado em memória (KAM-448).
 *
 * Quem pede um segredo aqui **nunca espera pela rede**: a descarga renova-se à
 * parte, de minuto a minuto. O pedido de passagem a uma pessoa tem 10 s, e as três
 * chamadas ao Chatwoot já gastam 9,7; uma descarga lá dentro, com o Doppler
 * pendurado, deixava o AGR desistir de uma passagem que depois se abria.
 *
 * Uma loja ligada agora lê-se na renovação seguinte. Com o Doppler em baixo
 * serve-se o que se tem durante `VALIDADE_MS`, e depois levanta
 * `CofreInacessivelError`: a passagem fica por abrir, e a fila repete-a.
 */

import { CofreInacessivelError, type SecretProvider, type SecretRef, type SecretRingTuple } from "./port.ts";
import type { LeitorDoProjecto } from "./tokens_do_waba.ts";

/** Entre duas renovações. ***Proposta***, a do TTL da descarga. */
export const INTERVALO_DA_RENOVACAO_MS = 60_000;
/** Depois de uma que falhou. ***Proposta***. */
export const INTERVALO_DEPOIS_DE_FALHAR_MS = 10_000;
/** Durante quanto se serve uma descarga velha. ***Proposta***, a do último valor conhecido do KAM-010. */
export const VALIDADE_MS = 15 * 60_000;

export interface EspelhoOpcoes {
  /** Um leitor **novo**, que ainda não descarregou nada. */
  readonly abrir: () => SecretProvider;
  /** Só nas mudanças: a classe do erro quando deixa de se ler, `null` quando volta. */
  readonly aoMudar?: (codigo: string | null) => void;
  readonly agora?: () => number;
}

export class EspelhoDoProjecto implements LeitorDoProjecto {
  readonly nome: string;
  readonly ambiente: SecretProvider["ambiente"];
  readonly #o: EspelhoOpcoes;
  readonly #agora: () => number;
  #actual: { readonly cofre: SecretProvider; readonly em: number } | null = null;
  #falha: string | null = null;

  constructor(o: EspelhoOpcoes) {
    const { nome, ambiente } = o.abrir();
    this.nome = nome;
    this.ambiente = ambiente;
    this.#o = o;
    this.#agora = o.agora ?? Date.now;
  }

  /** Uma descarga nova. **Nunca levanta**: a que falha deixa a anterior. */
  async renovar(): Promise<boolean> {
    let falha: string | null = null;
    try {
      const cofre = this.#o.abrir();
      await cofre.health();
      this.#actual = { cofre, em: this.#agora() };
    } catch (erro) {
      falha = erro instanceof Error ? erro.name : "desconhecido";
    }
    if (falha !== this.#falha) this.#o.aoMudar?.(falha);
    this.#falha = falha;
    return falha === null;
  }

  /** A primeira descarga, e as seguintes à parte. O relógio não segura o processo. */
  async manter(): Promise<void> {
    const correu = await this.renovar();
    setTimeout(() => void this.manter(), correu ? INTERVALO_DA_RENOVACAO_MS : INTERVALO_DEPOIS_DE_FALHAR_MS).unref();
  }

  #cofre(): SecretProvider {
    if (this.#actual === null || this.#agora() - this.#actual.em > VALIDADE_MS) {
      throw new CofreInacessivelError(this.nome, "sem uma leitura recente do projecto");
    }
    return this.#actual.cofre;
  }

  /** Não há o que esquecer: a renovação é à parte, e um segredo ausente não vai à rede. */
  descartarDescarga(): void {}

  async health(): Promise<void> {
    this.#cofre();
  }

  async get(ref: SecretRef): Promise<string> {
    return this.#cofre().get(ref); // kamba:secrets-inventory dinamico a porta a delegar no leitor do projecto; alcanca chatwoot_bot_token, chatwoot_user_token e chatwoot_bot_secret
  }

  async getRing(ref: SecretRef): Promise<SecretRingTuple> {
    return this.#cofre().getRing(ref);
  }

  async versions(ref: SecretRef): Promise<readonly string[]> {
    return this.#cofre().versions(ref);
  }
}
