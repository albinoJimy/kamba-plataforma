/**
 * Aceitar ou recusar uma encomenda no painel (KAM-432), pela superfície HTTP.
 *
 * A decisão, a reserva e a corrida com o WhatsApp medem-se no COM (`tests/aprovacao.test.ts`) e contra a
 * base (`db/tests_entrada/test_aprovacao.py`).
 */

import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import vm from "node:vm";

import {
  GUIAO_DA_APROVACAO,
  RAZOES_DA_RECUSA,
  TEXTOS_DO_DESFECHO,
  type AprovacoesDoPainel,
  type EncomendaPorAceitar,
  type RespostaDaLoja,
} from "../src/painel/aprovacao.ts";
import { CanalEmMemoria } from "../src/painel/canal.ts";
import { ComercioEmMemoria, ComercioPorHttp, type Actor, type Encomenda, type Resposta } from "../src/painel/comercio.ts";
import type { LeitorDoDia } from "../src/painel/dia.ts";
import { TEXTOS_DAS_CAUSAS } from "../src/painel/gestao.ts";
import { MetricasDoPainel } from "../src/painel/metricas.ts";
import { rotasDoPainel } from "../src/painel/rotas.ts";
import { NOME_DO_COOKIE_DO_PAINEL, RevogacoesEmMemoria, cunharSessao, novaSessao } from "../src/painel/sessao.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const DONO = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";
const SEGREDO = new Uint8Array(32).fill(7);
const INICIO = new Date("2026-12-27T09:00:00.000Z");
const SESSAO = novaSessao(TENANT, DONO, INICIO);
const COOKIE = `${NOME_DO_COOKIE_DO_PAINEL}=${cunharSessao(SESSAO, SEGREDO)}`;
const ORDEM = "11111111-1111-4111-8111-111111111111";
const ATE = "2026-12-27T22:00:00.000Z";
const CRIADA: Encomenda = {
  orderId: ORDEM, numeroPublico: "K7PX2QA9", estado: "criada", totalMinor: 1_250_000n, currency: "AOA",
  criadoAt: "2026-12-27T08:00:00.000Z", contactId: "33333333-3333-4333-8333-333333333333", aprovacaoAte: ATE,
  linhas: [{ nome: "Camisa", qty: 2, precoMinor: 625_000n, cotada: false }],
};
const POR_ACEITAR: EncomendaPorAceitar = { orderId: ORDEM, numeroPublico: "K7PX2QA9", linhas: [{ nome: "Camisa <azul>", qty: 2 }], ate: ATE };

class Duplo implements AprovacoesDoPainel {
  readonly respostas: unknown[] = [];
  lidas: Resposta<readonly EncomendaPorAceitar[]> | Error = { tipo: "ok", valor: [POR_ACEITAR] };
  feito: Resposta<RespostaDaLoja> = { tipo: "ok", valor: { desfecho: "aceite", mudou: true } };
  async porAceitar(tenantId: string) {
    assert.equal(tenantId, TENANT);
    if (this.lidas instanceof Error) throw this.lidas;
    return this.lidas;
  }
  async responderEncomenda(tenantId: string, a: Actor, orderId: string, recusa: string | null) {
    this.respostas.push([tenantId, a.id, orderId, recusa]);
    return this.feito;
  }
}

const DIA: LeitorDoDia = {
  lerODia: async () => ({
    tipo: "ok",
    valor: { dia: "2026-12-27", contagens: { encomendas: 1, pagas: 0, porPagar: 1, emPreparacao: null }, fila: [], haMais: false },
  }),
};

function montar(aprovacoes: AprovacoesDoPainel | undefined, encomenda: Encomenda = CRIADA) {
  const comercio = new ComercioEmMemoria();
  comercio.encomendas.set(TENANT, [encomenda]);
  const metricas = new MetricasDoPainel();
  const revogacoes = new RevogacoesEmMemoria();
  const app = rotasDoPainel({
    comercio, aprovacoes, metricas, revogacoes, dia: DIA,
    canal: new CanalEmMemoria(),
    casos: { porId: async (id) => (id === DONO ? { tenantId: TENANT, fase: "activo" } : null) },
    anelDaAssinatura: [SEGREDO, null],
    relogio: () => INICIO,
  });
  const ler = async (caminho: string) =>
    await (await app.fetch(new Request(`http://127.0.0.1${caminho}`, { headers: { cookie: COOKIE } }))).text();
  const responder = (corpo: unknown, cabecalhos: Record<string, string> = {}) =>
    app.fetch(
      new Request(`http://127.0.0.1/painel/encomendas/${ORDEM}/aprovacao`, {
        method: "POST",
        headers: { cookie: COOKIE, "content-type": "application/json", ...cabecalhos },
        body: typeof corpo === "string" ? corpo : JSON.stringify(corpo),
      }),
    );
  return { ler, responder, metricas, revogacoes };
}

