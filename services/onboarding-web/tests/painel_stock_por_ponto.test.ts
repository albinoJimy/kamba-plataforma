/**
 * Os pontos de stock e o stock de um artigo por eles, no painel (KAM-391), pela superfície HTTP.
 *
 * As barreiras do `POST` da lista medem-se no `painel_zonas.test.ts`, e as da secção no
 * `painel_ficha.test.ts`. Aqui fica o que é do stock.
 */

import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import vm from "node:vm";

import { CanalEmMemoria } from "../src/painel/canal.ts";
import { ComercioEmMemoria, ComercioPorHttp, type Actor, type Resposta } from "../src/painel/comercio.ts";
import { MetricasDoPainel } from "../src/painel/metricas.ts";
import { moldura } from "../src/painel/pagina.ts";
import { rotasDoPainel } from "../src/painel/rotas.ts";
import { NOME_DO_COOKIE_DO_PAINEL, RevogacoesEmMemoria, cunharSessao, novaSessao } from "../src/painel/sessao.ts";
import {
  LIMITES,
  type DesfechoDaReparticao,
  type GravacaoDePontoDeStock,
  type PontoDeStock,
  type Reparticao,
  type StockDaLoja,
  type StockPorPontoDoPainel,
} from "../src/painel/stock_por_ponto.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const CASO = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";
const LOJA = "22222222-0000-4000-8000-000000000001";
const SEGREDO = new Uint8Array(32).fill(7);
const INICIO = new Date("2026-12-24T09:00:00.000Z");
const COOKIE = `${NOME_DO_COOKIE_DO_PAINEL}=${cunharSessao(novaSessao(TENANT, CASO, INICIO), SEGREDO)}`;

const ARMAZEM: PontoDeStock = {
  id: "11111111-0000-4000-8000-000000000001", nome: "Armazém", levantamentoPontoId: null, activo: true, versao: 2, artigos: 0,
};
const MAIANGA: PontoDeStock = {
  id: "11111111-0000-4000-8000-000000000002", nome: "<b>Maianga", levantamentoPontoId: LOJA, activo: true, versao: 1, artigos: 1,
};
const ARTIGO = { sku: "arroz", versao: "v1", quantidade: 5, reservada: 2, pontos: [] };
const REPARTIDO = { ...ARTIGO, pontos: [{ id: MAIANGA.id, quantidade: 5, reservada: 2 }] };

class Duplo implements StockPorPontoDoPainel {
  lido: Resposta<StockDaLoja> = {
    tipo: "ok",
    valor: { pontos: [ARMAZEM, MAIANGA], levantamento: [{ id: LOJA, nome: "Maianga" }], porRepartir: 0, artigo: ARTIGO },
  };
  resposta: Resposta<DesfechoDaReparticao> = { tipo: "ok", valor: { desfecho: "gravada", artigo: { ...REPARTIDO, versao: "v2" } } };
  readonly gravados: GravacaoDePontoDeStock[] = [];
  readonly repartidos: Reparticao[] = [];
  com(campos: Partial<StockDaLoja>): this {
    if (this.lido.tipo === "ok") this.lido = { tipo: "ok", valor: { ...this.lido.valor, ...campos } };
    return this;
  }
  async lerStock(tenantId: string): Promise<Resposta<StockDaLoja>> {
    assert.equal(tenantId, TENANT);
    return this.lido;
  }
  async gravarPontoDeStock(_t: string, _a: Actor, ponto: GravacaoDePontoDeStock): Promise<Resposta<PontoDeStock>> {
    this.gravados.push(ponto);
    return { tipo: "ok", valor: ARMAZEM };
  }
  async repartirStock(tenantId: string, a: Actor, sku: string, r: Reparticao): Promise<Resposta<DesfechoDaReparticao>> {
    assert.deepEqual([tenantId, a.id, sku], [TENANT, CASO, "arroz"]);
    this.repartidos.push(r);
    return this.resposta;
  }
}

function montar(stockPorPonto: StockPorPontoDoPainel | undefined) {
  const comercio = new ComercioEmMemoria();
  comercio.obterOferta = async () => ({
    tipo: "ok",
    valor: {
      sku: "arroz", nome: "Arroz", precoTipo: "fixo", precoMinor: 100_000n, currency: "AOA", stockModo: "contado",
      stockQuantidade: 5, stockReservada: 2, estado: "publicado", versao: "v1",
    } as never,
  });
  return rotasDoPainel({
    comercio, stockPorPonto,
    stockDoDono: true,
    canal: new CanalEmMemoria(),
    revogacoes: new RevogacoesEmMemoria(),
    metricas: new MetricasDoPainel(),
    casos: { porId: async (id) => (id === CASO ? { tenantId: TENANT, fase: "activo" } : null) },
    anelDaAssinatura: [SEGREDO, null],
    relogio: () => INICIO,
  });
}

