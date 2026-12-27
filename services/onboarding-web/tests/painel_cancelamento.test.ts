/**
 * Os pedidos de cancelamento no painel (KAM-399), pela superfície HTTP.
 */

import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import vm from "node:vm";

import {
  GUIAO_DO_CANCELAMENTO,
  TEXTOS_DAS_RECUSAS_DA_DECISAO,
  type CancelamentosDoPainel,
  type DecisaoFeita,
  type PedidoPorDecidir,
} from "../src/painel/cancelamento.ts";
import { CanalEmMemoria } from "../src/painel/canal.ts";
import { ComercioEmMemoria, ComercioPorHttp, type Actor, type Encomenda, type Resposta } from "../src/painel/comercio.ts";
import { MetricasDoPainel } from "../src/painel/metricas.ts";
import { rotasDoPainel } from "../src/painel/rotas.ts";
import { NOME_DO_COOKIE_DO_PAINEL, RevogacoesEmMemoria, cunharSessao, novaSessao } from "../src/painel/sessao.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const DONO = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";
const SEGREDO = new Uint8Array(32).fill(7);
const INICIO = new Date("2026-12-24T09:00:00.000Z");
const SESSAO = novaSessao(TENANT, DONO, INICIO);
const COOKIE = `${NOME_DO_COOKIE_DO_PAINEL}=${cunharSessao(SESSAO, SEGREDO)}`;
const ORDEM = "11111111-1111-4111-8111-111111111111";
const PEDIDO = "22222222-2222-4222-8222-222222222222";
const PAGA: Encomenda = {
  orderId: ORDEM, numeroPublico: "ES<00001", estado: "paga", totalMinor: 1_250_000n, currency: "AOA",
  criadoAt: "2026-12-23T10:00:00.000Z", contactId: "33333333-3333-4333-8333-333333333333", cancelamentoPedido: PEDIDO,
};
const POR_DECIDIR: PedidoPorDecidir = {
  orderId: ORDEM, numeroPublico: "ES<00001", totalMinor: 1_250_000n, pedidoAt: "2026-12-23T23:30:00.000Z",
};

class Duplo implements CancelamentosDoPainel {
  readonly decisoes: unknown[] = [];
  pedidos: readonly PedidoPorDecidir[] | Error = [POR_DECIDIR];
  feito: Resposta<DecisaoFeita> = { tipo: "ok", valor: { feito: true } };
  async porDecidir(tenantId: string) {
    assert.equal(tenantId, TENANT);
    if (this.pedidos instanceof Error) throw this.pedidos;
    return this.pedidos;
  }
  async decidirCancelamento(tenantId: string, a: Actor, pedidoId: string, aceite: boolean) {
    this.decisoes.push([tenantId, a.id, pedidoId, aceite]);
    return this.feito;
  }
}

function montar(cancelamentos: CancelamentosDoPainel | undefined, encomenda: Encomenda = PAGA) {
  const comercio = new ComercioEmMemoria();
  comercio.encomendas.set(TENANT, [encomenda]);
  const metricas = new MetricasDoPainel();
  const revogacoes = new RevogacoesEmMemoria();
  const app = rotasDoPainel({
    comercio, cancelamentos, metricas, revogacoes,
    canal: new CanalEmMemoria(),
    casos: { porId: async (id) => (id === DONO ? { tenantId: TENANT, fase: "activo" } : null) },
    anelDaAssinatura: [SEGREDO, null],
    relogio: () => INICIO,
  });
  const ler = async (caminho: string) =>
    await (await app.fetch(new Request(`http://127.0.0.1${caminho}`, { headers: { cookie: COOKIE } }))).text();
  const decidir = (corpo: unknown, cabecalhos: Record<string, string> = {}) =>
    app.fetch(
      new Request(`http://127.0.0.1/painel/encomendas/${ORDEM}/cancelamento`, {
        method: "POST",
        headers: { cookie: COOKIE, "content-type": "application/json", ...cabecalhos },
        body: typeof corpo === "string" ? corpo : JSON.stringify(corpo),
      }),
    );
  return { ler, decidir, metricas, revogacoes };
}