test("as que esperam pela loja abrem as encomendas e o «Hoje», com os artigos e o prazo", async () => {
  const { ler } = montar(new Duplo());
  for (const caminho of ["/painel/encomendas", "/painel/encomendas?estado=paga", "/painel/dia"]) {
    const html = await ler(caminho);
    assert.match(html, /data-por-aceitar/, caminho);
    assert.match(html, new RegExp(`${ORDEM}">K7PX2QA9</a>: 2 × Camisa &lt;azul&gt;. Responda até 27/12/2026 às 23:00`), caminho);
  }
});

test("sem nenhuma, ou sem a flag, as páginas ficam como estavam", async () => {
  const vazio = new Duplo();
  vazio.lidas = { tipo: "ok", valor: [] };
  for (const d of [undefined, vazio]) {
    for (const caminho of ["/painel/encomendas", "/painel/dia"]) assert.doesNotMatch(await montar(d).ler(caminho), /por-aceitar|por aceitar/);
  }
  assert.doesNotMatch(await montar(undefined).ler(`/painel/encomendas/${ORDEM}`), /class="cartao aprovacao"/);
});

test("o COM em baixo não tira a página, e diz-se", async () => {
  for (const lidas of [new Error("em baixo"), { tipo: "erro", erro: "UPSTREAM_DOWN" } as const]) {
    const d = new Duplo();
    d.lidas = lidas;
    for (const caminho of ["/painel/encomendas", "/painel/dia"]) {
      assert.match(await montar(d).ler(caminho), /Não foi possível ver se há encomendas por aceitar/);
    }
  }
});

test("a página da encomenda tem os dois botões só enquanto espera, e não diz o valor", async () => {
  const html = await montar(new Duplo()).ler(`/painel/encomendas/${ORDEM}`);
  assert.match(html, /até 27\/12\/2026 às 23:00\. Sem resposta até lá, cancela-se/);
  assert.match(html, />Aceitar<\/button>/);
  assert.match(html, />Recusar<\/button>/);
  assert.match(html, /Valor: aparece aqui depois de paga/);
  assert.doesNotMatch(html, /12.500|6.250/);
  // Num levantamento não há entrega que falhe.
  assert.doesNotMatch(html, /value="entrega"/);
  const entrega = await montar(new Duplo(), { ...CRIADA, entrega: { zona: "Talatona", taxaMinor: 100_000n } }).ler(`/painel/encomendas/${ORDEM}`);
  assert.match(entrega, /value="entrega"/);
  const { aprovacaoAte: _, ...sem } = CRIADA;
  assert.doesNotMatch(await montar(new Duplo(), sem).ler(`/painel/encomendas/${ORDEM}`), /class="cartao aprovacao"/);
});

test("aceitar e recusar chegam ao COM com a sessão da loja e a razão", async () => {
  const d = new Duplo();
  const { responder } = montar(d);
  assert.equal((await responder({ aceite: true })).status, 200);
  d.feito = { tipo: "ok", valor: { desfecho: "recusada", mudou: true } };
  assert.equal((await responder({ aceite: false, motivo: "sem_stock" })).status, 200);
  assert.deepEqual(d.respostas, [[TENANT, DONO, ORDEM, null], [TENANT, DONO, ORDEM, "sem_stock"]]);
});

test("o que ficou de outra maneira diz-se, e uma avaria não parece um sucesso", async () => {
  const d = new Duplo();
  const { responder, metricas } = montar(d);
  for (const [desfecho, texto] of Object.entries(TEXTOS_DO_DESFECHO)) {
    d.feito = { tipo: "ok", valor: { desfecho, mudou: false } };
    const r = await responder(desfecho === "aceite" ? { aceite: false, motivo: "outro" } : { aceite: true });
    assert.deepEqual([r.status, ((await r.json()) as { texto: string }).texto], [409, texto]);
  }
  for (const [erro, estado] of [["NOT_FOUND", 409], ["UPSTREAM_DOWN", 503]] as const) {
    d.feito = { tipo: "erro", erro };
    assert.equal((await responder({ aceite: true })).status, estado);
  }
  assert.equal(metricas.valor("aprovacao_responder", "indisponivel"), 1);
});

