/**
 * O stock por ponto da loja (KAM-391): gravar um ponto, repartir um artigo, e as três rotas.
 *
 * A base é um duplo que guarda pontos e níveis. O que só a base real prova (a soma, a reserva no
 * ponto, a última unidade) corre em `db/tests_encomendas/test_pontos_de_stock.py`.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import { Logger } from "@kamba/core-ts/logger";

import type { OperacoesDoCom } from "../src/adapters/registo_proprio/index.ts";
import { CABECALHO_INTERNO, CABECALHO_TENANT } from "../src/api/interna.ts";
import { createApp } from "../src/app.ts";
import type { ClienteSql, Ctx } from "../src/port/index.ts";
import { SQL_AJUSTAR_STOCK } from "../src/produtos/index.ts";
import {
  operacoesDoStockPorPonto,
  SQL_ALTERAR_PONTO_DE_STOCK,
  SQL_CRIAR_PONTO_DE_STOCK,
  SQL_JUNTAR_TODOS,
  SQL_LOJAS_PARA_LEVANTAR,
  SQL_OFERTA_POR_PONTOS,
  SQL_PONTOS_DE_STOCK,
  SQL_POR_REPARTIR,
  SQL_REPARTIR,
  SQL_STOCK_NOS_PONTOS,
  SQL_TRANCAR_OFERTA_POR_PONTOS,
  type GravacaoDePontoDeStock,
  type PontoDeStock,
  type StockNoPonto,
} from "../src/stock/index.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const DONO = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";
const LOJA = "22222222-0000-4000-8000-000000000001";
const CREDENCIAL = "ensaio-stock";
const VERSAO = "2026-12-26T10:00:00.000001Z";

const ctx = (kind: Ctx["actor"]["kind"] = "dono"): Ctx => ({ tenantId: TENANT, actor: { kind, id: DONO }, traceId: "t" });

let serie = 0;
const ponto = (nome: string, campos: Partial<PontoDeStock> = {}): PontoDeStock => ({
  id: `11111111-0000-4000-8000-${String(++serie).padStart(12, "0")}`,
  nome, levantamentoPontoId: null, activo: true, versao: 1, artigos: 0, ...campos,
});

/** `falhas`: as excepções que as próximas escritas lançam, por ordem. */
function base(pontos: PontoDeStock[] = [], niveis: StockNoPonto[] = [], falhas: Record<string, string>[] = []) {
  const visto = { autores: [] as unknown[], auditoria: [] as unknown[][], eventos: [] as [string, unknown][], conferido: 0, juntou: 0, esperas: [] as number[] };
  const oferta = { quantidade: 5 as number | null, versao: 1 };
  const soma = (campo: "quantidade" | "reservada") => niveis.reduce((s, n) => s + n[campo], 0);
  const cliente: ClienteSql = {
    async query(sql, p = []) {
      if (sql.includes("audit_append")) { visto.auditoria.push([...p]); return { rows: [{}] }; }
      if (sql.includes("evt_emitir")) { visto.eventos.push([String(p[0]), p]); return { rows: [{ event_id: "e" }] }; }
      assert.equal(p[0], TENANT);
      if (sql === SQL_PONTOS_DE_STOCK) return { rows: pontos.map((x) => ({ ...x, levantamento_ponto_id: x.levantamentoPontoId })) };
      if (sql === SQL_LOJAS_PARA_LEVANTAR) return { rows: [{ id: LOJA, nome: "Maianga" }] };
      if (sql === SQL_POR_REPARTIR) return { rows: [{ quantos: 3 }] };
      if (sql === SQL_TRANCAR_OFERTA_POR_PONTOS) return { rows: [{}] };
      if (sql === SQL_STOCK_NOS_PONTOS) return { rows: niveis.map((n) => ({ ...n, ponto_id: n.id })) };
      if (sql === SQL_OFERTA_POR_PONTOS) {
        return { rows: p[1] !== "A" ? [] : [{
          sku: "A", stock_modo: "exato", stock_verificado_at: null, stock_quantidade: oferta.quantidade,
          stock_reservada: soma("reservada"), versao: VERSAO.replace("1Z", `${oferta.versao}Z`),
        }] };
      }
      if (sql === SQL_AJUSTAR_STOCK) { visto.conferido++; return { rows: [{}] }; }
      if (sql === SQL_JUNTAR_TODOS) { visto.juntou++; return { rows: [{ quantos: 1 }] }; }
      const falha = falhas.shift();
      if (falha !== undefined) throw Object.assign(new Error("base"), falha);
      if (sql === SQL_REPARTIR) {
        const [ids, quantidades] = [p[2] as string[], p[3] as number[]];
        const antes = niveis.splice(0);
        if (ids.length > 0) {
          const todos = new Set([...antes.map((n) => n.id), ...ids]);
          for (const id of todos) {
            const i = ids.indexOf(id);
            niveis.push({ id, quantidade: i < 0 ? 0 : (quantidades[i] ?? 0), reservada: antes.find((n) => n.id === id)?.reservada ?? 0 });
          }
          oferta.quantidade = soma("quantidade");
        }
        oferta.versao++;
        return { rows: [{ sku: p[1] }] };
      }
      if (sql === SQL_CRIAR_PONTO_DE_STOCK) {
        pontos.push(ponto(String(p[1]), { levantamentoPontoId: p[2] as string | null, activo: p[3] === true }));
        visto.autores.push(p[4]);
        return { rows: [{ id: pontos.at(-1)?.id }] };
      }
      assert.equal(sql, SQL_ALTERAR_PONTO_DE_STOCK);
      const i = pontos.findIndex((x) => x.id === p[1] && x.versao === p[2]);
      const antes = pontos[i];
      if (antes === undefined) return { rows: [] };
      pontos[i] = { ...antes, nome: String(p[3]), levantamentoPontoId: p[4] as string | null, activo: p[5] === true, versao: antes.versao + 1 };
      return { rows: [{ id: antes.id }] };
    },
  };
  const operacoes = operacoesDoStockPorPonto(async (_t, trabalho) => trabalho(cliente), async (ms) => { visto.esperas.push(ms); });
  return { pontos, niveis, oferta, visto, operacoes };
}

