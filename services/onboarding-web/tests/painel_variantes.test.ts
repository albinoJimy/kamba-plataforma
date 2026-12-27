/**
 * As variantes de um produto no painel (KAM-389), pela superfície HTTP. As barreiras comuns do `POST` medem-se
 * no `painel_ficha.test.ts`.
 */

import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";

import { CanalEmMemoria } from "../src/painel/canal.ts";
import { ComercioEmMemoria, ComercioPorHttp, type Actor, type Resposta } from "../src/painel/comercio.ts";
import type { FichaDoPainel } from "../src/painel/ficha.ts";
import { TEXTOS_DA_LINHA } from "../src/painel/importacao.ts";
import { MetricasDoPainel } from "../src/painel/metricas.ts";
import { rotasDoPainel } from "../src/painel/rotas.ts";
import { NOME_DO_COOKIE_DO_PAINEL, RevogacoesEmMemoria, cunharSessao, novaSessao } from "../src/painel/sessao.ts";
import type { StockPorPontoDoPainel } from "../src/painel/stock_por_ponto.ts";
import {
  CORPO_MAXIMO_DAS_VARIANTES,
  LIMITES,
  type DesfechoDasVariantes,
  type GravacaoDasVariantes,
  type LojaComVariantes,
  type VariantesDoPainel,
} from "../src/painel/variantes.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const CASO = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";
const SEGREDO = new Uint8Array(32).fill(7);
const INICIO = new Date("2026-12-24T09:00:00.000Z");
const COOKIE = `${NOME_DO_COOKIE_DO_PAINEL}=${cunharSessao(novaSessao(TENANT, CASO, INICIO), SEGREDO)}`;

const valor = (nome: string) => ({ nome, chave: nome.toLowerCase() });
const combinacao = (...nomes: string[]) => ({
  sku: `polo-${nomes.join("-")}`.toLowerCase(), nome: `Polo (${nomes.join(", ")})`, valores: nomes.map((n) => n.toLowerCase()), publicada: true,
  precoTipo: "fixo" as const, precoMinor: 750_000n, stockQuantidade: 4, stockReservada: 0, repartido: false,
});
const SIMPLES: VariantesDoPainel = { sku: "polo", nome: "Polo <b>", eixos: [], combinacoes: [], versao: "v0" };
const COM: VariantesDoPainel = {
  sku: "polo", nome: "Polo", versao: "v1",
  eixos: [{ ...valor("Cor"), valores: [valor("Azul"), valor("Preto")] }, { ...valor("Tamanho"), valores: [valor("M"), valor("L")] }],
  combinacoes: [
    combinacao("Azul", "M"),
    { ...combinacao("Azul", "L"), precoMinor: 800_050n, stockReservada: 1 },
    { ...combinacao("Preto", "L"), repartido: true },
  ],
};

class Duplo implements LojaComVariantes {
  lidas: Resposta<VariantesDoPainel> = { tipo: "ok", valor: COM };
  resposta: Resposta<DesfechoDasVariantes> = { tipo: "ok", valor: { desfecho: "gravada" } };
  readonly gravadas: GravacaoDasVariantes[] = [];
  async lerVariantes(tenantId: string): Promise<Resposta<VariantesDoPainel>> {
    assert.equal(tenantId, TENANT);
    return this.lidas;
  }
  async gravarVariantes(tenantId: string, a: Actor, sku: string, g: GravacaoDasVariantes): Promise<Resposta<DesfechoDasVariantes>> {
    assert.deepEqual([tenantId, a.id, sku], [TENANT, CASO, "polo"]);
    this.gravadas.push(g);
    return this.resposta;
  }
}
const fichas = { lerFicha: async () => ({ tipo: "ok", valor: { descricao: null, caracteristicas: [], garantia: null, doDono: false, versao: "v" } }) };
const porPonto = { lerStock: async () => ({ tipo: "erro", erro: "NOT_FOUND" }) };

function montar(variantes: LojaComVariantes | undefined, oferta: object = {}) {
  const comercio = new ComercioEmMemoria();
  comercio.obterOferta = async (_t, _a, sku) => ({
    tipo: "ok",
    valor: {
      sku, nome: "Polo", precoTipo: "fixo", precoMinor: 750_000n, currency: "AOA", stockModo: "contado",
      stockQuantidade: null, stockReservada: 0, estado: "publicado", versao: "v1", ...oferta,
    } as never,
  });
  return rotasDoPainel({
    comercio, variantes, stockDoDono: true,
    ficha: fichas as unknown as FichaDoPainel,
    stockPorPonto: porPonto as unknown as StockPorPontoDoPainel,
    canal: new CanalEmMemoria(),
    revogacoes: new RevogacoesEmMemoria(),
    metricas: new MetricasDoPainel(),
    casos: { porId: async (id) => (id === CASO ? { tenantId: TENANT, fase: "activo" } : null) },
    anelDaAssinatura: [SEGREDO, null],
    relogio: () => INICIO,
  });
}
const pagina = async (d: LojaComVariantes | undefined, oferta: object = {}, sku = "polo"): Promise<string> =>
  (await montar(d, oferta).fetch(new Request(`http://127.0.0.1/painel/produtos/${sku}`, { headers: { cookie: COOKIE } }))).text();
