/**
 * A página Social do painel e a ligação de descarga (KAM-430).
 *
 *     GET   /painel/social          a página Social (KAM-246): as artes aprovadas
 *                                   e entregues, a legenda para copiar e a ligação
 *                                   de descarga de 24 h, pedidas ao AGR
 *     GET   /painel/social/descarga a ligação aberta: 302 para um URL do STO de
 *                                   cinco minutos, ou 404 — ver `./social.ts`
 */

import type { Hono } from "hono";

import { csp } from "../pagina.ts";
import { paginaDoSocial, paginaNaoEncontrada, paginaSemSessao } from "./pagina.ts";
import { html, nonce, type ContextoDoPainel } from "./rotas_comum.ts";
import { corpoDoSocial, cspComImagens, ligacaoComForma, origensDasImagens } from "./social.ts";

export function rotasDoSocial(app: Hono, { opcoes, metricas, falhou, sessaoDe }: ContextoDoPainel): void {
  app.get("/painel/social", async (c) => {
    metricas.pedido("social");
    const n = nonce();
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("social", "sem_sessao");
      return html(paginaSemSessao(n), 401, n);
    }
    if (opcoes.social === undefined) {
      falhou("social", "indisponivel");
      return html(paginaNaoEncontrada(n), 503, n, sessao.renovar);
    }
    // O tenant é o da sessão, e não há outro sítio de onde venha.
    const r = await opcoes.social.itens(sessao.s.tenantId);
    if (r.tipo !== "ok") {
      falhou("social", "indisponivel");
      return html(paginaNaoEncontrada(n), 503, n, sessao.renovar);
    }
    // A CSP desta página, e só desta, deixa as imagens vir das origens dos URLs do STO.
    const politica = cspComImagens(csp(n), origensDasImagens(r.valor));
    return html(paginaDoSocial(n, corpoDoSocial(r.valor)), 200, n, {
      ...sessao.renovar,
      "Content-Security-Policy": politica,
    });
  });

  app.get("/painel/social/descarga", async (c) => {
    metricas.pedido("social_descarga");
    const n = nonce();
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("social_descarga", "sem_sessao");
      return html(paginaSemSessao(n), 401, n);
    }
    const ligacao = c.req.query("l");
    if (!ligacaoComForma(ligacao)) {
      // A mesma página de uma ligação recusada: a forma também não se diz.
      falhou("social_descarga", "nao_encontrado");
      return html(paginaNaoEncontrada(n), 404, n, sessao.renovar);
    }
    if (opcoes.social === undefined) {
      falhou("social_descarga", "indisponivel");
      return html(paginaNaoEncontrada(n), 503, n, sessao.renovar);
    }
    const r = await opcoes.social.abrir(sessao.s.tenantId, ligacao);
    if (r.tipo === "recusada") {
      // Expirada, adulterada ou de outro tenant: a mesma resposta, sem dizer se o item existe.
      falhou("social_descarga", "nao_encontrado");
      return html(paginaNaoEncontrada(n), 404, n, sessao.renovar);
    }
    if (r.tipo !== "ok") {
      falhou("social_descarga", "indisponivel");
      return html(paginaNaoEncontrada(n), 503, n, sessao.renovar);
    }
    // O URL do STO vale cinco minutos; a ligação de 24 h fica com o dono.
    return new Response(null, {
      status: 302,
      headers: { location: r.valor, "cache-control": "no-store", "referrer-policy": "no-referrer", ...sessao.renovar },
    });
  });
}
