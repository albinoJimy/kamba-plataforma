/** Retirar um produto da venda e voltar a pô-lo (KAM-643), pela superfície HTTP. */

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
const INICIO = new Date("2027-01-01T09:00:00.000Z");
const COOKIE = `${NOME_DO_COOKIE_DO_PAINEL}=${cunharSessao(novaSessao(TENANT, CASO, INICIO), SEGREDO)}`;

type Mudada = Resposta<{ estado: string; falta?: "categoria" | "aprovacao" }>;

function montar(estado = "publicado", resposta: Mudada = { tipo: "ok", valor: { estado: "pausado" } }, extra: object = {}, opcoes: object = {}) {
  const mudadas: unknown[][] = [];
  const comercio = new ComercioEmMemoria();
  comercio.obterOferta = async () => ({
    tipo: "ok",
    valor: {
      sku: "arroz", nome: "Arroz", precoTipo: "fixo", precoMinor: 100_000n, currency: "AOA", stockModo: "contado",
      stockQuantidade: 3, stockReservada: 0, estado, versao: "v1", ...extra,
    } as never,
  });
  const app = rotasDoPainel({
    comercio, revogacoes: new RevogacoesEmMemoria(),
    venda: { mudarAVenda: async (tenantId, a, sku, aVenda) => (mudadas.push([tenantId, a.id, sku, aVenda]), resposta) },
    canal: new CanalEmMemoria(),
    metricas: new MetricasDoPainel(),
    casos: { porId: async (id) => (id === CASO ? { tenantId: TENANT, fase: "activo" } : null) },
    anelDaAssinatura: [SEGREDO, null],
    relogio: () => INICIO,
    ...opcoes,
  });
  const pagina = async () =>
    (await app.fetch(new Request("http://127.0.0.1/painel/produtos/arroz", { headers: { cookie: COOKIE } }))).text();
  const mudar = async (corpo: unknown, chave = "chave-da-venda-000000001", cookie = COOKIE) =>
    app.fetch(new Request("http://127.0.0.1/painel/produtos/arroz/venda", {
      method: "POST", headers: { "content-type": "application/json", cookie, "idempotency-key": chave }, body: JSON.stringify(corpo),
    }));
  return { mudadas, pagina, mudar };
}

test("um produto à venda pode retirar-se, e um retirado pode voltar", async () => {
  const aVenda = await montar().pagina();
  assert.match(aVenda, /<form class="venda cartao" data-sku="arroz" data-por="nao"><h2>Retirar da venda/);
  assert.match(aVenda, /As encomendas já feitas continuam/);
  const fora = await montar("pausado").pagina();
  assert.match(fora, /data-por="sim"><h2>Voltar a pôr à venda/);
  for (const p of [aVenda, fora]) new vm.Script(/<script nonce="[^"]+">([\s\S]+)<\/script>/.exec(p)?.[1] ?? "erro(");
});

test("um rascunho, uma combinação e um painel sem isto ligado não o oferecem", async () => {
  const combinacao = { variantes: { lerVariantes: async () => ({ tipo: "ok", valor: { sku: "camisa", eixos: [], combinacoes: [] } }) } };
  for (const m of [montar("rascunho"), montar("publicado", undefined, {}, combinacao), montar("publicado", undefined, {}, { venda: undefined })]) {
    assert.doesNotMatch(await m.pagina(), /class="venda/);
  }
  assert.match(await montar("publicado", undefined, { comVariantes: true }).pagina(), /As cores e os tamanhos dele vão juntos/);
  assert.equal((await montar("publicado", undefined, {}, { venda: undefined }).mudar({ a_venda: false })).status, 404);
});

test("muda na loja da sessão, uma vez por pedido, e recusa o que não percebe", async () => {
  const { mudadas, mudar } = montar();
  assert.equal((await mudar({ a_venda: false })).status, 200);
  assert.equal((await mudar({ a_venda: false })).status, 200);
  assert.deepEqual(mudadas, [[TENANT, CASO, "arroz", false]]);
  assert.equal((await mudar({ a_venda: true }, "chave-da-venda-000000002")).status, 200);
  assert.equal((await mudar({ a_venda: "sim" }, "chave-da-venda-000000003")).status, 400);
  assert.equal((await mudar({ a_venda: true }, "chave-da-venda-000000004", "")).status, 401);
  assert.deepEqual(mudadas.slice(1), [[TENANT, CASO, "arroz", true]]);
});

test("o que o COM não deixa chega ao dono com um texto, e pode tentar outra vez", async () => {
  const casos: readonly (readonly [Mudada, number, RegExp])[] = [
    [{ tipo: "ok", valor: { estado: "pausado", falta: "aprovacao" } }, 422, /falta aprovar/],
    [{ tipo: "ok", valor: { estado: "pausado", falta: "categoria" } }, 422, /não tem categoria/],
    [{ tipo: "erro", erro: "NOT_FOUND" }, 404, /já não existe/],
    [{ tipo: "erro", erro: "VALIDATION_ERROR" }, 422, /Recarregue a página/],
    [{ tipo: "erro", erro: "UPSTREAM_DOWN" }, 503, /daqui a pouco/],
  ];
  for (const [resposta, estado, texto] of casos) {
    const m = montar("pausado", resposta);
    const r = await m.mudar({ a_venda: true });
    assert.equal(r.status, estado);
    assert.match(((await r.json()) as { texto: string }).texto, texto);
    await m.mudar({ a_venda: true });
    assert.equal(m.mudadas.length, 2, "uma recusa não fica guardada");
  }
});

test("o cliente HTTP pede ao COM", async () => {
  const pedidos: [string, Record<string, unknown>][] = [];
  const comercio = new ComercioPorHttp("http://com", "x", (async (url: string, init: { body: string }) => {
    pedidos.push([url, JSON.parse(init.body)]);
    return Response.json({ tipo: "ok", valor: { estado: "pausado" } });
  }) as never);
  assert.deepEqual(await comercio.mudarAVenda(TENANT, { id: CASO, traceId: "t" }, "arroz", false), { tipo: "ok", valor: { estado: "pausado" } });
  assert.equal(pedidos[0]?.[0], "http://com/internal/set-product-on-sale");
  assert.equal(pedidos[0]?.[1]["a_venda"], false);
});