let n = 0;
async function gravar(d: LojaComVariantes | undefined, corpo: unknown): Promise<[number, Record<string, unknown>]> {
  const r = await montar(d).fetch(new Request("http://127.0.0.1/painel/produtos/polo/variantes", {
    method: "POST",
    headers: { "content-type": "application/json", cookie: COOKIE, "idempotency-key": `chave-das-variantes-${(n += 1)}` },
    body: JSON.stringify(corpo),
  }));
  return [r.status, (await r.json()) as Record<string, unknown>];
}
const CORPO = {
  versao: "v1", nome: "Polo", eixos: [{ nome: "Cor", valores: ["Azul", "Preto"] }],
  combinacoes: [{ valores: ["Azul"], quantidade: "3", preco: "" }, { valores: ["Preto"], quantidade: "0", preco: "9000" }],
};

test("a página mostra todas as combinações, e as que não se vendem por marcar", async () => {
  const corpo = await pagina(new Duplo(), { comVariantes: true });
  assert.match(corpo, /<form class="variantes cartao" data-sku="polo" data-versao="v1">/);
  assert.equal(corpo.match(/<tr data-valores=/g)?.length, 4);
  assert.match(corpo, /type="checkbox" checked> Azul, M</);
  assert.match(corpo, /type="checkbox"> Preto, M</);
  // Só o preço que não é o do produto se escreve, e com os cêntimos que tiver.
  assert.match(corpo, /aria-label="Preço de Azul, M"[^>]*value=""/);
  assert.match(corpo, /aria-label="Preço de Azul, L"[^>]*value="8000,50"/);
  assert.match(corpo, /Azul, L<\/label> \(1 reservada\)/);
  assert.match(corpo, /aria-label="Quantidade de Preto, L"[^>]*readonly/);
  assert.match(corpo, /href="\/painel\/produtos\/polo-preto-l">Código de barras e stock por ponto/);
});

test("um produto com variantes não mostra o stock dele, e um simples mostra como as criar", async () => {
  const com = await pagina(new Duplo(), { comVariantes: true });
  assert.match(com, /stock por variante/);
  assert.doesNotMatch(com, /Quantidade na loja|stock por ponto\. Recarregue/);
  const d = new Duplo();
  d.lidas = { tipo: "ok", valor: SIMPLES };
  const simples = await pagina(d);
  assert.match(simples, /Quantidade na loja/);
  assert.match(simples, /<table hidden>/);
  assert.match(simples, /value="Polo &lt;b&gt;"/);
  assert.doesNotMatch(simples, /Deixar de ter variantes/);
});

test("a página de uma combinação leva ao produto dela, sem outra ficha", async () => {
  const corpo = await pagina(new Duplo(), {}, "polo-azul-m");
  assert.match(corpo, /É uma variante de <a href="\/painel\/produtos\/polo">Polo<\/a>/);
  assert.doesNotMatch(corpo, /class="variantes|class="ficha/);
  assert.match(corpo, /Quantidade na loja/);
});

test("o que não se leu não se mostra vazio, e com a flag desligada não há secção nem rota", async () => {
  const d = new Duplo();
  d.lidas = { tipo: "erro", erro: "UPSTREAM_DOWN" };
  assert.match(await pagina(d), /Não foi possível ler as variantes/);
  assert.doesNotMatch(await pagina(undefined), /variantes/);
  assert.equal((await gravar(undefined, CORPO))[0], 404);
});

test("grava o que o dono escreveu, e um preço vazio é o do produto", async () => {
  const d = new Duplo();
  assert.deepEqual(await gravar(d, CORPO), [200, { gravada: true }]);
  assert.deepEqual(d.gravadas, [{
    versao: "v1", nome: "Polo", eixos: CORPO.eixos,
    combinacoes: [{ valores: ["Azul"], stock: 3, precoMinor: null }, { valores: ["Preto"], stock: 0, precoMinor: "900000" }],
  }]);
  await gravar(d, { ...CORPO, combinacoes: [{ valores: ["Azul"], quantidade: "3", preco: "8000,50" }] });
  assert.equal(d.gravadas[1]?.combinacoes[0]?.precoMinor, "800050");
});