const NOVO: GravacaoDePontoDeStock = { id: null, versao: 0, nome: "Armazém", levantamentoPontoId: null, activo: true };
const RECUSADO = { tipo: "erro", erro: "VALIDATION_ERROR" };

// ------------------------------------------------------------- os pontos

test("o dono cria um ponto, e repetir o pedido devolve o mesmo", async () => {
  const b = base();
  const criado = await b.operacoes.gravar(ctx(), { ...NOVO, nome: "  Armazém " });
  assert.ok(criado.tipo === "ok");
  assert.deepEqual([criado.valor.nome, criado.valor.levantamentoPontoId], ["Armazém", null]);
  assert.deepEqual(await b.operacoes.gravar(ctx(), NOVO), criado);
  assert.deepEqual([b.pontos.length, b.visto.autores], [1, [DONO]]);
});

test("alterar pede a versão lida, e a mesma alteração outra vez não é um conflito", async () => {
  const b = base([ponto("Armazém")]);
  const nova = { ...NOVO, id: b.pontos[0]?.id ?? "", versao: 1, levantamentoPontoId: LOJA };
  const mudado = await b.operacoes.gravar(ctx(), nova);
  assert.ok(mudado.tipo === "ok" && mudado.valor.versao === 2);
  assert.deepEqual(await b.operacoes.gravar(ctx(), nova), mudado);
  assert.equal((await b.operacoes.gravar(ctx(), { ...nova, nome: "Outro" })).tipo, "conflito");
});

test("dois pontos activos não têm o mesmo nome nem servem a mesma loja", async () => {
  const b = base([ponto("Sapú", { levantamentoPontoId: LOJA }), ponto("Zango", { activo: false })]);
  for (const campos of [{ nome: "SAPU" }, { nome: "Outro", levantamentoPontoId: LOJA }]) {
    const r = await b.operacoes.gravar(ctx(), { ...NOVO, ...campos });
    assert.ok(r.tipo === "conflito", JSON.stringify(campos));
    assert.equal((r.valor as PontoDeStock).nome, "Sapú");
  }
  assert.equal((await b.operacoes.gravar(ctx(), { ...NOVO, nome: "Zango" })).tipo, "ok");
});

