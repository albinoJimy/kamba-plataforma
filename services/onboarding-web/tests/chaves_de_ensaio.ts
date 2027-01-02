/** Uma chave de ensaio que assina como o navegador manda, para a entrada (KAM-652) e para as decisões (KAM-654). */

import { type KeyObject, createHash, generateKeyPairSync, sign } from "node:crypto";

import { sitioDe } from "../src/gestao/entrada.ts";

export const ORIGEM = "https://gestao.exemplo.test";
export const SITIO = sitioDe(ORIGEM);
export const b64 = (b: Buffer): string => b.toString("base64url");
export const PRESENTE = 1, PROVOU = 4, COPIA_SE = 8, COPIADA = 16;

export interface Chave { readonly credencial: string; readonly privada: KeyObject; readonly alg: string; readonly spki: string }
export function chave(tipo: "ec" | "rsa" = "ec", semente = Math.random().toString()): Chave {
  const par = tipo === "ec" ? generateKeyPairSync("ec", { namedCurve: "prime256v1" }) : generateKeyPairSync("rsa", { modulusLength: 2048 });
  return {
    credencial: b64(createHash("sha256").update(semente).digest()), privada: par.privateKey, alg: tipo === "ec" ? "-7" : "-257",
    spki: b64(par.publicKey.export({ format: "der", type: "spki" })),
  };
}
export const linha = (pessoa: string, c: Chave, perfil = "pagamentos"): string => `${pessoa} ${perfil} ${c.credencial} ${c.alg} ${c.spki}`;

export function autenticador(marcas: number, contador: number, nome = SITIO.nome, credencial?: string): Buffer {
  const fim = Buffer.alloc(5);
  fim[0] = marcas;
  fim.writeUInt32BE(contador, 1);
  const partes = [createHash("sha256").update(nome).digest(), fim];
  if (credencial !== undefined) {
    const id = Buffer.from(credencial, "base64url"), tamanho = Buffer.alloc(18);
    tamanho.writeUInt16BE(id.length, 16);
    partes.push(tamanho, id, Buffer.from([0xa0]));
  }
  return Buffer.concat(partes);
}

export interface Pedido { marcas?: number; contador?: number; nome?: string; origem?: string; tipo?: string; crossOrigin?: boolean; assina?: Chave }

/** Os quatro campos que a página da chave manda. */
export function responder(c: Chave, desafio: string, p: Pedido = {}) {
  const cliente = Buffer.from(JSON.stringify({ type: p.tipo ?? "webauthn.get", challenge: desafio, origin: p.origem ?? ORIGEM, crossOrigin: p.crossOrigin ?? false }));
  const dados = autenticador(p.marcas ?? PRESENTE | PROVOU, p.contador ?? 0, p.nome);
  return { credencial: c.credencial, cliente: b64(cliente), autenticador: b64(dados),
    assinatura: b64(sign("sha256", Buffer.concat([dados, createHash("sha256").update(cliente).digest()]), (p.assina ?? c).privada)) };
}
