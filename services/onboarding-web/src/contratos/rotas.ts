/**
 * As rotas dos contratos de uma loja (KAM-444), no servidor público.
 *
 * ```text
 * GET  /entrar/contratos                      a página
 * GET  /api/contratos                         o que falta aceitar e o que já aceitou
 * GET  /api/contratos/texto/:tipo             o texto inteiro em vigor, o recibo, e o que mudou
 * POST /api/contratos/codigo                  manda o código por SMS ao telefone do registo
 * POST /api/contratos/aceite                  aceita, com o código e os recibos
 * GET  /api/contratos/aceites/:documento      descarrega um texto que aceitou
 * GET  /api/contratos/prova                   descarrega a prova do que aceitou
 * ```
 *
 * **O registo sai da sessão**, como nos documentos: o pedido não tem onde dizer outro.
 */

import { randomBytes } from "node:crypto";

import { bodyLimit } from "hono/body-limit";
import { Hono, type Context } from "hono";

import { TIPOS, type Tipo } from "@kamba/core-ts/contratos";
import { ReferenciaInvalidaError, RegistoRecusado, cookieDoCabecalho, lerReferencia } from "@kamba/core-ts/inscricao";
import type { Logger } from "@kamba/core-ts/logger";

import { cabecalhos } from "../pagina.ts";
import { paginaSemSessao } from "../documentos/pagina.ts";
import { enderecoDaLigacao } from "../rotas.ts";
import { paginaDosContratos } from "./pagina.ts";
import { RegistoSemCasoError, type ContratosDoDono } from "./servico.ts";

export interface OpcoesDosContratosDoDono {
  readonly contratos: Pick<ContratosDoDono, "estado" | "texto" | "codigo" | "aceitar" | "aceite" | "prova">;
  readonly anelDaAssinatura: readonly (Uint8Array | null)[];
  readonly proxiesDeConfianca?: number | undefined;
  readonly relogio?: () => Date;
  readonly log?: Logger | undefined;
}

const SEM_GUARDAR = { "cache-control": "no-store" };
const descarga = (tipo: string, nome: string): Record<string, string> => ({
  ...SEM_GUARDAR,
  "content-type": tipo,
  "content-disposition": `attachment; filename="${nome}"`,
  "x-content-type-options": "nosniff",
});

export function rotasDosContratos(o: OpcoesDosContratosDoDono): Hono {
  const app = new Hono();
  const relogio = o.relogio ?? ((): Date => new Date());

  const registoDa = (c: Context): string | null => {
    const valor = cookieDoCabecalho(c.req.header("cookie"));
    if (valor === null) return null;
    try {
      return lerReferencia("sessao", valor, o.anelDaAssinatura, relogio);
    } catch (erro) {
      if (erro instanceof ReferenciaInvalidaError) return null;
      throw erro;
    }
  };

  app.onError((erro, c) => {
    if (!(erro instanceof RegistoSemCasoError)) throw erro;
    return c.json({ erro: "token" }, 403);
  });

  app.get("/entrar/contratos", (c) => {
    const nonce = randomBytes(12).toString("hex");
    if (registoDa(c) === null) return c.html(paginaSemSessao(), 403, cabecalhos(nonce));
    return c.html(paginaDosContratos(nonce), 200, cabecalhos(nonce));
  });

  app.get("/api/contratos", async (c) => {
    const id = registoDa(c);
    if (id === null) return c.json({ erro: "token" }, 403);
    return c.json(await o.contratos.estado(id), 200, SEM_GUARDAR);
  });

  app.get("/api/contratos/texto/:tipo", async (c) => {
    const id = registoDa(c);
    if (id === null) return c.json({ erro: "token" }, 403);
    const tipo = c.req.param("tipo");
    const lido = (TIPOS as readonly string[]).includes(tipo) ? await o.contratos.texto(id, tipo as Tipo) : null;
    return lido === null ? c.json({ erro: "sem_texto" }, 404) : c.json(lido, 200, SEM_GUARDAR);
  });

  app.post("/api/contratos/codigo", async (c) => {
    const id = registoDa(c);
    if (id === null) return c.json({ erro: "token" }, 403);
    // Um formulário de outra página não consegue mandar este tipo sem o navegador perguntar primeiro.
    if (c.req.header("content-type") !== "application/json") return c.json({ erro: "pedido" }, 415);
    try {
      const recusa = await o.contratos.codigo(id);
      if (recusa !== null) o.log?.info({ outcome: "contratos_sem_codigo", error_code: recusa });
      return c.json({ enviado: recusa === null, motivo: recusa }, 200);
    } catch (erro) {
      if (!(erro instanceof RegistoRecusado)) throw erro;
      o.log?.warn({ outcome: "contratos_sem_codigo", error_code: erro.codigo });
      return c.json({ enviado: false, motivo: "indisponivel" }, 200);
    }
  });

  app.post("/api/contratos/aceite", bodyLimit({ maxSize: 2_048 }), async (c) => {
    const id = registoDa(c);
    if (id === null) return c.json({ erro: "token" }, 403);
    if (c.req.header("content-type") !== "application/json") return c.json({ erro: "pedido" }, 415);
    const corpo = ((await c.req.json().catch(() => null)) ?? {}) as Record<string, unknown>;
    const r = await o.contratos.aceitar(id, {
      codigo: corpo["codigo"],
      poderes: corpo["poderes"],
      recibos: corpo["recibos"],
      ip: enderecoDaLigacao(c, o.proxiesDeConfianca),
    });
    if (r.aceite) o.log?.info({ outcome: "contratos_aceites" });
    else o.log?.info({ outcome: "contratos_recusados", error_code: r.motivo });
    return c.json(r, 200);
  });

  app.get("/api/contratos/aceites/:documento", async (c) => {
    const id = registoDa(c);
    if (id === null) return c.json({ erro: "token" }, 403);
    const lido = await o.contratos.aceite(id, c.req.param("documento"));
    if (lido === null) return c.json({ erro: "sem_texto" }, 404);
    // Os octetos são os do texto aceite, sem cabeçalho nosso: o resumo da prova confere-se sobre este ficheiro.
    return c.body(lido.conteudo, 200, descarga("text/plain; charset=utf-8", `kamba-${lido.tipo}-${lido.versao}.txt`));
  });

  app.get("/api/contratos/prova", async (c) => {
    const id = registoDa(c);
    if (id === null) return c.json({ erro: "token" }, 403);
    const prova = await o.contratos.prova(id);
    if (prova === null) return c.json({ erro: "sem_texto" }, 404);
    return c.body(JSON.stringify(prova, null, 2), 200, descarga("application/json; charset=utf-8", "kamba-prova-do-aceite.json"));
  });

  return app;
}
