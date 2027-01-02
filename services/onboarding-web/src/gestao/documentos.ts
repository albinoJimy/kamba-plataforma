/**
 * Os documentos de um registo na página dos gestores (KAM-656).
 *
 * **A página não chega ao armazém nem tem a credencial de quem chega.** Pede cada documento ao `onboarding-web`, pela rota
 * pública do KAM-531, com uma chave que só existe depois de uma pessoa assinar e que se gasta ao abrir. O que volta são as
 * páginas em píxeis, feitas pelo nosso conversor: o ficheiro do dono não sai de onde está.
 *
 * Passa-as ao navegador sem as guardar. Quem as desenha é o guião de `./pagina.ts`.
 */

import { lerJsonAte } from "@kamba/core-ts";
import type { Hono } from "hono";

import { codigoDoErro } from "./chaves.ts";
import type { Entrada } from "./entrada.ts";
import { type OpcoesDaGestao, listasDe } from "./servir.ts";

/** As páginas de um documento, ou `null` se a chave já se gastou, passou do prazo ou não existe. */
export type AbrirDocumento = (chave: string) => Promise<Response | null>;

/** A forma da chave, a mesma do `../lote/documentos/rotas.ts`. Não se importa de lá para a página não carregar o lote. */
const CHAVE_DO_DOCUMENTO = /^[A-Za-z0-9_-]{43}$/;
/** O conversor pode estar com outro documento: o mesmo tecto do `onboarding-web`, e um pouco mais. *Proposta*. */
const ESPERA_MS = 65_000;

export function documentosEm(endereco: string): AbrirDocumento {
  return async (chave) => {
    const r = await fetch(new URL("/api/documento-aberto", endereco), {
      method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ chave }), redirect: "error", signal: AbortSignal.timeout(ESPERA_MS),
    });
    if (r.status === 404) return null;
    if (r.status !== 200) throw new Error("documento_por_abrir");
    return r;
  };
}

const CABECALHOS = { "cache-control": "no-store", "x-content-type-options": "nosniff", "cross-origin-resource-policy": "same-origin" };

export function rotaDosDocumentos(app: Hono, opcoes: OpcoesDaGestao, entrada: Entrada, abrir: AbrirDocumento): void {
  app.post("/documento", async (c) => {
    try {
      const gestor = (await opcoes.quemE?.(new Headers(c.req.header()))) ?? null;
      if (c.req.header("origin") !== entrada.sitio.origem || gestor === null || !listasDe(gestor.perfil).includes("documentos")) return c.json({}, 403, CABECALHOS);
      const chave = ((await lerJsonAte(c.req.raw, 1_024)) as { chave?: unknown } | null | undefined)?.chave;
      const aberto = typeof chave === "string" && CHAVE_DO_DOCUMENTO.test(chave) ? await abrir(chave) : null;
      if (aberto === null) return c.json({}, 404, CABECALHOS);
      return new Response(aberto.body, { headers: { ...CABECALHOS, "content-type": "application/octet-stream" } });
    } catch (erro) {
      opcoes.falhou?.(codigoDoErro(erro));
      return c.json({}, 503, CABECALHOS);
    }
  });
}
