/**
 * A página «Zonas de entrega» do painel (KAM-396), pela superfície HTTP.
 */

import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import vm from "node:vm";

import { CanalEmMemoria } from "../src/painel/canal.ts";
import { ComercioEmMemoria, ComercioPorHttp, type Actor, type Resposta } from "../src/painel/comercio.ts";
import { MetricasDoPainel } from "../src/painel/metricas.ts";
import { rotasDoPainel } from "../src/painel/rotas.ts";
import { NOME_DO_COOKIE_DO_PAINEL, RevogacoesEmMemoria, cunharSessao, novaSessao } from "../src/painel/sessao.ts";
import {
  CORPO_MAXIMO_DA_ZONA,
  GUIAO_DAS_ZONAS,
  LIMITES,
  type GravacaoDeZona,
  type Zona,
  type ZonasDoPainel,
} from "../src/painel/zonas.ts";

const TENANT_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const TENANT_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const CASO_A = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";
const SEGREDO = new Uint8Array(32).fill(7);
const INICIO = new Date("2026-12-24T09:00:00.000Z");
const ZONA: Zona = {
  id: "11111111-1111-4111-8111-111111111111", nome: "Kilamba", provincia: "Luanda", municipio: "Belas",
  bairros: ["Kilamba", "Golf 2"], precoMinor: 150_000n, currency: "AOA", activa: true, versao: 3,
};

/** O COM de duplo: a resposta que se lhe puser, e o que lhe pediram. */
class Duplo implements ZonasDoPainel {
  readonly pedidos: { tenantId: string; actor: string; zona?: GravacaoDeZona }[] = [];
  zonas = new Map<string, Zona[]>([[TENANT_A, [ZONA]], [TENANT_B, [{ ...ZONA, nome: "Da outra loja" }]]]);
  resposta: Resposta<Zona> = { tipo: "ok", valor: ZONA };
  erro: string | null = null;

  async listarZonas(tenantId: string, a: Actor): Promise<Resposta<readonly Zona[]>> {
    this.pedidos.push({ tenantId, actor: a.id });
    return this.erro === null ? { tipo: "ok", valor: this.zonas.get(tenantId) ?? [] } : { tipo: "erro", erro: this.erro };
  }

  async gravarZona(tenantId: string, a: Actor, zona: GravacaoDeZona): Promise<Resposta<Zona>> {
    this.pedidos.push({ tenantId, actor: a.id, zona });
    return this.erro === null ? this.resposta : { tipo: "erro", erro: this.erro };
  }
}

function montar(zonas: ZonasDoPainel | undefined) {
  const metricas = new MetricasDoPainel();
  const revogacoes = new RevogacoesEmMemoria();
  const app = rotasDoPainel({
    comercio: new ComercioEmMemoria(),
    zonas,
    canal: new CanalEmMemoria(),
    revogacoes,
    metricas,
    casos: { porId: async (id) => (id === CASO_A ? { tenantId: TENANT_A, fase: "activo" } : null) },
    anelDaAssinatura: [SEGREDO, null],
    relogio: () => INICIO,
  });
  return { app, metricas, revogacoes };
}

const SESSAO = novaSessao(TENANT_A, CASO_A, INICIO);
const COOKIE = `${NOME_DO_COOKIE_DO_PAINEL}=${cunharSessao(SESSAO, SEGREDO)}`;
const CORPO = {
  id: null, versao: 0, nome: "Zango", provincia: "Luanda", municipio: "Viana", bairros: ["Zango 1"], preco_kz: "2000", activa: true,
};

let n = 0;
function post(corpo: unknown, extra: Record<string, string> = {}): Request {
  n += 1;
  return new Request("http://127.0.0.1/painel/zonas", {
    method: "POST",
    headers: { "content-type": "application/json", cookie: COOKIE, "idempotency-key": `chave-da-zona-${n}-0000`, ...extra },
    body: JSON.stringify(corpo),
  });
}
const get = (cookie = COOKIE) => new Request("http://127.0.0.1/painel/zonas", { headers: { cookie } });