test("um ponto com stock não se desliga, e desligar o penúltimo junta os artigos", async () => {
  const cheio = base([ponto("A", { artigos: 2 }), ponto("B")]);
  const desligar = (p: PontoDeStock | undefined) => ({ ...NOVO, id: p?.id ?? "", nome: p?.nome ?? "", versao: 1, activo: false });
  assert.deepEqual(await cheio.operacoes.gravar(ctx(), desligar(cheio.pontos[0])), RECUSADO);
  assert.equal((await cheio.operacoes.gravar(ctx(), desligar(cheio.pontos[1]))).tipo, "ok");
  assert.equal(cheio.visto.juntou, 1);
  const tres = base([ponto("A"), ponto("B"), ponto("C")]);
  assert.equal((await tres.operacoes.gravar(ctx(), desligar(tres.pontos[0]))).tipo, "ok");
  assert.equal(tres.visto.juntou, 0);
});

test("o que a base recusa sai com o seu código, e um nome que chegou primeiro relê-se", async () => {
  for (const [constraint, esperado] of [
    ["stock_points_dez_activos", { tipo: "erro", erro: "LIMIT_EXCEEDED" }],
    ["stock_points_com_stock", RECUSADO],
    ["stock_points_levantamento_do_mesmo_tenant_fk", RECUSADO],
  ] as const) {
    assert.deepEqual(await base([], [], [{ constraint }]).operacoes.gravar(ctx(), NOVO), esperado, constraint);
  }
  assert.equal((await base([], [], [{ constraint: "stock_points_nome_uq" }]).operacoes.gravar(ctx(), NOVO)).tipo, "ok");
  await assert.rejects(() => base([], [], [{ constraint: "outra_ck" }]).operacoes.gravar(ctx(), NOVO));
});

test("só o dono grava, e o que a base recusaria não chega lá", async () => {
  const b = base();
  for (const [quem, campos] of [
    [ctx("agente"), {}], [ctx(), { nome: " " }], [ctx(), { nome: "a".repeat(25) }], [ctx(), { nome: "999 000 391" }],
    [ctx(), { versao: 1 }], [ctx(), { id: "x", versao: 1 }], [ctx(), { levantamentoPontoId: "maianga" }],
  ] as readonly [Ctx, Partial<GravacaoDePontoDeStock>][]) {
    assert.deepEqual(await b.operacoes.gravar(quem, { ...NOVO, ...campos }), RECUSADO, JSON.stringify(campos));
  }
  assert.deepEqual(b.pontos, []);
  assert.deepEqual(await b.operacoes.listar(ctx("agente"), null), RECUSADO);
});

// ------------------------------------------------------------- repartir

const [A, B] = [ponto("A"), ponto("B")];
const pedido = (a: number, b: number, versao = VERSAO) => ({
  sku: "A", versao, pontos: [{ id: A.id, quantidade: a }, { id: B.id, quantidade: b }],
});

test("repartir grava a soma, confere, audita e emite, e repetido não faz nada", async () => {
  const b = base([A, B]);
  const r = await b.operacoes.repartir(ctx(), pedido(4, 6));
  assert.ok(r.tipo === "ok" && r.valor.desfecho === "gravada");
  assert.equal(r.valor.artigo.quantidade, 10);
  assert.deepEqual(b.visto.eventos.map(([tipo]) => tipo), ["stock.adjusted"]);
  assert.deepEqual([b.visto.conferido, b.visto.auditoria.length], [1, 1]);
  assert.match(JSON.stringify(b.visto.auditoria), new RegExp(`${A.id}=4,${B.id}=6`));
  // Com a versão velha: a resposta da primeira perdeu-se.
  assert.equal((await b.operacoes.repartir(ctx(), pedido(4, 6))).tipo, "ok");
  assert.deepEqual([b.visto.conferido, b.visto.auditoria.length], [1, 1]);
});

