/**
 * As encomendas do painel, só leitura, e o contacto e a morada do cliente (KAM-430).
 *
 *     GET   /painel/encomendas      só leitura, por estado e data (critério 6)
 *     GET   /painel/encomendas/:id  uma encomenda
 *     POST  /painel/encomendas/:id/contacto
 *                                   o contacto do cliente, mascarado, pedido pelo
 *                                   botão da encomenda e auditado no COM (KAM-206)
 *     POST  /painel/encomendas/:id/morada
 *                                   a morada de uma entrega, pela mesma regra (KAM-395)
 *     POST  /painel/encomendas/:id/cancelamento
 *                                   a resposta a um pedido de cancelamento — ver `./cancelamento.ts`
 *     POST  /painel/encomendas/:id/aprovacao
 *                                   a loja aceita ou recusa — ver `./aprovacao.ts`
 */

import type { Context, Hono } from "hono";

import { lerPorAceitar, parteDaAprovacao, rotaDaAprovacao } from "./aprovacao.ts";
import { parteDosAvisosAoDono } from "./avisos_ao_dono.ts";
import { parteDaDecisao, parteDosPedidos, rotaDoCancelamento } from "./cancelamento.ts";
import { ESTADOS_DA_ENCOMENDA, eNumeroDeixado, type Encomenda, type EstadoDaEncomenda } from "./comercio.ts";
import { parteDaGestao } from "./correccao.ts";
import { type OpcoesDaEncomenda, paginaDaEncomenda, paginaDeEncomendas, paginaNaoEncontrada, paginaSemSessao } from "./pagina.ts";
import { faixaDeReceber } from "./conta_bancaria.ts";
import { faixaDoLevantamento } from "./pontos.ts";
import { faixaDaLimitacao, faixaDasVendasPorMarcar } from "./limitacao.ts";
import { actor, html, nonce, type ContextoDoPainel } from "./rotas_comum.ts";
import { faixaDaTroca } from "./telefone.ts";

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

const opcoesDaEncomenda = ({ dia, pagamento }: ContextoDoPainel["opcoes"]): OpcoesDaEncomenda => ({
  escondeOValor: dia !== undefined || pagamento !== undefined,
  confirmaAqui: pagamento !== undefined,
});

/** O que a página acrescenta: aceitar a encomenda (KAM-432), a resposta a um cancelamento (KAM-399) e a gestão (KAM-411). */
const partesDaLoja = ({ gestao, aprovacoes }: ContextoDoPainel["opcoes"], n: string, e: Encomenda): string =>
  `${aprovacoes === undefined ? "" : parteDaAprovacao(n, e)}${parteDaDecisao(n, e)}${gestao === undefined ? "" : parteDaGestao(e)}`;