let n = 0;
const post = (caminho: string, corpo: unknown) =>
  new Request(`http://127.0.0.1${caminho}`, {
    method: "POST",
    headers: { "content-type": "application/json", cookie: COOKIE, "idempotency-key": `chave-do-stock-${(n += 1)}-0000` },
    body: JSON.stringify(corpo),
  });
const ler = async (d: StockPorPontoDoPainel | undefined, caminho = "/painel/pontos-de-stock") => {
  const r = await montar(d).fetch(new Request(`http://127.0.0.1${caminho}`, { headers: { cookie: COOKIE } }));
  return { estado: r.status, corpo: await r.text() };
};
const produto = async (d: StockPorPontoDoPainel | undefined) => (await ler(d, "/painel/produtos/arroz")).corpo;
const PONTO = { id: null, versao: 0, nome: "Viana", levantamento: "", activo: true };
const EM_CADA = { versao: "v1", pontos: [{ id: ARMAZEM.id, quantidade: "3" }, { id: MAIANGA.id, quantidade: "0" }] };

test("a página mostra os pontos, a loja que cada um serve, e um vazio para acrescentar", async () => {
  const { corpo } = await ler(new Duplo());
  assert.match(corpo, new RegExp(`data-id="${ARMAZEM.id}" data-versao="2"`));
  assert.match(corpo, new RegExp(`<option value="${LOJA}" selected>Maianga</option>`));
  assert.match(corpo, /Tem 1 artigo com stock/);
  assert.match(corpo, /2 de 10 pontos activos/);
  assert.match(corpo, /data-id="" data-versao="0"/);
  assert.doesNotMatch(corpo, /<b>Maianga|class="aviso"|um só total/);
});

test("a página diz o que falta: um só ponto, produtos por repartir e uma loja sem stock ligado", async () => {
  assert.match((await ler(new Duplo().com({ pontos: [ARMAZEM] }))).corpo, /Com um só ponto, tudo fica como está/);
  const { corpo } = await ler(new Duplo().com({
    porRepartir: 3, levantamento: [{ id: LOJA, nome: "Maianga" }, { id: TENANT, nome: "Talatona" }],
  }));
  assert.match(corpo, /3 produtos ainda têm um só total/);
  assert.match(corpo, /Sem stock ligado: Talatona\./);
});

test("a ligação a um ponto de levantamento desligado não se perde ao gravar o resto", async () => {
  const { corpo } = await ler(new Duplo().com({ levantamento: [] }));
  assert.match(corpo, new RegExp(`<option value="${LOJA}" selected>Um ponto de levantamento desligado`));
});

test("gravar um ponto leva a loja, ou nenhuma, e um corpo sem forma não chega ao COM", async () => {
  const d = new Duplo();
  const app = montar(d);
  assert.equal((await app.fetch(post("/painel/pontos-de-stock", PONTO))).status, 200);
  assert.equal((await app.fetch(post("/painel/pontos-de-stock", { ...PONTO, levantamento: LOJA }))).status, 200);
  assert.deepEqual(d.gravados.map((p) => [p.nome, p.levantamentoPontoId]), [["Viana", null], ["Viana", LOJA]]);
  for (const campos of [{ id: 1 }, { versao: "0" }, { nome: null }, { levantamento: null }, { activo: "sim" }]) {
    assert.equal((await app.fetch(post("/painel/pontos-de-stock", { ...PONTO, ...campos }))).status, 400, JSON.stringify(campos));
  }
  assert.equal(d.gravados.length, 2);
});

test("com um só ponto a página do produto fica como sempre", async () => {
  const corpo = await produto(new Duplo().com({ pontos: [ARMAZEM] }));
  assert.doesNotMatch(corpo, /Stock em cada ponto/);
  assert.match(corpo, /name="stock"/);
});