test("com o mesmo total não há evento, e um ponto fora do pedido fica a zero", async () => {
  const b = base([A, B], [{ id: A.id, quantidade: 3, reservada: 0 }, { id: B.id, quantidade: 2, reservada: 0 }]);
  const r = await b.operacoes.repartir(ctx(), { ...pedido(0, 0), pontos: [{ id: A.id, quantidade: 5 }] });
  assert.ok(r.tipo === "ok" && r.valor.desfecho === "gravada");
  assert.deepEqual(r.valor.artigo.pontos.map((p) => p.quantidade), [5, 0]);
  assert.deepEqual([b.visto.eventos, b.visto.auditoria.length], [[], 1]);
});

test("abaixo do limiar avisa com o que sobra para vender", async () => {
  const b = base([A, B], [{ id: A.id, quantidade: 5, reservada: 2 }]);
  await b.operacoes.repartir(ctx(), pedido(3, 0));
  assert.deepEqual(b.visto.eventos.map(([tipo]) => tipo), ["stock.adjusted", "stock.low"]);
  assert.match(JSON.stringify(b.visto.eventos[1]), /\\"qty\\":1/);
});

test("uma venda a meio dá conflito com o que há agora", async () => {
  const b = base([A, B]);
  b.oferta.versao = 2;
  const r = await b.operacoes.repartir(ctx(), pedido(4, 6));
  assert.ok(r.tipo === "conflito");
  assert.equal(b.niveis.length, 0);
});

test("menos do que o reservado num ponto não se grava, mesmo com o total a chegar", async () => {
  const b = base([A, B], [{ id: A.id, quantidade: 5, reservada: 2 }]);
  assert.deepEqual(await b.operacoes.repartir(ctx(), pedido(1, 9)), { tipo: "ok", valor: { desfecho: "abaixo_do_reservado" } });
  assert.deepEqual(await b.operacoes.repartir(ctx(), { ...pedido(0, 0), pontos: [{ id: B.id, quantidade: 9 }] }),
    { tipo: "ok", valor: { desfecho: "abaixo_do_reservado" } });
  assert.equal(b.visto.auditoria.length, 0);
});

test("voltar a um só total guarda o que havia, e não conta como conferido", async () => {
  const b = base([A, B], [{ id: A.id, quantidade: 5, reservada: 2 }]);
  const r = await b.operacoes.repartir(ctx(), { ...pedido(0, 0), pontos: [] });
  assert.ok(r.tipo === "ok" && r.valor.desfecho === "gravada");
  assert.deepEqual([r.valor.artigo.pontos, r.valor.artigo.quantidade, b.visto.conferido, b.visto.eventos], [[], 5, 0, []]);
});

test("as recusas da base saem com o desfecho, e o que está ocupado repete-se", async () => {
  for (const [constraint, desfecho] of [
    ["stock_levels_nao_sobrevende_ck", "abaixo_do_reservado"],
    ["stock_levels_reservas_por_caber", "encomenda_por_caber"],
    ["stock_levels_reservas_divergem", "reservas_por_acertar"],
    ["stock_levels_ponto_activo", "ponto_desligado"],
  ] as const) {
    assert.deepEqual(await base([A, B], [], [{ constraint }]).operacoes.repartir(ctx(), pedido(1, 1)), { tipo: "ok", valor: { desfecho } });
  }
  const ocupado = base([A, B], [], [{ code: "55P03" }, { code: "40P01" }]);
  assert.equal((await ocupado.operacoes.repartir(ctx(), pedido(4, 6))).tipo, "ok");
  assert.deepEqual(ocupado.visto.esperas, [100, 400]);
  const sempre = base([A, B], [], Array.from({ length: 3 }, () => ({ code: "55P03" })));
  assert.deepEqual(await sempre.operacoes.repartir(ctx(), pedido(4, 6)), { tipo: "erro", erro: "UPSTREAM_DOWN" });
  await assert.rejects(() => base([A, B], [], [{ code: "08006" }]).operacoes.repartir(ctx(), pedido(4, 6)));
});

test("quem já esperou os 3 s por uma tranca não recomeça: o painel desiste aos 5 s (KAM-539)", async (t) => {
  let agora = 0;
  t.mock.method(performance, "now", () => (agora += 3_000));
  const presa = base([A, B], [], [{ code: "55P03" }]);
  assert.deepEqual(await presa.operacoes.repartir(ctx(), pedido(4, 6)), { tipo: "erro", erro: "UPSTREAM_DOWN" });
  assert.deepEqual(presa.visto.esperas, []);
});