test("os pedidos por responder abrem a página das encomendas, seja qual for o filtro", async () => {
  const { ler } = montar(new Duplo());
  for (const caminho of ["/painel/encomendas", "/painel/encomendas?estado=entregue"]) {
    const html = await ler(caminho);
    assert.match(html, /data-cancelamentos/);
    assert.match(html, new RegExp(`href="/painel/encomendas/${ORDEM}">ES&lt;00001</a>, 12.500 Kz, pedido a 24/12/2026 às 00:30`));
  }
});

test("sem pedidos, ou sem a flag, a página fica como estava", async () => {
  const vazio = new Duplo();
  vazio.pedidos = [];
  for (const c of [undefined, vazio]) assert.doesNotMatch(await montar(c).ler("/painel/encomendas"), /cancelamento/);
});

test("a base em baixo não tira a lista, e diz-se", async () => {
  const d = new Duplo();
  d.pedidos = new Error("em baixo");
  const html = await montar(d).ler("/painel/encomendas");
  assert.match(html, /Não foi possível ver se há pedidos de cancelamento/);
  assert.match(html, /<select name="estado">/);
});

test("a página da encomenda tem os dois botões só com um pedido por responder", async () => {
  const html = await montar(new Duplo()).ler(`/painel/encomendas/${ORDEM}`);
  assert.match(html, new RegExp(`data-pedido="${PEDIDO}"`));
  assert.match(html, /Aceitar e cancelar<\/button>/);
  assert.match(html, /Recusar<\/button>/);
  // As unidades de uma paga já saíram do stock, e nada as repõe sozinho.
  assert.match(html, /reponha a quantidade deles na página dos produtos/);
  assert.doesNotMatch(html, /Já devolveu/);
  const parte = await montar(new Duplo(), { ...PAGA, devolvidoMinor: 25_000n }).ler(`/painel/encomendas/${ORDEM}`);
  assert.equal(parte.match(/Já devolveu, ou tem por devolver, 250(,00)?\sKz desta encomenda: desconte-os/gu)?.length, 2);
  const { cancelamentoPedido: _, ...sem } = PAGA;
  assert.doesNotMatch(await montar(new Duplo(), sem).ler(`/painel/encomendas/${ORDEM}`), /cancelamento/);
});

test("aceitar e recusar chegam ao COM com a sessão da loja", async () => {
  const d = new Duplo();
  const { decidir } = montar(d);
  for (const aceite of [true, false]) assert.equal((await decidir({ pedido: PEDIDO, aceite })).status, 200);
  assert.deepEqual(d.decisoes.map((x) => (x as unknown[]).slice(2)), [[PEDIDO, true], [PEDIDO, false]]);
  assert.equal((d.decisoes[0] as unknown[])[0], TENANT);
});

test("o que o COM recusa diz-se por palavras, e uma avaria não parece um sucesso", async () => {
  const d = new Duplo();
  const { decidir, metricas } = montar(d);
  for (const [motivo, texto] of Object.entries(TEXTOS_DAS_RECUSAS_DA_DECISAO)) {
    d.feito = { tipo: "ok", valor: { feito: false, motivo } };
    const r = await decidir({ pedido: PEDIDO, aceite: true });
    assert.deepEqual([r.status, ((await r.json()) as { texto: string }).texto], [409, texto]);
  }
  for (const [erro, estado] of [["NOT_FOUND", 409], ["UPSTREAM_DOWN", 503]] as const) {
    d.feito = { tipo: "erro", erro };
    assert.equal((await decidir({ pedido: PEDIDO, aceite: true })).status, estado);
  }
  assert.equal(metricas.valor("cancelamento_decidir", "indisponivel"), 1);
});

