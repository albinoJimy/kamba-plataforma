/**
 * As encomendas do painel, só leitura, e o contacto do cliente (KAM-430).
 *
 *     GET   /painel/encomendas      só leitura, por estado e data (critério 6)
 *     GET   /painel/encomendas/:id  uma encomenda
 *     POST  /painel/encomendas/:id/contacto
 *                                   o contacto do cliente, mascarado, pedido pelo
 *                                   botão da encomenda e auditado no COM (KAM-206)
 */

import type { Hono } from "hono";

import { parteDosAvisosAoDono } from "./avisos_ao_dono.ts";
import { ESTADOS_DA_ENCOMENDA, eNumeroDeixado, type EstadoDaEncomenda } from "./comercio.ts";
import { paginaDaEncomenda, paginaDeEncomendas, paginaNaoEncontrada, paginaSemSessao } from "./pagina.ts";
import { actor, html, nonce, type ContextoDoPainel } from "./rotas_comum.ts";

/** O fuso de apresentação (§2): `Africa/Luanda`, UTC+1 sem hora de Verão. */
export const DESVIO_DE_LUANDA_MS = 3_600_000;

/**
 * O início, em UTC, de um dia de calendário de Luanda (`AAAA-MM-DD`), ou `null`
 * se o dia não existe (`2026-02-31`). O filtro do dono é por dias **dele**, e o
 * COM recebe instantes.
 */
export function inicioDoDiaEmLuanda(dia: string): Date | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(dia);
  if (m === null) return null;
  const [a, me, d] = [Number(m[1]), Number(m[2]), Number(m[3])];
  const utc = new Date(Date.UTC(a, me - 1, d));
  if (utc.getUTCFullYear() !== a || utc.getUTCMonth() !== me - 1 || utc.getUTCDate() !== d) return null;
  return new Date(utc.getTime() - DESVIO_DE_LUANDA_MS);
}