test("um pedido sem forma, ou de quem não é o dono, não chega à base", async () => {
  const b = base([A, B]);
  assert.deepEqual(await b.operacoes.repartir(ctx("agente"), pedido(1, 1)), RECUSADO);
  for (const campos of [
    { versao: "ontem" }, { sku: " " }, { pontos: [{ id: "x", quantidade: 1 }] }, { pontos: [{ id: A.id, quantidade: -1 }] },
    { pontos: [{ id: A.id, quantidade: 1.5 }] }, { pontos: [{ id: A.id, quantidade: 1 }, { id: A.id.toUpperCase(), quantidade: 1 }] },
    { pontos: Array.from({ length: 11 }, () => ({ id: ponto("x").id, quantidade: 1 })) },
  ]) {
    assert.deepEqual(await b.operacoes.repartir(ctx(), { ...pedido(1, 1), ...campos }), RECUSADO, JSON.stringify(campos));
  }
  assert.deepEqual(await b.operacoes.repartir(ctx(), { ...pedido(1, 1), sku: "Z" }), { tipo: "erro", erro: "NOT_FOUND" });
});

// ------------------------------------------------------------- as rotas

function montar(b: ReturnType<typeof base> | null) {
  const log = new Logger("com", { destino: { write: () => true } });
  const app = createApp(log, { log, credencial: CREDENCIAL, operacoes: {} as OperacoesDoCom, stock: b?.operacoes });
  return async (rota: string, corpo: Record<string, unknown>) => {
    const r = await app.request(rota, {
      method: "POST",
      headers: { [CABECALHO_INTERNO]: CREDENCIAL, [CABECALHO_TENANT]: TENANT },
      body: JSON.stringify({ ...corpo, actor: { kind: "dono", id: DONO }, trace_id: "t" }),
    });
    return [r.status, await r.json()] as [number, any];
  };
}
const CORPO = { id: null, versao: 0, nome: "Armazém", levantamento_ponto_id: LOJA, activo: true };

test("com a flag desligada as três rotas dão 501", async () => {
  const pedir = montar(null);
  assert.equal((await pedir("/internal/stock-points", {}))[0], 501);
  assert.equal((await pedir("/internal/save-stock-point", CORPO))[0], 501);
  assert.equal((await pedir("/internal/split-stock", pedido(1, 1)))[0], 501);
});

test("as rotas gravam, listam e repartem, e um corpo sem forma é 400", async () => {
  const pedir = montar(base([A, B]));
  assert.equal((await pedir("/internal/save-stock-point", CORPO))[0], 200);
  assert.equal((await pedir("/internal/split-stock", pedido(1, 2)))[1].valor.desfecho, "gravada");
  const [, lista] = await pedir("/internal/stock-points", { sku: "A" });
  assert.deepEqual(
    [lista.valor.pontos.length, lista.valor.pontos[2].levantamentoPontoId, lista.valor.levantamento, lista.valor.porRepartir],
    [3, LOJA, [{ id: LOJA, nome: "Maianga" }], 3],
  );
  assert.deepEqual(lista.valor.artigo.pontos.map((p: StockNoPonto) => p.quantidade), [1, 2]);
  assert.equal("modo" in lista.valor.artigo, false);
  assert.equal("artigo" in (await pedir("/internal/stock-points", {}))[1].valor, false);
  assert.equal((await pedir("/internal/stock-points", { sku: "Z" }))[0], 404);
  assert.equal((await pedir("/internal/stock-points", { sku: 3 }))[0], 400);
  for (const campos of [{ id: 3 }, { versao: "0" }, { nome: null }, { activo: "sim" }, { levantamento_ponto_id: 3 }]) {
    assert.equal((await pedir("/internal/save-stock-point", { ...CORPO, ...campos }))[0], 400, JSON.stringify(campos));
  }
  for (const campos of [{ sku: 1 }, { versao: 1 }, { pontos: {} }, { pontos: [null] }, { pontos: [{ id: A.id, quantidade: "1" }] }]) {
    assert.equal((await pedir("/internal/split-stock", { ...pedido(1, 1), ...campos }))[0], 400, JSON.stringify(campos));
  }
});
