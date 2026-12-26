/** A ficha do produto no painel (KAM-388), pela superfície HTTP. */

import assert from "node:assert/strict";
import { test } from "node:test";
import vm from "node:vm";

import { CanalEmMemoria } from "../src/painel/canal.ts";
import { ComercioEmMemoria, ComercioPorHttp, type Actor, type Resposta } from "../src/painel/comercio.ts";
import type { DesfechoDaFicha, Ficha, FichaDoPainel, GravacaoDaFicha } from "../src/painel/ficha.ts";
import { MetricasDoPainel } from "../src/painel/metricas.ts";
import { paginaDeProdutos } from "../src/painel/pagina.ts";
import { rotasDoPainel } from "../src/painel/rotas.ts";
import { NOME_DO_COOKIE_DO_PAINEL, RevogacoesEmMemoria, cunharSessao, novaSessao } from "../src/painel/sessao.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const CASO = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";
const SEGREDO = new Uint8Array(32).fill(7);
const INICIO = new Date("2026-12-24T09:00:00.000Z");
const COOKIE = `${NOME_DO_COOKIE_DO_PAINEL}=${cunharSessao(novaSessao(TENANT, CASO, INICIO), SEGREDO)}`;
const FICHA: Ficha = {
  descricao: 'Arroz "agulha"', caracteristicas: [{ nome: "Marca", valor: "Lua" }], garantia: null, doDono: false, versao: "v1",
};

class Duplo implements FichaDoPainel {
  lida: Resposta<Ficha> = { tipo: "ok", valor: FICHA };
  resposta: Resposta<DesfechoDaFicha> = { tipo: "ok", valor: { desfecho: "gravada", ficha: { ...FICHA, versao: "v2" } } };
  readonly gravadas: GravacaoDaFicha[] = [];
  async lerFicha(tenantId: string): Promise<Resposta<Ficha>> {
    assert.equal(tenantId, TENANT);
    return this.lida;
  }
  async gravarFicha(tenantId: string, a: Actor, sku: string, g: GravacaoDaFicha): Promise<Resposta<DesfechoDaFicha>> {
    assert.deepEqual([tenantId, a.id, sku], [TENANT, CASO, "arroz"]);
    this.gravadas.push(g);
    return this.resposta;
  }
}

function montar(ficha: FichaDoPainel | undefined, revogacoes = new RevogacoesEmMemoria()) {
  const comercio = new ComercioEmMemoria();
  comercio.obterOferta = async () => ({
    tipo: "ok",
    valor: {
      sku: "arroz", nome: "Arroz", precoTipo: "fixo", precoMinor: 100_000n, currency: "AOA", stockModo: "contado",
      stockQuantidade: 3, stockReservada: 0, estado: "publicado", versao: "v1",
    } as never,
  });
  return rotasDoPainel({
    comercio, ficha, revogacoes,
    canal: new CanalEmMemoria(),
    metricas: new MetricasDoPainel(),
    casos: { porId: async (id) => (id === CASO ? { tenantId: TENANT, fase: "activo" } : null) },
    anelDaAssinatura: [SEGREDO, null],
    relogio: () => INICIO,
  });
}

const CORPO = { versao: "v1", descricao: "Arroz agulha", caracteristicas: "Marca: Lua\r\n\n Peso : 5 kg: líquido", garantia: "" };
let n = 0;
const post = (corpo: unknown, chave = `chave-da-ficha-${(n += 1)}-0000`) =>
  new Request("http://127.0.0.1/painel/produtos/arroz/ficha", {
    method: "POST",
    headers: { "content-type": "application/json", cookie: COOKIE, "idempotency-key": chave },
    body: JSON.stringify(corpo),
  });
const pagina = async (ficha: FichaDoPainel | undefined): Promise<string> =>
  (await montar(ficha).fetch(new Request("http://127.0.0.1/painel/produtos/arroz", { headers: { cookie: COOKIE } }))).text();

test("a página mostra a ficha para corrigir, escapada, e diz de onde veio", async () => {
  const d = new Duplo();
  const corpo = await pagina(d);
  assert.match(corpo, /<form class="ficha cartao" data-sku="arroz" data-versao="v1">/);
  assert.match(corpo, /<textarea name="descricao"[^>]*>\nArroz &quot;agulha&quot;<\/textarea>/);
  assert.match(corpo, />\nMarca: Lua<\/textarea>/);
  assert.match(corpo, /vieram da foto/);
  d.lida = { tipo: "ok", valor: { ...FICHA, doDono: true } };
  assert.doesNotMatch(await pagina(d), /vieram da foto/);
});

test("uma ficha recusada diz ao dono o que se passa e o que fazer, com o texto dele por corrigir", async () => {
  const d = new Duplo();
  assert.doesNotMatch(await pagina(d), /deixaram de ver/);
  d.lida = { tipo: "ok", valor: { ...FICHA, porCorrigir: true } };
  const corpo = await pagina(d);
  assert.match(corpo, /<p class="aviso">Os clientes deixaram de ver estes detalhes, .* não tira o produto da venda\. Reveja o texto e grave/);
  assert.match(corpo, />\nMarca: Lua<\/textarea>/);
});

test("a lista de produtos marca os detalhes por corrigir, e só com a flag da ficha", async () => {
  const oferta = {
    sku: "arroz", nome: "Arroz", precoTipo: "fixo", precoMinor: 100_000n, currency: "AOA", stockModo: "contado",
    stockQuantidade: 3, stockReservada: 0, estado: "publicado", versao: "v1", fichaPorCorrigir: true,
  } as never;
  assert.match(paginaDeProdutos("n", [oferta], false, false, true), /Arroz<\/a><br><strong>Detalhes por corrigir<\/strong>/);
  assert.doesNotMatch(paginaDeProdutos("n", [oferta], false), /por corrigir/);
});