/** O contacto ou a morada de uma encomenda, a pedido do dono. Ver a nota das duas rotas. */
async function mostrarDaEncomenda(
  { opcoes, comercio, log, metricas, falhou, sessaoDe }: ContextoDoPainel,
  c: Context,
  dado: "contacto" | "morada",
): Promise<Response> {
  metricas.pedido(dado);
  const n = nonce();
  const sessao = await sessaoDe(c.req.header("cookie"));
  if (sessao === null) {
    falhou(dado, "sem_sessao");
    return html(paginaSemSessao(n), 401, n);
  }
  const sitio = c.req.header("sec-fetch-site");
  if (sitio !== undefined && sitio !== "same-origin") {
    falhou(dado, "invalido");
    return html(paginaNaoEncontrada(n), 403, n, sessao.renovar);
  }
  // Um dos números que o cliente deixou, por inteiro (KAM-394): o mesmo pedido, e outra linha
  // no `audit_log`. Um valor desconhecido não chega ao COM.
  const ver = dado === "contacto" ? (c.req.query("ver") ?? null) : null;
  if (ver !== null && !eNumeroDeixado(ver)) {
    falhou(dado, "invalido");
    return html(paginaNaoEncontrada(n), 404, n, sessao.renovar);
  }
  const id = (c.req.param("id") ?? "").toLowerCase();
  const lida = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(id)
    ? await comercio.obterEncomenda(sessao.s.tenantId, actor(sessao.s), id)
    : ({ tipo: "erro", erro: "NOT_FOUND" } as const);
  const doDia = opcoesDaEncomenda(opcoes);
  const mostrar = async (e: Encomenda) => {
    if (dado === "contacto") {
      const r = await comercio.contactoDaEncomenda(sessao.s.tenantId, actor(sessao.s), id, ver);
      return r.tipo === "ok" ? paginaDaEncomenda(n, e, r.valor, null, partesDaLoja(opcoes, n, e), doDia) : r;
    }
    const r = await comercio.moradaDaEncomenda(sessao.s.tenantId, actor(sessao.s), id);
    return r.tipo === "ok" ? paginaDaEncomenda(n, e, null, r.valor, partesDaLoja(opcoes, n, e), doDia) : r;
  };
  const r = lida.tipo === "ok" ? await mostrar(lida.valor) : lida;
  if (typeof r === "string") {
    // Sem identificadores, máscara nem morada: só o desfecho (`OBS-I`).
    const outcome = ver === null ? "painel_contacto_mostrado" : "painel_numero_mostrado";
    log?.info({ outcome: dado === "contacto" ? outcome : "painel_morada_mostrada" });
    return html(r, 200, n, sessao.renovar);
  }
  const indisponivel = r.tipo !== "erro" || (r.erro !== "NOT_FOUND" && r.erro !== "VALIDATION_ERROR");
  falhou(dado, indisponivel ? "indisponivel" : "nao_encontrado");
  return html(paginaNaoEncontrada(n), indisponivel ? 503 : 404, n, sessao.renovar);
}

export function rotasDasEncomendas(app: Hono, contexto: ContextoDoPainel): void {
  const { opcoes, comercio, log, relogio, metricas, falhou, sessaoDe } = contexto;
  rotaDoCancelamento(app, contexto);
  rotaDaAprovacao(app, contexto);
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
    // KAM-529. Se a loja está limitada (o que fazer está na página «Canal»), e as vendas por marcar.
    const semLer: (erro: unknown) => void = (erro) => log?.excepcao(erro, "limitacao");
    const faixas = await Promise.all([
      faixaDaTroca(opcoes.troca, sessao.s.tenantId, relogio(), (erro) => log?.excepcao(erro, "troca_do_dono")),
      faixaDeReceber(opcoes, sessao.s, sessao.fase, (erro) => log?.excepcao(erro, "por_onde_recebe")),
      faixaDoLevantamento(opcoes, sessao.s, (erro) => log?.excepcao(erro, "onde_se_levanta")),
      faixaDaLimitacao(opcoes.limitacao, sessao.s.tenantId, semLer),
      faixaDasVendasPorMarcar(opcoes.limitacao, sessao.s.tenantId, semLer),
    ]);
    // KAM-399. A mesma regra: sem a leitura, a lista serve-se e a página di-lo.
    const pedidos =
      opcoes.cancelamentos === undefined
        ? ""
        : parteDosPedidos(
            await opcoes.cancelamentos.porDecidir(sessao.s.tenantId).catch((erro: unknown) => {
              log?.excepcao(erro, "cancelamentos_por_decidir");
              return null;
            }),
          );
    const porAceitar = await lerPorAceitar(contexto, sessao.s.tenantId, actor(sessao.s));
    return html(paginaDeEncomendas(n, { estado, desde, ate }, r.valor.itens, r.valor.proximo, `${faixas.join("")}${porAceitar}${pedidos}${avisos}`, opcoesDaEncomenda(opcoes).escondeOValor), 200, n, sessao.renovar);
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
    if (r.tipo === "ok") return html(paginaDaEncomenda(n, r.valor, null, null, partesDaLoja(opcoes, n, r.valor), opcoesDaEncomenda(opcoes)), 200, n, sessao.renovar);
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
  // **A morada segue a mesma regra** (KAM-395), e só muda o que se pede ao COM.
  app.post("/painel/encomendas/:id/contacto", (c) => mostrarDaEncomenda(contexto, c, "contacto"));
  app.post("/painel/encomendas/:id/morada", (c) => mostrarDaEncomenda(contexto, c, "morada"));
}