test("por repartir, pede a quantidade em cada ponto sem a adivinhar, e o total continua lá", async () => {
  const corpo = await produto(new Duplo());
  assert.match(corpo, new RegExp(`data-ponto="${ARMAZEM.id}"[^>]* value=""`));
  assert.match(corpo, /tem um só total/);
  assert.match(corpo, /name="stock"/);
  assert.doesNotMatch(corpo, /name="juntar"|<b>Maianga/);
});

test("repartido, mostra o que há em cada um e as reservadas, e o total deixa de se escrever", async () => {
  const corpo = await produto(new Duplo().com({ artigo: REPARTIDO }));
  assert.match(corpo, new RegExp(`Maianga \\(2 reservadas\\) <input data-ponto="${MAIANGA.id}"[^>]* value="5"`));
  assert.match(corpo, new RegExp(`data-ponto="${ARMAZEM.id}"[^>]* value="0"`));
  assert.match(corpo, /name="juntar"/);
  assert.match(corpo, /5 em stock/);
  assert.doesNotMatch(corpo, /name="stock"/);
});

test("o que não se leu não se mostra vazio, e o preço continua lá", async () => {
  const d = new Duplo();
  d.lido = { tipo: "erro", erro: "UPSTREAM_DOWN" };
  const corpo = await produto(d);
  assert.match(corpo, /Não foi possível ler o stock por ponto/);
  assert.match(corpo, /name="preco_kz"/);
  assert.equal((await ler(d)).estado, 503);
});

test("repartir leva números, e juntar leva nenhum ponto", async () => {
  const d = new Duplo();
  const app = montar(d);
  const r = await app.fetch(post("/painel/produtos/arroz/stock", EM_CADA));
  assert.deepEqual([r.status, await r.json()], [200, { versao: "v2" }]);
  assert.equal((await app.fetch(post("/painel/produtos/arroz/stock", { versao: "v1", pontos: [] }))).status, 200);
  assert.deepEqual(d.repartidos, [
    { versao: "v1", pontos: [{ id: ARMAZEM.id, quantidade: 3 }, { id: MAIANGA.id, quantidade: 0 }] },
    { versao: "v1", pontos: [] },
  ]);
});

test("um campo em branco não é zero, e um corpo sem forma não chega ao COM", async () => {
  const d = new Duplo();
  const app = montar(d);
  for (const quantidade of ["", "-1", "2,5", "1000001", "12345678"]) {
    const r = await app.fetch(post("/painel/produtos/arroz/stock", { versao: "v1", pontos: [{ id: ARMAZEM.id, quantidade }] }));
    assert.equal(r.status, 400, quantidade);
    assert.match(((await r.json()) as { texto: string }).texto, /escreva 0/);
  }
  for (const corpo of [{}, { ...EM_CADA, versao: 1 }, { versao: "v1", pontos: [null] }, { versao: "v1", pontos: [{ id: "a", quantidade: 1 }] }]) {
    assert.equal((await app.fetch(post("/painel/produtos/arroz/stock", corpo))).status, 400);
  }
  assert.equal(d.repartidos.length, 0);
});

for (const [resposta, estado, texto] of [
  [{ tipo: "ok", valor: { desfecho: "abaixo_do_reservado" } }, 409, /abaixo das reservadas/],
  [{ tipo: "ok", valor: { desfecho: "encomenda_por_caber" } }, 409, /não cabe em nenhum ponto/],
  [{ tipo: "ok", valor: { desfecho: "reservas_por_acertar" } }, 409, /não batem certo/],
  [{ tipo: "ok", valor: { desfecho: "ponto_desligado" } }, 409, /já não está activo/],
  [{ tipo: "conflito", valor: { desfecho: "mudou", artigo: ARTIGO } }, 409, /talvez por uma venda/],
  [{ tipo: "erro", erro: "NOT_FOUND" }, 404, /já não existe/],
  [{ tipo: "erro", erro: "VALIDATION_ERROR" }, 400, /Recarregue/],
  [{ tipo: "erro", erro: "UPSTREAM_DOWN" }, 503, /Tente outra vez/],
] as readonly [Resposta<DesfechoDaReparticao>, number, RegExp][]) {
  test(`uma recusa diz-se: ${JSON.stringify(resposta).slice(0, 60)}`, async () => {
    const d = new Duplo();
    d.resposta = resposta;
    const r = await montar(d).fetch(post("/painel/produtos/arroz/stock", EM_CADA));
    assert.equal(r.status, estado);
    assert.match(((await r.json()) as { texto: string }).texto, texto);
  });
}