export function rotasDasEncomendas(app: Hono, { opcoes, comercio, log, metricas, falhou, sessaoDe }: ContextoDoPainel): void {
  app.get("/painel/encomendas", async (c) => {
    metricas.pedido("encomendas");
    const n = nonce();
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("encomendas", "sem_sessao");
      return html(paginaSemSessao(n), 401, n);
    }
    const estado = c.req.query("estado") ?? "aguarda_pagamento";
    const desde = c.req.query("desde") || null;
    const ate = c.req.query("ate") || null;
    const cursor = c.req.query("cursor") || null;
    // Os dias são de **Luanda** e o COM recebe instantes: `desde` é o início do
    // dia, e `ate` o início do dia seguinte (exclusive), pelo que o dia de `ate`
    // entra inteiro. O filtro aplica-se no COM, na consulta, e não à página que
    // ele devolve (KAM-190).
    const inicio = desde === null ? null : inicioDoDiaEmLuanda(desde);
    const fimDoDia = ate === null ? null : inicioDoDiaEmLuanda(ate);
    const fim = fimDoDia === null ? null : new Date(fimDoDia.getTime() + 86_400_000);
    if (
      !(ESTADOS_DA_ENCOMENDA as readonly string[]).includes(estado) ||
      (desde !== null && inicio === null) ||
      (ate !== null && fim === null) ||
      (inicio !== null && fim !== null && inicio >= fim) ||
      (cursor !== null && !/^[A-Za-z0-9_.-]{1,512}$/.test(cursor))
    ) {
      falhou("encomendas", "invalido");
      return html(paginaNaoEncontrada(n), 400, n, sessao.renovar);
    }
    const r = await comercio.listarEncomendas(sessao.s.tenantId, actor(sessao.s), {
      estado: estado as EstadoDaEncomenda,
      ...(cursor === null ? {} : { cursor }),
      ...(inicio === null ? {} : { criadoDesde: inicio.toISOString() }),
      ...(fim === null ? {} : { criadoAte: fim.toISOString() }),
    });
    if (r.tipo === "erro" && r.erro === "VALIDATION_ERROR") {
      // Um cursor que não é deste filtro: o COM prende o intervalo ao cursor.
      falhou("encomendas", "invalido");
      return html(paginaNaoEncontrada(n), 400, n, sessao.renovar);
    }
    if (r.tipo !== "ok") {
      falhou("encomendas", "indisponivel");
      return html(paginaNaoEncontrada(n), 503, n, sessao.renovar);
    }
    // KAM-434. Uma falha aqui não tira a lista ao dono: a página di-lo, e serve o resto.
    const avisos =
      opcoes.avisosAoDono === undefined
        ? ""
        : parteDosAvisosAoDono(
            await opcoes.avisosAoDono.avisosAoDono(sessao.s.tenantId).catch((erro: unknown) => {
              log?.excepcao(erro, "avisos_ao_dono");
              return null;
            }),
          );
    return html(paginaDeEncomendas(n, { estado, desde, ate }, r.valor.itens, r.valor.proximo, avisos), 200, n, sessao.renovar);
  });

  app.get("/painel/encomendas/:id", async (c) => {
    metricas.pedido("encomenda");
    const n = nonce();
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("encomenda", "sem_sessao");
      return html(paginaSemSessao(n), 401, n);
    }
    const id = c.req.param("id").toLowerCase();
    const r = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(id)
      ? await comercio.obterEncomenda(sessao.s.tenantId, actor(sessao.s), id)
      : ({ tipo: "erro", erro: "NOT_FOUND" } as const);
    if (r.tipo === "ok") return html(paginaDaEncomenda(n, r.valor), 200, n, sessao.renovar);
    const indisponivel = r.tipo === "erro" && r.erro !== "NOT_FOUND" && r.erro !== "VALIDATION_ERROR";
    falhou("encomenda", indisponivel ? "indisponivel" : "nao_encontrado");
    return html(paginaNaoEncontrada(n), indisponivel ? 503 : 404, n, sessao.renovar);
  });

  // **O contacto do cliente, pelo botão** (KAM-206). Um `POST` e não um `GET`:
  // é uma acção do dono que fica no `audit_log`, e uma ligação que se abre por
  // engano, ou que um navegador pré-carrega, não a pode fazer. O cookie é
  // `SameSite=Lax`, que não vai num `POST` de outro **sítio** — mas um sítio é
  // mais largo do que uma origem, e por isso o `Sec-Fetch-Site` que o navegador
  // põe tem de ser `same-origin` (ou faltar, num cliente que não é navegador):
  // um formulário de outra origem do mesmo sítio não escreve uma linha de
  // `audit_log` em nome do dono. A encomenda lê-se primeiro (sem auditoria), e só
  // depois o contacto: uma encomenda que não existe não chega ao COM do
  // contacto. Fora da regra, ou de outro tenant, é o mesmo 404.
  app.post("/painel/encomendas/:id/contacto", async (c) => {
    metricas.pedido("contacto");
    const n = nonce();
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("contacto", "sem_sessao");
      return html(paginaSemSessao(n), 401, n);
    }
    const sitio = c.req.header("sec-fetch-site");
    if (sitio !== undefined && sitio !== "same-origin") {
      falhou("contacto", "invalido");
      return html(paginaNaoEncontrada(n), 403, n, sessao.renovar);
    }
    // Um dos números que o cliente deixou, por inteiro (KAM-394): o mesmo pedido, e outra linha
    // no `audit_log`. Um valor desconhecido não chega ao COM.
    const ver = c.req.query("ver") ?? null;
    if (ver !== null && !eNumeroDeixado(ver)) {
      falhou("contacto", "invalido");
      return html(paginaNaoEncontrada(n), 404, n, sessao.renovar);
    }
    const id = c.req.param("id").toLowerCase();
    const lida = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(id)
      ? await comercio.obterEncomenda(sessao.s.tenantId, actor(sessao.s), id)
      : ({ tipo: "erro", erro: "NOT_FOUND" } as const);
    const r = lida.tipo === "ok" ? await comercio.contactoDaEncomenda(sessao.s.tenantId, actor(sessao.s), id, ver) : lida;
    if (lida.tipo === "ok" && r.tipo === "ok") {
      // Sem identificadores nem máscara: só o desfecho (`OBS-I`).
      log?.info({ outcome: ver === null ? "painel_contacto_mostrado" : "painel_numero_mostrado" });
      return html(paginaDaEncomenda(n, lida.valor, r.valor), 200, n, sessao.renovar);
    }
    const indisponivel = r.tipo !== "erro" || (r.erro !== "NOT_FOUND" && r.erro !== "VALIDATION_ERROR");
    falhou("contacto", indisponivel ? "indisponivel" : "nao_encontrado");
    return html(paginaNaoEncontrada(n), indisponivel ? 503 : 404, n, sessao.renovar);
  });
}