test("uma quantidade ou um preço que não se lê diz o que falta, e nada vai ao COM", async () => {
  const d = new Duplo();
  const com = (campos: object) => ({ ...CORPO, combinacoes: [{ ...CORPO.combinacoes[0], ...campos }] });
  for (const [campos, erro] of [
    [{ quantidade: "" }, "stock"], [{ quantidade: "1000001" }, "stock"], [{ quantidade: "-1" }, "stock"],
    [{ preco: "0" }, "preco"], [{ preco: "7.500" }, "preco"], [{ preco: "100000001" }, "preco"], [{ valores: "Azul" }, "corpo"],
  ] as const) {
    const [estado, corpo] = await gravar(d, com(campos));
    assert.deepEqual([estado, corpo["erro"]], [400, erro]);
    assert.ok(String(corpo["texto"]).length > 10);
  }
  assert.equal((await gravar(d, { ...CORPO, eixos: "Cor" }))[0], 400);
  assert.equal(d.gravadas.length, 0);
});

test("cada recusa do COM tem o seu texto, com a combinação a que se refere", async () => {
  const d = new Duplo();
  const doCom = await readFile(new URL("../../com/src/produtos/variantes.ts", import.meta.url), "utf8");
  const uniao = (nome: string): string[] =>
    [...(new RegExp(`export type ${nome} =([^;]*);`).exec(doCom)?.[1] ?? "").matchAll(/"([a-z_]+)"/g)].map((m) => m[1]!);
  const motivos = uniao("RecusaDasVariantes");
  assert.equal(motivos.length, 8);
  for (const motivo of motivos) {
    d.resposta = { tipo: "ok", valor: { desfecho: "recusada", motivo, qual: "Polo (Azul)" } };
    const [estado, corpo] = await gravar(d, CORPO);
    assert.deepEqual([estado, corpo["erro"]], [422, motivo]);
    assert.match(String(corpo["texto"]), /^Polo \(Azul\): [A-Z].{20}/);
  }
  const campos = uniao("CampoDasVariantes");
  assert.equal(campos.length, 7);
  for (const campo of campos) {
    d.resposta = { tipo: "ok", valor: { desfecho: "invalida", campo } };
    const [estado, corpo] = await gravar(d, CORPO);
    assert.deepEqual([estado, corpo["erro"]], [400, campo]);
    assert.ok(corpo["texto"]);
  }
  d.resposta = { tipo: "conflito", valor: { desfecho: "mudou" } };
  assert.equal((await gravar(d, CORPO))[0], 409);
  d.resposta = { tipo: "erro", erro: "UPSTREAM_DOWN" };
  assert.equal((await gravar(d, CORPO))[0], 503);
  assert.match(TEXTOS_DA_LINHA["produto_com_variantes"] ?? "", /variantes/);
});

test("cem combinações com os nomes maiores cabem no corpo, e os limites são os do COM", async () => {
  const d = new Duplo();
  const grande = "ç".repeat(LIMITES.letras);
  const corpo = {
    ...CORPO, eixos: [1, 2, 3].map(() => ({ nome: grande, valores: Array(LIMITES.valores).fill(grande) })),
    combinacoes: Array(LIMITES.combinacoes).fill({ valores: [grande, grande, grande], quantidade: "1000000", preco: "100000000" }),
  };
  assert.ok(Buffer.byteLength(JSON.stringify(corpo)) < CORPO_MAXIMO_DAS_VARIANTES);
  assert.equal((await gravar(d, corpo))[0], 200);
  const doCom = await readFile(new URL("../../com/src/produtos/variantes.ts", import.meta.url), "utf8");
  const { eixos, valores, combinacoes, letras, nome } = LIMITES;
  assert.ok(doCom.includes(`{ eixos: ${eixos}, valores: ${valores}, combinacoes: ${combinacoes}, letras: ${letras}, nome: ${nome}, sku: 64 }`));
});

test("o COM recebe os nomes da API interna, e os preços voltam a ser números", async () => {
  const pedidos: [string, Record<string, unknown>][] = [];
  const http = new ComercioPorHttp("http://com", "x", (async (url: string, init: { body: string }) => {
    const { actor: _a, trace_id: _t, ...corpo } = JSON.parse(init.body);
    pedidos.push([url.replace("http://com/internal/", ""), corpo]);
    const valor = { ...COM, combinacoes: COM.combinacoes.map((c) => ({ ...c, precoMinor: String(c.precoMinor) })) };
    return new Response(JSON.stringify({ tipo: "ok", valor }), { status: 200 });
  }) as never);
  const dono = { id: CASO, traceId: "t" };
  assert.deepEqual(await http.lerVariantes(TENANT, dono, "polo"), { tipo: "ok", valor: COM });
  const g: GravacaoDasVariantes = { versao: "v1", nome: "Polo", eixos: [], combinacoes: [{ valores: ["Azul"], stock: 1, precoMinor: "5" }] };
  await http.gravarVariantes(TENANT, dono, "polo", g);
  assert.deepEqual(pedidos, [["product-variants", { sku: "polo" }], ["save-product-variants", { sku: "polo", ...g }]]);
});