test("as barreiras: flag, sessão, revogação, tipo e corpo", async () => {
  const d = new Duplo();
  const { decidir, revogacoes } = montar(d);
  const bom = { pedido: PEDIDO, aceite: true };
  assert.equal((await montar(undefined).decidir(bom)).status, 404);
  assert.equal((await decidir(bom, { cookie: "" })).status, 401);
  assert.equal((await decidir(bom, { "content-type": "text/plain" })).status, 415);
  for (const mau of ["{", "null", { pedido: PEDIDO }, { pedido: PEDIDO, aceite: "sim" }, { pedido: "x".repeat(2000), aceite: true }]) {
    assert.equal((await decidir(mau)).status, 400);
  }
  await revogacoes.revogar(SESSAO);
  assert.equal((await decidir(bom)).status, 401);
  assert.deepEqual(d.decisoes, []);
});

test("o adaptador HTTP pede a rota do COM, e lê o pedido da encomenda", async () => {
  const pedidos: [string, unknown][] = [];
  const com = new ComercioPorHttp("http://com", "x", async (url, init) => {
    pedidos.push([url, JSON.parse(String(init.body))]);
    const valor = url.endsWith("get-order") ? { ...PAGA, totalMinor: "1250000" } : { feito: true, aceite: true };
    return new Response(JSON.stringify({ tipo: "ok", valor }));
  });
  const a: Actor = { id: "dono", traceId: "t" } as Actor;
  assert.equal((await com.decidirCancelamento(TENANT, a, PEDIDO, true)).tipo, "ok");
  const [url, corpo] = pedidos[0]!;
  assert.equal(url, "http://com/internal/resolve-cancellation");
  assert.deepEqual(corpo, { cancelamento_id: PEDIDO, aceite: true, actor: { kind: "dono", id: "dono" }, trace_id: "t" });
  const e = await com.obterEncomenda(TENANT, a, ORDEM);
  assert.equal(e.tipo === "ok" && e.valor.cancelamentoPedido, PEDIDO);
});

test("cada recusa do COM tem um texto, e nenhum sobra", async () => {
  const fonte = await readFile(new URL("../../com/src/cancelamento/contrato.ts", import.meta.url), "utf8");
  const motivos = /RespostaDaDecisao =[\s\S]*?motivo: ([^}]*)\}/.exec(fonte)![1]!.match(/"([a-z_]+)"/g)!.map((m) => m.slice(1, -1));
  assert.deepEqual(motivos.sort(), Object.keys(TEXTOS_DAS_RECUSAS_DA_DECISAO).sort());
});

test("o guião só manda a resposta depois da confirmação", async () => {
  let ouvinte: ((ev: unknown) => Promise<void>) | undefined;
  const pedidos: string[] = [];
  const saida = { textContent: "" };
  const forma = {
    action: "/x/cancelamento", dataset: { pedido: PEDIDO, volta: "/x" },
    querySelector: () => saida, querySelectorAll: () => [],
    addEventListener: (_: string, f: typeof ouvinte) => { ouvinte = f; },
  };
  let confirma = false;
  let foi = "";
  vm.runInNewContext(GUIAO_DO_CANCELAMENTO, {
    document: { querySelectorAll: () => [forma] },
    window: { confirm: () => confirma, location: { assign: (u: string) => { foi = u; } } },
    fetch: async (_: string, i: { body: string }) => { pedidos.push(i.body); return { ok: true, status: 200, json: async () => ({}) }; },
  });
  const tocar = (value: string) => ouvinte!({ preventDefault() {}, submitter: { value, dataset: { confirmar: "?" } } });
  await tocar("sim");
  assert.deepEqual(pedidos, []);
  confirma = true;
  await tocar("nao");
  assert.deepEqual(pedidos.map((p) => JSON.parse(p)), [{ pedido: PEDIDO, aceite: false }]);
  assert.equal(foi, "/x");
});
