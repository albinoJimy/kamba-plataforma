/**
 * AES-256-GCM para o `kyc_check.extraido_enc` (KAM-087).
 *
 * Os campos extraídos são dados pessoais (NIF, nome, número do BI, IBAN) e
 * guardam-se cifrados em aplicação, com o contexto (`onboarding_id` e tipo)
 * como dados autenticados: um `extraido_enc` copiado para outra linha não
 * decifra. Forma: `iv (12) ‖ etiqueta (16) ‖ cifrado`.
 *
 * A chave é de 32 octetos e vem do cofre (KAM-010); este módulo não a lê.
 */

import { createCipheriv, createDecipheriv, randomBytes } from "node:crypto";

import type { Cifra } from "./contrato.ts";

export class CifraAesGcm implements Cifra {
  readonly #chave: Uint8Array;

  constructor(chave: Uint8Array) {
    if (chave.length !== 32) throw new Error("a chave de cifra tem 32 octetos");
    this.#chave = Uint8Array.from(chave);
  }

  async cifrar(claro: Uint8Array, contexto: string): Promise<Uint8Array> {
    const iv = randomBytes(12);
    const c = createCipheriv("aes-256-gcm", this.#chave, iv);
    c.setAAD(Buffer.from(contexto, "utf8"));
    const corpo = Buffer.concat([c.update(claro), c.final()]);
    return new Uint8Array(Buffer.concat([iv, c.getAuthTag(), corpo]));
  }

  async decifrar(cifrado: Uint8Array, contexto: string): Promise<Uint8Array> {
    if (cifrado.length < 28) throw new Error("cifrado curto demais");
    const d = createDecipheriv("aes-256-gcm", this.#chave, cifrado.subarray(0, 12));
    d.setAAD(Buffer.from(contexto, "utf8"));
    d.setAuthTag(cifrado.subarray(12, 28));
    return new Uint8Array(Buffer.concat([d.update(cifrado.subarray(28)), d.final()]));
  }
}

/** As versões de uma chave, a actual pelo `kid` e a anterior para o que ela já cifrou. */
export interface AnelDaCifra {
  readonly kid: string;
  readonly chaves: ReadonlyMap<string, Uint8Array>;
}

/** O que está guardado foi cifrado com uma versão da chave que já não existe, ou não é uma cifra nossa. */
export class ChaveDoDocumentoError extends Error {
  override readonly name = "ChaveDoDocumentoError";
  constructor() {
    super("documento cifrado com uma chave que este processo nao tem");
  }
}

/**
 * A `CifraAesGcm` com rotação (KAM-531): o `kid` vai à cabeça do que se guarda e nos dados autenticados.
 * Os documentos vivem mais do que uma chave. Forma: `tamanho do kid (1) ‖ kid ‖ cifra`.
 */
export class CifraComAnel implements Cifra {
  readonly #anel: AnelDaCifra;
  readonly #cifras: ReadonlyMap<string, CifraAesGcm>;

  constructor(anel: AnelDaCifra) {
    this.#anel = anel;
    this.#cifras = new Map([...anel.chaves].map(([kid, chave]) => [kid, new CifraAesGcm(chave)]));
  }

  async cifrar(claro: Uint8Array, contexto: string): Promise<Uint8Array> {
    const { kid } = this.#anel;
    const nome = Buffer.from(kid, "utf8");
    const cifrado = await this.#cifras.get(kid)!.cifrar(claro, `${kid}\0${contexto}`);
    return new Uint8Array(Buffer.concat([Buffer.from([nome.length]), nome, cifrado]));
  }

  async decifrar(cifrado: Uint8Array, contexto: string): Promise<Uint8Array> {
    const fim = 1 + (cifrado[0] ?? 0);
    const kid = Buffer.from(cifrado.subarray(1, fim)).toString("utf8");
    const cifra = this.#cifras.get(kid);
    if (cifra === undefined) throw new ChaveDoDocumentoError();
    return cifra.decifrar(cifrado.subarray(fim), `${kid}\0${contexto}`);
  }
}
