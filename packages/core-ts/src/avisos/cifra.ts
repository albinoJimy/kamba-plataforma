/**
 * A cifra do contacto alternativo do dono, `owner_contacts.endereco_enc` (KAM-115, usada desde o KAM-483).
 *
 * É a do `../onboarding/cifra.ts`, com a `kek_contacto_dono`: AES-256-GCM, uma DEK por loja, e o
 * `kid` dentro do criptograma. O anel lê-se a cada operação, porque a chave roda.
 */

import { Buffer } from "node:buffer";

import { anelDaKek, cifrarToken, decifrarToken, kekParaCifrar } from "../onboarding/cifra.ts";
import type { SecretProvider } from "../secrets/port.ts";

export const REF_KEK_DO_CONTACTO = "kek_contacto_dono";

export interface CifraDoContacto {
  cifrar(tenantId: string, claro: string): Promise<Buffer>;
  decifrar(tenantId: string, cifrado: Uint8Array): Promise<string>;
  /** Levanta se a chave falta ou não serve: é o que o arranque pergunta antes de se ligar. */
  conferir(): Promise<void>;
}

export function cifraDoContacto(cofre: Pick<SecretProvider, "getRing" | "versions">): CifraDoContacto {
  const ler = async () => ({
    kids: await cofre.versions(REF_KEK_DO_CONTACTO), // kamba:secrets-inventory dinamico a constante REF_KEK_DO_CONTACTO deste ficheiro e a dona do nome; alcanca kek_contacto_dono
    anel: await cofre.getRing(REF_KEK_DO_CONTACTO), // kamba:secrets-inventory dinamico a constante REF_KEK_DO_CONTACTO deste ficheiro e a dona do nome; alcanca kek_contacto_dono
  });
  return {
    async cifrar(tenantId, claro) {
      const { kids, anel } = await ler();
      const kek = kekParaCifrar(kids[0] ?? "", anel[0]);
      return Buffer.from(cifrarToken(kek.chave, kek.kid, tenantId, claro), "base64");
    },
    async decifrar(tenantId, cifrado) {
      const { kids, anel } = await ler();
      return decifrarToken(anelDaKek(anel, kids), tenantId, Buffer.from(cifrado).toString("base64"));
    },
    async conferir() {
      const { kids, anel } = await ler();
      kekParaCifrar(kids[0] ?? "", anel[0]);
    },
  };
}
