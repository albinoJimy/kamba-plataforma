/** A fotografia do produto no painel (KAM-606), pela superfície HTTP. */

import assert from "node:assert/strict";
import { test } from "node:test";
import vm from "node:vm";

import { CanalEmMemoria } from "../src/painel/canal.ts";
import { ComercioEmMemoria, ComercioPorHttp, type Resposta } from "../src/painel/comercio.ts";
import { MetricasDoPainel } from "../src/painel/metricas.ts";
import { rotasDoPainel } from "../src/painel/rotas.ts";
import { NOME_DO_COOKIE_DO_PAINEL, RevogacoesEmMemoria, cunharSessao, novaSessao } from "../src/painel/sessao.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const CASO = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";
const SEGREDO = new Uint8Array(32).fill(7);
const INICIO = new Date("2026-12-30T09:00:00.000Z");
const COOKIE = `${NOME_DO_COOKIE_DO_PAINEL}=${cunharSessao(novaSessao(TENANT, CASO, INICIO), SEGREDO)}`;

function montar(comFotografia: boolean, resposta: Resposta<unknown> = { tipo: "ok", valor: undefined }) {
  const tiradas: string[][] = [];
  const revogacoes = new RevogacoesEmMemoria();
  const comercio = new ComercioEmMemoria();
  comercio.obterOferta = async () => ({
    tipo: "ok",
    valor: {
      sku: "arroz", nome: "Arroz", precoTipo: "fixo", precoMinor: 100_000n, currency: "AOA", stockModo: "contado",
      stockQuantidade: 3, stockReservada: 0, estado: "publicado", versao: "v1", ...(comFotografia ? { comFotografia } : {}),
    } as never,
  });
  const app = rotasDoPainel({
    comercio, revogacoes,
    fotografia: { tirarFotografia: async (tenantId, a, sku) => (tiradas.push([tenantId, a.id, sku]), resposta) },
    canal: new CanalEmMemoria(),
    metricas: new MetricasDoPainel(),
    casos: { porId: async (id) => (id === CASO ? { tenantId: TENANT, fase: "activo" } : null) },
    anelDaAssinatura: [SEGREDO, null],
    relogio: () => INICIO,
  });
  const pagina = async () =>
    (await app.fetch(new Request("http://127.0.0.1/painel/produtos/arroz", { headers: { cookie: COOKIE } }))).text();
  const tirar = async (chave = "chave-da-fotografia-0001", cookie = COOKIE) =>
    app.fetch(new Request("http://127.0.0.1/painel/produtos/arroz/fotografia", {
      method: "POST", headers: { "content-type": "application/json", cookie, "idempotency-key": chave }, body: "{}",
    }));
  return { tiradas, pagina, tirar };
}

test("com fotografia, a página diz que os clientes a vêem e o que acontece ao tirá-la", async () => {
  const corpo = await montar(true).pagina();
  assert.match(corpo, /<form class="fotografia cartao" data-sku="arroz">/);
  assert.match(corpo, /o assistente pode mostrá-la aos clientes/);
  assert.match(corpo, /As que já foram enviadas ficam no WhatsApp de quem as recebeu/);
  assert.match(corpo, /name="confirmar" required/);
  const guiao = /<script nonce="[^"]+">([\s\S]+)<\/script>/.exec(corpo)?.[1] ?? "";
  assert.match(guiao, /form\.fotografia/);
  new vm.Script(guiao);
});

test("sem fotografia, a página não fala dela", async () => {
  assert.doesNotMatch(await montar(false).pagina(), /otografia/);
});

test("tira-a na loja da sessão, e o mesmo pedido não chega duas vezes ao COM", async () => {
  const { tiradas, tirar } = montar(true);
  assert.equal((await tirar()).status, 200);
  assert.equal((await tirar()).status, 200);
  assert.deepEqual(tiradas, [[TENANT, CASO, "arroz"]]);
  assert.equal((await tirar("chave-da-fotografia-0002")).status, 200, "repetir com outra chave também não dá erro");
  assert.equal((await tirar("curta")).status, 400);
  assert.equal((await tirar("chave-da-fotografia-0003", "")).status, 401);
  assert.equal(tiradas.length, 2);
});

test("o que o COM recusa chega ao dono com um texto", async () => {
  for (const [erro, estado, texto] of [["NOT_FOUND", 404, /já não existe/], ["UPSTREAM_DOWN", 503, /Tente outra vez/]] as const) {
    const r = await montar(true, { tipo: "erro", erro }).tirar();
    assert.equal(r.status, estado);
    assert.match(((await r.json()) as { texto: string }).texto, texto);
  }
});

test("o cliente HTTP pede ao COM, e lê se há fotografia", async () => {
  const pedidos: [string, Record<string, unknown>][] = [];
  const comercio = new ComercioPorHttp("http://com", "x", (async (url: string, init: { body: string }) => {
    pedidos.push([url, JSON.parse(init.body)]);
    return Response.json({ tipo: "ok", valor: { sku: "arroz", nome: "Arroz", precoMinor: null, stockQuantidade: null, comFotografia: true } });
  }) as never);
  const dono = { id: CASO, traceId: "t" };
  assert.equal((await comercio.tirarFotografia(TENANT, dono, "arroz")).tipo, "ok");
  assert.deepEqual([pedidos[0]?.[0], pedidos[0]?.[1]["sku"]], ["http://com/internal/remove-product-photo", "arroz"]);
  const lida = await comercio.obterOferta(TENANT, dono, "arroz");
  assert.equal(lida.tipo === "ok" && lida.valor.comFotografia, true);
});