test("uma ficha que não se leu não se mostra vazia, e o preço continua lá", async () => {
  const d = new Duplo();
  d.lida = { tipo: "erro", erro: "UPSTREAM_DOWN" };
  const corpo = await pagina(d);
  assert.match(corpo, /Não foi possível ler os detalhes/);
  assert.doesNotMatch(corpo, /class="ficha/);
  assert.match(corpo, /name="preco_kz"/);
});

test("com a flag desligada não há secção, e a rota é 404", async () => {
  assert.doesNotMatch(await pagina(undefined), /ficha|Detalhes/);
  assert.equal((await montar(undefined).fetch(post(CORPO))).status, 404);
});

test("gravar parte as linhas no primeiro «:», e a mesma chave não grava duas vezes", async () => {
  const d = new Duplo();
  const app = montar(d);
  const r = await app.fetch(post(CORPO, "chave-da-ficha-repetida"));
  assert.deepEqual([r.status, await r.json()], [200, { versao: "v2" }]);
  assert.deepEqual(d.gravadas, [{
    versao: "v1", descricao: "Arroz agulha", garantia: "",
    caracteristicas: [{ nome: "Marca", valor: " Lua\r" }, { nome: " Peso ", valor: " 5 kg: líquido" }],
  }]);
  const repetida = await app.fetch(post(CORPO, "chave-da-ficha-repetida"));
  assert.equal(repetida.headers.get("idempotent-replayed"), "true");
  assert.equal(d.gravadas.length, 1);
  assert.equal((await app.fetch(post({ ...CORPO, garantia: "x" }, "chave-da-ficha-repetida"))).status, 422);
});

for (const [caso, resposta, estado, texto] of [
  ["um campo", { tipo: "ok", valor: { desfecho: "invalida", campo: "garantia" } }, 400, /garantia leva até 80/],
  ["o screening", { tipo: "ok", valor: { desfecho: "recusada" } }, 422, /Não conseguimos aprovar/],
  ["outra alteração", { tipo: "conflito", valor: { desfecho: "mudou", ficha: FICHA } }, 409, /mudaram entretanto\. Copie/],
  ["o produto que já não há", { tipo: "erro", erro: "NOT_FOUND" }, 404, /já não existe/],
  ["o COM em baixo", { tipo: "erro", erro: "UPSTREAM_DOWN" }, 503, /Tente outra vez/],
] as readonly [string, Resposta<DesfechoDaFicha>, number, RegExp][]) {
  test(`uma recusa diz-se e não se guarda: ${caso}`, async () => {
    const d = new Duplo();
    d.resposta = resposta;
    const app = montar(d);
    const r = await app.fetch(post(CORPO, "chave-da-ficha-recusada"));
    assert.equal(r.status, estado);
    assert.match(((await r.json()) as { texto: string }).texto, texto);
    await app.fetch(post(CORPO, "chave-da-ficha-recusada"));
    assert.equal(d.gravadas.length, 2);
  });
}

test("um corpo sem forma não chega ao COM, e uma linha sem «:» diz como se escreve", async () => {
  const d = new Duplo();
  const app = montar(d);
  for (const corpo of [[], { ...CORPO, versao: 1 }, { ...CORPO, garantia: undefined }, "x"]) {
    assert.equal((await app.fetch(post(corpo))).status, 400);
  }
  const r = await app.fetch(post({ ...CORPO, caracteristicas: "azul" }));
  assert.match(((await r.json()) as { texto: string }).texto, /«Cor: azul»/);
  assert.equal((await app.fetch(post(CORPO, "curta"))).status, 400);
  assert.equal(d.gravadas.length, 0);
});

test("uma sessão revogada a meio não grava", async () => {
  const d = new Duplo();
  const revogacoes = new RevogacoesEmMemoria();
  let leituras = 0;
  revogacoes.revogada = async () => (leituras += 1) > 1;
  assert.equal((await montar(d, revogacoes).fetch(post(CORPO))).status, 401);
  assert.equal(d.gravadas.length, 0);
});

test("o COM recebe o sku, os três textos e a versão", async () => {
  const pedidos: [string, Record<string, unknown>][] = [];
  const http = new ComercioPorHttp("http://com", "x", (async (url: string, init: { body: string }) => {
    pedidos.push([url, JSON.parse(init.body)]);
    return new Response(JSON.stringify({ tipo: "ok", valor: FICHA }), { status: 200 });
  }) as never);
  const dono = { id: CASO, traceId: "t" };
  assert.deepEqual(await http.lerFicha(TENANT, dono, "arroz"), { tipo: "ok", valor: FICHA });
  await http.gravarFicha(TENANT, dono, "arroz", { versao: "v1", descricao: "a", caracteristicas: [], garantia: "" });
  assert.deepEqual(pedidos.map(([u]) => u), ["http://com/internal/product-details", "http://com/internal/save-product-details"]);
  const { sku, versao, descricao } = pedidos[1]?.[1] ?? {};
  assert.deepEqual([sku, versao, descricao], ["arroz", "v1", "a"]);
});

test("o guião da página compila", async () => {
  const guiao = /<script nonce="[^"]+">([\s\S]*)<\/script>/.exec(await pagina(new Duplo()))?.[1] ?? "";
  assert.match(guiao, /form\.ficha/);
  assert.doesNotThrow(() => new vm.Script(guiao));
});
