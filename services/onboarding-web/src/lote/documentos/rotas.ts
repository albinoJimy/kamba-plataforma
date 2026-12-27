/**
 * As rotas internas dos documentos de uma loja nova (KAM-531), na app da rota interna do lote.
 *
 * ```text
 * POST /interno/documentos/estado     em que ponto está o registo, para o dono dele
 * POST /interno/documentos/enviar     um ficheiro, no corpo; o registo e o tipo vão nos cabeçalhos
 * POST /interno/documentos/recorrer   o recurso do dono
 * POST /interno/documentos/recusado   o registo recusado de que o dono de um NIF ainda pode recorrer
 * POST /interno/documentos/ultimo     o registo a que um NIF pertence, para o dono lhe ver o estado
 * POST /interno/documentos/abrir      as páginas de um documento, com a chave de uma vez só
 * ```
 *
 * A credencial do lote confere-se antes, em todas (`../interno.ts`). **Nenhuma lê um tenant** do
 * pedido, e a de abrir não lê sequer um registo: o que a chave abre está na linha dela, na base.
 */

import { Hono } from "hono";
import { bodyLimit } from "hono/body-limit";

import { LIMIARES_POR_OMISSAO, type Pagina } from "@kamba/core-ts/kyc";

import { eTipoDeDocumento, type DocumentosDoRegisto } from "./servico.ts";

export const PREFIXO_DOS_DOCUMENTOS = "/interno/documentos";
export const CABECALHO_DO_REGISTO = "x-kamba-registo";
export const CABECALHO_DO_DOCUMENTO = "x-kamba-documento";

/** O tecto de um ficheiro. O serviço recusa acima do mesmo número, com uma resposta que o dono entende. */
export const OCTETOS_DO_FICHEIRO = LIMIARES_POR_OMISSAO.octetosMaximos;

/** A forma da chave que a consola escreve: 32 octetos em base64 de URL. */
export const CHAVE_DO_DOCUMENTO = /^[A-Za-z0-9_-]{43}$/;

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

/** `[4 octetos: tamanho do cabeçalho][JSON][píxeis]`: a forma do conversor. O navegador desenha-a, e não abre ficheiro nenhum. */
export function empacotar(paginas: readonly Pagina[]): Uint8Array {
  const cabeca = Buffer.from(JSON.stringify({ paginas: paginas.map(({ largura, altura }) => ({ largura, altura })) }));
  const tamanho = Buffer.alloc(4);
  tamanho.writeUInt32BE(cabeca.length, 0);
  return Buffer.concat([tamanho, cabeca, ...paginas.map((p) => p.cinzento)]);
}

/** Os HMAC de um NIF, um por chave do anel, ou `null` se o corpo não serve. */
function nifsDe(corpo: unknown): string[] | null {
  const nif = (corpo as { nif?: unknown } | null)?.nif;
  const bom = Array.isArray(nif) && nif.length > 0 && nif.length <= 4 && nif.every((h) => typeof h === "string" && /^[0-9a-f]{64}$/.test(h));
  return bom ? (nif as string[]) : null;
}

/** Monta-as na app interna. Sem os documentos (a flag desligada), respondem 503. */
export function rotasDosDocumentos(documentos: DocumentosDoRegisto | null): Hono {
  const app = new Hono();

  app.post("/interno/documentos/estado", async (c) => {
    if (documentos === null) return c.json({ erro: "indisponivel" }, 503);
    const id = (c.req.header(CABECALHO_DO_REGISTO) ?? "").toLowerCase();
    if (!UUID.test(id)) return c.json({ erro: "pedido" }, 400);
    const estado = await documentos.estado(id);
    return estado === null ? c.json({ erro: "nao_encontrado" }, 404) : c.json(estado, 200);
  });

  app.post(
    "/interno/documentos/enviar",
    bodyLimit({ maxSize: OCTETOS_DO_FICHEIRO, onError: (c) => c.json({ aceite: false, motivo: "tamanho" }, 200) }),
    async (c) => {
      if (documentos === null) return c.json({ erro: "indisponivel" }, 503);
      const id = (c.req.header(CABECALHO_DO_REGISTO) ?? "").toLowerCase();
      const tipo = c.req.header(CABECALHO_DO_DOCUMENTO);
      if (!UUID.test(id) || !eTipoDeDocumento(tipo)) return c.json({ erro: "pedido" }, 400);
      return c.json(await documentos.enviar(id, tipo, new Uint8Array(await c.req.arrayBuffer())), 200);
    },
  );

  app.post("/interno/documentos/recorrer", async (c) => {
    if (documentos === null) return c.json({ erro: "indisponivel" }, 503);
    const id = (c.req.header(CABECALHO_DO_REGISTO) ?? "").toLowerCase();
    if (!UUID.test(id)) return c.json({ erro: "pedido" }, 400);
    return c.json({ aberto: await documentos.recorrer(id) }, 200);
  });

  app.post("/interno/documentos/recusado", async (c) => {
    if (documentos === null) return c.json({ erro: "indisponivel" }, 503);
    const nif = nifsDe(await c.req.json().catch(() => null));
    return nif === null ? c.json({ erro: "pedido" }, 400) : c.json({ registo: await documentos.recusado(nif) }, 200);
  });

  app.post("/interno/documentos/ultimo", async (c) => {
    if (documentos === null) return c.json({ erro: "indisponivel" }, 503);
    const nif = nifsDe(await c.req.json().catch(() => null));
    return nif === null ? c.json({ erro: "pedido" }, 400) : c.json({ registo: await documentos.ultimo(nif) }, 200);
  });

  app.post("/interno/documentos/abrir", async (c) => {
    if (documentos === null) return c.json({ erro: "indisponivel" }, 503);
    const corpo = (await c.req.json().catch(() => null)) as { chave?: unknown } | null;
    const chave = corpo?.chave;
    if (typeof chave !== "string" || !CHAVE_DO_DOCUMENTO.test(chave)) return c.json({ erro: "nao_encontrado" }, 404);
    const aberto = await documentos.abrir(chave);
    if (aberto === null) return c.json({ erro: "nao_encontrado" }, 404);
    return c.body(Buffer.from(empacotar(aberto.paginas)), 200, {
      "content-type": "application/octet-stream",
      "cache-control": "no-store",
      [CABECALHO_DO_DOCUMENTO]: aberto.tipo,
    });
  });

  return app;
}