test("a página mostra as zonas da loja da sessão, e uma vazia para acrescentar", async () => {
  const d = new Duplo();
  d.zonas.get(TENANT_A)?.push({ ...ZONA, id: TENANT_B, nome: "<b>x", activa: false, precoMinor: 0n });
  const r = await montar(d).app.fetch(get());
  assert.equal(r.status, 200);
  const corpo = await r.text();
  assert.match(corpo, /Kilamba: 1 500 Kz/);
  assert.match(corpo, new RegExp(`data-id="${ZONA.id}" data-versao="3"`));
  assert.match(corpo, /Kilamba\nGolf 2<\/textarea>/);
  assert.match(corpo, /name="preco_kz"[^>]* value="1500"/);
  assert.match(corpo, /&lt;b&gt;x: entrega grátis \(desligada\)/);
  assert.match(corpo, /1 de 10 zonas activas/);
  assert.match(corpo, /data-id="" data-versao="0"/);
  assert.doesNotMatch(corpo, /Da outra loja|<b>x/);
  assert.deepEqual(d.pedidos, [{ tenantId: TENANT_A, actor: CASO_A }]);
});

test("sem zonas activas a página avisa que a loja não aceita entregas", async () => {
  const d = new Duplo();
  d.zonas.set(TENANT_A, []);
  assert.match(await (await montar(d).app.fetch(get())).text(), /não aceita encomendas para entregar/);
});

test("gravar leva o preço em unidade menor, e o mesmo toque grava uma vez", async () => {
  const d = new Duplo();
  const { app } = montar(d);
  const chave = { "idempotency-key": "chave-da-zona-repetida-0000" };
  assert.equal((await app.fetch(post(CORPO, chave))).status, 200);
  const { preco_kz: _, ...resto } = CORPO;
  assert.deepEqual(d.pedidos, [{ tenantId: TENANT_A, actor: CASO_A, zona: { ...resto, precoMinor: 200_000n } }]);
  const repetida = await app.fetch(post(CORPO, chave));
  assert.deepEqual([repetida.status, repetida.headers.get("idempotent-replayed")], [200, "true"]);
  assert.equal((await app.fetch(post({ ...CORPO, nome: "Outra" }, chave))).status, 422);
  assert.equal(d.pedidos.length, 1);
});

test("cada recusa do COM tem um texto que o dono entende, e o mesmo pedido pode repetir-se", async () => {
  const d = new Duplo();
  const { app, metricas } = montar(d);
  const chave = { "idempotency-key": "chave-da-zona-recusada-0000" };
  for (const [resposta, estado, texto] of [
    [{ tipo: "erro", erro: "LIMIT_EXCEEDED" }, 429, /já tem 10 zonas/],
    [{ tipo: "conflito", valor: ZONA }, 409, /activa com este nome/],
    [{ tipo: "erro", erro: "VALIDATION_ERROR" }, 400, /Confirme os campos/],
    [{ tipo: "erro", erro: "NOT_FOUND" }, 404, /Recarregue/],
    [{ tipo: "erro", erro: "UPSTREAM_DOWN" }, 503, /Tente outra vez/],
  ] as const) {
    d.resposta = resposta as Resposta<Zona>;
    const r = await app.fetch(post(CORPO, chave));
    assert.equal(r.status, estado);
    assert.match(((await r.json()) as { texto: string }).texto, texto);
  }
  d.resposta = { tipo: "conflito", valor: ZONA };
  const velha = await app.fetch(post({ ...CORPO, id: ZONA.id, versao: 2 }));
  assert.match(((await velha.json()) as { texto: string }).texto, /Outra alteração chegou primeiro/);
  assert.equal(metricas.valor("zona_gravar", "conflito"), 2);
  assert.equal(metricas.valor("zona_gravar", "limite"), 1);
  d.resposta = { tipo: "ok", valor: ZONA };
  assert.equal((await app.fetch(post(CORPO, chave))).status, 200);
});

test("o que não serve recusa-se antes do COM", async () => {
  const d = new Duplo();
  const { app } = montar(d);
  const casos: readonly (readonly [Request, number])[] = [
    ...["", "1,5", "1.5", "1,500", "15.00", "1500,50", "-1", 1500].map((preco_kz) => [post({ ...CORPO, preco_kz }), 400] as const),
    [post({ ...CORPO, preco_kz: "999999999999999" }), 400],
    [post({ ...CORPO, bairros: "Zango" }), 400],
    [post({ ...CORPO, activa: 1 }), 400],
    [post({ ...CORPO, versao: -1 }), 400],
    [post({ ...CORPO, id: undefined }), 400],
    [post([1]), 400],
    [post({ ...CORPO, lixo: "x".repeat(CORPO_MAXIMO_DA_ZONA) }), 400],
    [post(CORPO, { "idempotency-key": "x" }), 400],
    [post(CORPO, { "content-type": "text/plain" }), 415],
    [post(CORPO, { cookie: "" }), 401],
  ];
  for (const [i, [pedido, estado]] of casos.entries()) assert.equal((await app.fetch(pedido)).status, estado, `caso ${i}`);
  assert.equal((await app.fetch(get(""))).status, 401);
  assert.deepEqual(d.pedidos, []);
});

