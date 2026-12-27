/**
 * O armazenamento dos documentos do registo, cifrados antes de sair do processo (KAM-531).
 *
 * O objecto guarda-se com a mesma cifra dos campos (`CifraAesGcm`), e a chave dele no armazenamento
 * são os dados autenticados: um objecto copiado para outra chave não abre. Quem tiver só a credencial
 * do armazenamento lê ruído. Não há URL assinada, que servia a cifra e não o documento.
 */

import type { Corpo, Ctx, ObjectInfo, ObjectKey, ObjectMeta, ObjectRef, StorageProvider } from "../storage/index.ts";

import type { Cifra } from "./contrato.ts";

/** Pediu-se uma URL de um documento cifrado. */
export class DocumentoSemUrlError extends Error {
  override readonly name = "DocumentoSemUrlError";
  constructor() {
    super("um documento cifrado nao tem URL: abre-se pelo processo que tem a chave");
  }
}

async function juntar(corpo: Corpo): Promise<Uint8Array> {
  if (corpo instanceof Uint8Array) return corpo;
  const partes: Uint8Array[] = [];
  for await (const p of corpo) partes.push(p);
  return Buffer.concat(partes);
}

export class ArmazemCifrado implements StorageProvider {
  readonly nome: string;
  readonly #dentro: StorageProvider;
  readonly #cifra: Cifra;

  constructor(dentro: StorageProvider, cifra: Cifra) {
    this.nome = `cifrado:${dentro.nome}`;
    this.#dentro = dentro;
    this.#cifra = cifra;
  }

  async put(ctx: Ctx, key: ObjectKey, body: Corpo, meta: ObjectMeta): Promise<ObjectRef> {
    const cifrado = await this.#cifra.cifrar(await juntar(body), key);
    // O tipo do original não se guarda no armazenamento: o que lá está são octetos.
    return this.#dentro.put(ctx, key, cifrado, { ...meta, contentType: "application/octet-stream" });
  }

  async get(ctx: Ctx, ref: ObjectRef): Promise<AsyncIterable<Uint8Array>> {
    // O `sha256` da linha é o do original, e o que está guardado é a cifra: quem confere é a etiqueta do GCM.
    const cifrado = await juntar(await this.#dentro.get(ctx, { ...ref, sha256: null }));
    const claro = await this.#cifra.decifrar(cifrado, ref.key);
    return (async function* () {
      yield claro;
    })();
  }

  head(ctx: Ctx, ref: ObjectRef): Promise<ObjectInfo> {
    return this.#dentro.head(ctx, { ...ref, sha256: null });
  }

  async signUrl(_ctx: Ctx, _ref: ObjectRef, _o: { readonly ttlSeconds: number }): Promise<string> {
    throw new DocumentoSemUrlError();
  }

  delete(ctx: Ctx, ref: ObjectRef): Promise<void> {
    return this.#dentro.delete(ctx, { ...ref, sha256: null });
  }

  list(ctx: Ctx, prefix: string, o?: { readonly limite?: number }): Promise<ObjectRef[]> {
    return this.#dentro.list(ctx, prefix, o);
  }
}