test("com a flag desligada não há página, secção nem ligação no menu", async () => {
  assert.equal((await ler(undefined)).estado, 404);
  assert.doesNotMatch(await produto(undefined), /Stock em cada ponto/);
  const app = montar(undefined);
  assert.equal((await app.fetch(post("/painel/pontos-de-stock", PONTO))).status, 404);
  assert.equal((await app.fetch(post("/painel/produtos/arroz/stock", EM_CADA))).status, 404);
  const antes = process.env["COM_PONTOS_DE_STOCK"];
  try {
    delete process.env["COM_PONTOS_DE_STOCK"];
    assert.doesNotMatch(moldura("n", "t", ""), /pontos-de-stock/);
    process.env["COM_PONTOS_DE_STOCK"] = "1";
    assert.match(moldura("n", "t", ""), /href="\/painel\/pontos-de-stock"/);
  } finally {
    if (antes === undefined) delete process.env["COM_PONTOS_DE_STOCK"];
    else process.env["COM_PONTOS_DE_STOCK"] = antes;
  }
});

/** Corre o guião da página com um formulário de duplo, e devolve o corpo do pedido. */
async function enviar(pagina: string, submitter: { name: string } | null): Promise<unknown> {
  const guiao = /<script nonce="[^"]+">([\s\S]*)<\/script>/.exec(pagina)?.[1] ?? "";
  const pedidos: { url: string; corpo: unknown }[] = [];
  let ouvinte: (ev: unknown) => Promise<void> = async () => {};
  const formulario = {
    dataset: { sku: "arroz", versao: "v1" }, elements: {},
    querySelector: () => ({}),
    querySelectorAll: () => [{ dataset: { ponto: "p1" }, value: " 3 " }, { dataset: { ponto: "p2" }, value: "0" }],
    addEventListener: (_: string, f: typeof ouvinte) => { ouvinte = f; },
  };
  new vm.Script(guiao).runInNewContext({
    document: { querySelectorAll: (q: string) => (q === "form.stock" ? [formulario] : []) },
    crypto: { randomUUID: () => "u" }, window: { location: { reload() {} } },
    fetch: async (url: string, o: { body: string }) => { pedidos.push({ url, corpo: JSON.parse(o.body) }); return { ok: true }; },
  });
  await ouvinte({ preventDefault() {}, submitter });
  return pedidos;
}

test("o guião envia cada ponto com a quantidade, e o botão de juntar nenhum", async () => {
  const pagina = await produto(new Duplo().com({ artigo: REPARTIDO }));
  const url = "/painel/produtos/arroz/stock";
  assert.deepEqual(await enviar(pagina, { name: "" }), [
    { url, corpo: { versao: "v1", pontos: [{ id: "p1", quantidade: "3" }, { id: "p2", quantidade: "0" }] } },
  ]);
  assert.deepEqual(await enviar(pagina, { name: "juntar" }), [{ url, corpo: { versao: "v1", pontos: [] } }]);
});

test("o COM recebe os nomes da API interna, e os limites são os dele", async () => {
  const pedidos: [string, Record<string, unknown>][] = [];
  const http = new ComercioPorHttp("http://com", "x", (async (url: string, init: { body: string }) => {
    const { actor: _a, trace_id: _t, ...corpo } = JSON.parse(init.body);
    pedidos.push([url.replace("http://com/internal/", ""), corpo]);
    return new Response(JSON.stringify({ tipo: "ok", valor: {} }), { status: 200 });
  }) as never);
  const dono = { id: CASO, traceId: "t" };
  await http.lerStock(TENANT, dono, "arroz");
  await http.gravarPontoDeStock(TENANT, dono, { id: null, versao: 0, nome: "V", levantamentoPontoId: LOJA, activo: true });
  await http.repartirStock(TENANT, dono, "arroz", { versao: "v1", pontos: [] });
  assert.deepEqual(pedidos, [
    ["stock-points", { sku: "arroz" }],
    ["save-stock-point", { id: null, versao: 0, nome: "V", activo: true, levantamento_ponto_id: LOJA }],
    ["split-stock", { sku: "arroz", versao: "v1", pontos: [] }],
  ]);
  const doCom = await readFile(new URL("../../com/src/stock/pontos.ts", import.meta.url), "utf8");
  assert.match(doCom, new RegExp(`LIMITES_DO_PONTO_DE_STOCK = \\{ nome: ${LIMITES.nome}, activos: ${LIMITES.activos} \\}`));
});