test("as barreiras: flag, sessão, revogação, tipo, corpo e razão", async () => {
  const d = new Duplo();
  const { responder, revogacoes } = montar(d);
  assert.equal((await montar(undefined).responder({ aceite: true })).status, 404);
  assert.equal((await responder({ aceite: true }, { cookie: "" })).status, 401);
  assert.equal((await responder({ aceite: true }, { "content-type": "text/plain" })).status, 415);
  for (const mau of ["{", "null", {}, { aceite: "sim" }, { aceite: false }, { aceite: false, motivo: "constructor" }, { aceite: true, x: "y".repeat(2000) }]) {
    assert.equal((await responder(mau)).status, 400);
  }
  await revogacoes.revogar(SESSAO);
  assert.equal((await responder({ aceite: true })).status, 401);
  assert.deepEqual(d.respostas, []);
});

test("o adaptador HTTP fala com as duas rotas do COM, e lê o prazo da encomenda", async () => {
  const pedidos: [string, Record<string, unknown>][] = [];
  const com = new ComercioPorHttp("http://com", "x", async (url, init) => {
    pedidos.push([url, JSON.parse(String(init.body))]);
    const valor = url.endsWith("get-order") ? { ...CRIADA, totalMinor: "1250000", linhas: [] } : { itens: [POR_ACEITAR] };
    return new Response(JSON.stringify({ tipo: "ok", valor }));
  });
  const a = { id: "dono", traceId: "t" } as Actor;
  assert.deepEqual(await com.porAceitar(TENANT, a), { tipo: "ok", valor: [POR_ACEITAR] });
  await com.responderEncomenda(TENANT, a, ORDEM, "outro");
  await com.responderEncomenda(TENANT, a, ORDEM, null);
  assert.deepEqual(pedidos.map(([url]) => url.split("/").at(-1)), ["pending-approvals", "decide-order", "decide-order"]);
  assert.deepEqual([pedidos[1]![1]["aceite"], pedidos[1]![1]["motivo"], pedidos[2]![1]["aceite"]], [false, "outro", true]);
  const e = await com.obterEncomenda(TENANT, a, ORDEM);
  assert.equal(e.tipo === "ok" && e.valor.aprovacaoAte, ATE);
});

// Lê-se o ficheiro em vez de o importar: importado, a cobertura media-o também como se fosse deste serviço.
test("cada razão, desfecho e causa do COM tem um texto", async () => {
  const fonte = await readFile(new URL("../../com/src/aprovacao/contrato.ts", import.meta.url), "utf8");
  const entre = (de: RegExp) => de.exec(fonte)![1]!.match(/"([a-z_]+)"/g)!.map((m) => m.slice(1, -1));
  assert.deepEqual(Object.keys(RAZOES_DA_RECUSA), entre(/MOTIVOS_DA_RECUSA = \[([^\]]*)\]/));
  assert.deepEqual(Object.keys(TEXTOS_DO_DESFECHO).sort(), entre(/DESFECHOS_DA_APROVACAO = \[([^\]]*)\]/).sort());
  const causas = [...entre(/CAUSA_POR_MOTIVO[^=]*= \{([^}]*)\}/), ...entre(/CAUSA_ACEITE_SEM_STOCK = ([^;]*);/)];
  assert.equal(causas.length, Object.keys(RAZOES_DA_RECUSA).length + 1);
  for (const causa of causas) assert.ok(causa in TEXTOS_DAS_CAUSAS, causa);
});

test("o guião só manda a resposta depois da confirmação, e a razão só ao recusar", async () => {
  let ouvinte: ((ev: unknown) => Promise<void>) | undefined;
  const pedidos: unknown[] = [];
  const forma = {
    action: "/x/aprovacao", dataset: { volta: "/x" },
    querySelector: (q: string) => (q === "select" ? { value: "loja_fechada" } : { textContent: "" }), querySelectorAll: () => [],
    addEventListener: (_: string, f: typeof ouvinte) => { ouvinte = f; },
  };
  let confirma = false;
  let foi = "";
  vm.runInNewContext(GUIAO_DA_APROVACAO, {
    document: { querySelectorAll: () => [forma] },
    window: { confirm: () => confirma, location: { assign: (u: string) => { foi = u; } } },
    fetch: async (_: string, i: { body: string }) => { pedidos.push(JSON.parse(i.body)); return { ok: true, status: 200, json: async () => ({}) }; },
  });
  const tocar = (value: string) => ouvinte!({ preventDefault() {}, submitter: { value, dataset: { confirmar: "?" } } });
  await tocar("sim");
  assert.deepEqual(pedidos, []);
  confirma = true;
  await tocar("sim");
  await tocar("nao");
  assert.deepEqual(pedidos, [{ aceite: true }, { aceite: false, motivo: "loja_fechada" }]);
  assert.equal(foi, "/x");
});
