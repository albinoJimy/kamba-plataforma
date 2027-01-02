/** Números que só nós damos, e o contador de cada chave (KAM-652, KAM-654). Vivem na memória do processo que os usa. */

import { createHmac, randomBytes, timingSafeEqual } from "node:crypto";

/**
 * Hora, acaso e selo. Não se guarda nenhum, e por isso pedir muitos não enche nada. Um reinício deita fora os que havia.
 * O `fim` entra no selo: o que se deu para entrar não serve para inscrever.
 */
export class Selo {
  readonly #agora: () => number;
  readonly #segredo = randomBytes(32);

  constructor(agora: () => number = Date.now) {
    this.#agora = agora;
  }

  dar(fim: string): string {
    const corpo = Buffer.alloc(24);
    corpo.writeBigUInt64BE(BigInt(this.#agora()));
    randomBytes(16).copy(corpo, 8);
    return Buffer.concat([corpo, this.#selo(fim, corpo)]).toString("base64url");
  }

  /** Fomos nós que o demos, para isto, e há menos do que o prazo. */
  serve(fim: string, dado: string, prazoMs: number): boolean {
    const tudo = Buffer.from(dado, "base64url");
    if (tudo.length !== 56 || !timingSafeEqual(tudo.subarray(24), this.#selo(fim, tudo.subarray(0, 24)))) return false;
    const idade = this.#agora() - Number(tudo.readBigUInt64BE(0));
    return idade >= 0 && idade <= prazoMs;
  }

  #selo(fim: string, corpo: Buffer): Buffer {
    return createHmac("sha256", this.#segredo).update(`${fim}:`).update(corpo).digest();
  }
}

/** Um contador que não anda é sinal de uma chave copiada. As que não o têm dizem sempre zero. */
export class Contadores {
  readonly #vistos = new Map<string, number>();

  andou(credencial: string, contador: number): boolean {
    const antes = this.#vistos.get(credencial) ?? 0;
    if (contador <= antes && (contador !== 0 || antes !== 0)) return false;
    this.#vistos.set(credencial, contador);
    return true;
  }
}