test("sessão revogada não grava; flag desligada dá 404 e COM em baixo dá 503", async () => {
  const d = new Duplo();
  const m = montar(d);
  await m.revogacoes.revogar(SESSAO);
  assert.equal((await m.app.fetch(post(CORPO))).status, 401);
  assert.deepEqual(d.pedidos, []);

  const semFlag = montar(undefined).app;
  assert.equal((await semFlag.fetch(get())).status, 404);
  assert.equal((await semFlag.fetch(post(CORPO))).status, 404);

  d.erro = "UPSTREAM_DOWN";
  assert.equal((await montar(d).app.fetch(get())).status, 503);
});

test("o cliente do COM pede todas, manda o preço em cadeia e lê-o como inteiro", async () => {
  const vistos: { url: string; tenant: string | null; corpo: Record<string, unknown> }[] = [];
  const linha = { ...ZONA, precoMinor: "150000" };
  let resposta: unknown = { tipo: "ok", valor: { zonas: [linha] } };
  const com = new ComercioPorHttp("http://com:3002", "x", async (url, init) => {
    vistos.push({ url, tenant: new Headers(init.headers).get("x-kamba-tenant"), corpo: JSON.parse(String(init.body)) });
    return Response.json(resposta);
  });
  const a = { id: CASO_A, traceId: "t" };
  assert.deepEqual(await com.listarZonas(TENANT_A, a), { tipo: "ok", valor: [ZONA] });
  resposta = { tipo: "conflito", valor: linha };
  const { currency: _, ...pedido } = ZONA;
  assert.deepEqual(await com.gravarZona(TENANT_A, a, pedido), { tipo: "conflito", valor: ZONA });
  resposta = { tipo: "erro", erro: "LIMIT_EXCEEDED" };
  assert.deepEqual(await com.gravarZona(TENANT_A, a, pedido), resposta);
  assert.deepEqual(vistos.slice(0, 2).map((v) => [v.url, v.tenant, v.corpo["todas"], v.corpo["preco_minor"], v.corpo["currency"]]), [
    ["http://com:3002/internal/delivery-zones", TENANT_A, true, undefined, undefined],
    ["http://com:3002/internal/save-delivery-zone", TENANT_A, undefined, "150000", "AOA"],
  ]);
});

test("os limites são os do COM, e uma zona com todos no máximo cabe no corpo", async () => {
  const doCom = await readFile(new URL("../../com/src/entregas/zonas.ts", import.meta.url), "utf8");
  const { nome, lugar, bairros, activas } = LIMITES;
  assert.ok(doCom.includes(`LIMITES_DA_ZONA = { nome: ${nome}, lugar: ${lugar}, bairros: ${bairros}, activas: ${activas} }`));
  const cheia = { ...CORPO, nome: "ã".repeat(nome), municipio: "ã".repeat(lugar), bairros: Array(bairros).fill("ã".repeat(nome)) };
  assert.ok(Buffer.byteLength(JSON.stringify(cheia)) < CORPO_MAXIMO_DA_ZONA);
});

test("o menu só mostra as entregas com a flag ligada", async () => {
  const antes = process.env["COM_ZONAS_DE_ENTREGA"];
  const { app } = montar(new Duplo());
  const menu = async () => (await (await app.request(get())).text()).includes('<a href="/painel/zonas">');
  try {
    delete process.env["COM_ZONAS_DE_ENTREGA"];
    assert.equal(await menu(), false);
    process.env["COM_ZONAS_DE_ENTREGA"] = "1";
    assert.equal(await menu(), true);
  } finally {
    if (antes === undefined) delete process.env["COM_ZONAS_DE_ENTREGA"];
    else process.env["COM_ZONAS_DE_ENTREGA"] = antes;
  }
});

test("o guião compila", () => {
  assert.doesNotThrow(() => new vm.Script(GUIAO_DAS_ZONAS));
});
