/**
 * A página «Preparação» do painel (KAM-406), pela superfície HTTP.
 */

import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import vm from "node:vm";

import { CanalEmMemoria } from "../src/painel/canal.ts";
import { ComercioEmMemoria, ComercioPorHttp, type Actor, type Resposta } from "../src/painel/comercio.ts";
import { MetricasDoPainel } from "../src/painel/metricas.ts";
import {
  CORPO_MAXIMO_DA_ACCAO,
  GUIAO_DA_PREPARACAO,
  NOMES_DA_PREPARACAO,
  TEXTOS_DAS_RECUSAS,
  type Accao,
  type EncomendaAPreparar,
  type Feito,
  type ListaDePreparacoes,
  type PreparacaoDoPainel,
} from "../src/painel/preparacao.ts";
import { rotasDoPainel } from "../src/painel/rotas.ts";
import { NOME_DO_COOKIE_DO_PAINEL, RevogacoesEmMemoria, cunharSessao, novaSessao } from "../src/painel/sessao.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const DONO = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";
const SEGREDO = new Uint8Array(32).fill(7);
const INICIO = new Date("2026-12-24T09:00:00.000Z");
const ORDEM = "11111111-1111-4111-8111-111111111111";
const FALTA = "22222222-2222-4222-8222-222222222222";
const LINHAS = [
  { sku: "vestido-m", nome: "Vestido <azul>", qty: 2 },
  { sku: "cinto", nome: "Cinto", qty: 1 },
  { sku: "vestido-m", nome: "Vestido <azul>", qty: 1 },
];
const ENCOMENDA: EncomendaAPreparar = {
  orderId: ORDEM, numeroPublico: "ABCDEFGH", estado: "paga", version: 5, entregaModo: "levantamento",
  criadoAt: "2026-12-23T23:30:00.000Z", linhas: LINHAS, semEle: [],
  preparacao: { estado: "em_preparacao", version: 1, prazoAt: "2026-12-24T23:30:00.000Z", atrasada: false },
  prepara: true, clientePorAvisar: false, falta: null, porDevolverMinor: 0n, devolvidoMinor: 0n,
};
const EM_FALTA = { id: FALTA, pedeReembolso: false, linhas: [{ sku: "cinto", nome: "Cinto", qty: 1 }], valorMinor: 250_000n };
const em = (estado: string, resto: Partial<EncomendaAPreparar> = {}): EncomendaAPreparar => ({
  ...ENCOMENDA, preparacao: { ...ENCOMENDA.preparacao!, estado }, ...resto,
});

/** O COM de duplo: a lista e a resposta que se lhe puserem, e o que lhe pediram. */
class Duplo implements PreparacaoDoPainel {
  readonly pedidos: unknown[] = [];
  lista: ListaDePreparacoes = { encomendas: [ENCOMENDA], haMais: false, conferencia: true, prazoHoras: 24 };
  feito: Resposta<Feito> = { tipo: "ok", valor: { feito: true } };
  emBaixo = false;

  async listarPreparacoes(tenantId: string): Promise<Resposta<ListaDePreparacoes>> {
    assert.equal(tenantId, TENANT);
    return this.emBaixo ? { tipo: "erro", erro: "UPSTREAM_DOWN" } : { tipo: "ok", valor: this.lista };
  }
  async preparar(tenantId: string, a: Actor, accao: Accao) {
    this.pedidos.push([tenantId, a.id, accao]);
    return this.feito;
  }
}

function montar(preparacao: PreparacaoDoPainel | undefined) {
  const metricas = new MetricasDoPainel();
  const revogacoes = new RevogacoesEmMemoria();
  const app = rotasDoPainel({
    comercio: new ComercioEmMemoria(),
    preparacao,
    canal: new CanalEmMemoria(),
    revogacoes,
    metricas,
    casos: { porId: async (id) => (id === DONO ? { tenantId: TENANT, fase: "activo" } : null) },
    anelDaAssinatura: [SEGREDO, null],
    relogio: () => INICIO,
  });
  return { app, metricas, revogacoes };
}

const SESSAO = novaSessao(TENANT, DONO, INICIO);
const COOKIE = `${NOME_DO_COOKIE_DO_PAINEL}=${cunharSessao(SESSAO, SEGREDO)}`;
const URL_DA_PAGINA = "http://127.0.0.1/painel/preparacao";
const PASSO = { accao: "passo", encomenda: ORDEM, versao: "1", para: "em_conferencia" };

let n = 0;
function post(corpo: unknown, extra: Record<string, string> = {}): Request {
  n += 1;
  return new Request(URL_DA_PAGINA, {
    method: "POST",
    headers: { "content-type": "application/json", cookie: COOKIE, "idempotency-key": `chave-da-preparacao-${n}-0000`, ...extra },
    body: JSON.stringify(corpo),
  });
}
const get = (cookie = COOKIE) => new Request(URL_DA_PAGINA, { headers: { cookie } });
const textoDe = async (r: Response) => ((await r.json()) as { texto: string }).texto;

async function paginaCom(encomendas: EncomendaAPreparar[], resto: Partial<ListaDePreparacoes> = {}): Promise<string> {
  const d = new Duplo();
  d.lista = { ...d.lista, encomendas, ...resto };
  const r = await montar(d).app.fetch(get());
  assert.equal(r.status, 200);
  return await r.text();
}
const botoes = (corpo: string): string[] => [...corpo.matchAll(/name="para" value="([a-z_]+)"/g)].map((m) => m[1]!);

test("o pagamento e a preparação leem-se à parte, com os artigos e as horas de Luanda", async () => {
  const paga = await paginaCom([ENCOMENDA]);
  assert.match(paga, /Preparação: <strong>Em preparação<\/strong><br>Pagamento: <strong>Paga<\/strong>/);
  assert.match(paga, /<li>2 × Vestido &lt;azul&gt;<\/li><li>1 × Cinto<\/li>/);
  assert.match(paga, /Para levantar na loja, pedida a 24\/12\/2026 às 00:30/);
  assert.match(paga, /Preparar até 25\/12\/2026 às 00:30/);
  assert.doesNotMatch(paga, /class="aviso"/);
  const numerario = await paginaCom([em("pronta", { estado: "aguarda_pagamento", entregaModo: "entrega" })]);
  assert.match(numerario, /<strong>Pronta<\/strong><br>Pagamento: <strong>Por pagar, em dinheiro<\/strong><br>Para entregar/);
  assert.match(numerario, /Não há encomendas por preparar/);
  assert.match(numerario, /<h2>Prontas<\/h2>/);
});

test("cada ponto só oferece os passos que o COM aceita", async () => {
  assert.deepEqual(botoes(await paginaCom([{ ...ENCOMENDA, preparacao: null }])), ["em_preparacao"]);
  assert.deepEqual(botoes(await paginaCom([em("em_preparacao")])), ["em_conferencia"]);
  assert.deepEqual(botoes(await paginaCom([em("em_preparacao")], { conferencia: false })), ["em_conferencia", "pronta"]);
  assert.deepEqual(botoes(await paginaCom([em("em_conferencia")])), ["pronta"]);
  assert.deepEqual(botoes(await paginaCom([em("pronta")])), []);
  assert.deepEqual(botoes(await paginaCom([em("em_conferencia", { falta: EM_FALTA })])), []);
  // Por começar, a versão é a zero: é a que o COM espera para criar a preparação.
  assert.match(await paginaCom([{ ...ENCOMENDA, preparacao: null }]), /data-versao="0"/);
});

test("o artigo em falta regista-se por artigo, e só antes de estar pronta", async () => {
  const corpo = await paginaCom([ENCOMENDA]);
  // As duas linhas do vestido são um campo só, com as três unidades.
  assert.deepEqual([...corpo.matchAll(/name="(falta:[^"]+)"[^>]*max="(\d+)"/g)].map((m) => [m[1], m[2]]), [
    ["falta:vestido-m", "3"], ["falta:cinto", "1"],
  ]);
  for (const e of [em("pronta"), { ...ENCOMENDA, preparacao: null }, em("em_preparacao", { falta: EM_FALTA })]) {
    assert.doesNotMatch(await paginaCom([e]), /Falta um artigo/);
  }
});

test("a falta diz se o cliente já decidiu, e a diferença por devolver fica à vista", async () => {
  const espera = await paginaCom([em("em_preparacao", { falta: EM_FALTA })]);
  assert.match(espera, /Em falta: 1 × Cinto \(2 500 Kz\)\. O cliente ainda não decidiu/);
  assert.match(espera, new RegExp(`data-accao="resolvida" data-falta="${FALTA}"`));
  assert.doesNotMatch(espera, /Aceitar o reembolso/);
  const pedido = await paginaCom([em("em_preparacao", { falta: { ...EM_FALTA, pedeReembolso: true } })]);
  assert.match(pedido, new RegExp(`data-accao="reembolso" data-encomenda="${ORDEM}" data-versao="5"`));
  assert.match(pedido, /data-accao="resolvida"/);
  // Já entregue: só está na lista pelo dinheiro, e não se prepara nem se diz «por pagar».
  const devolver = await paginaCom([em("pronta", { estado: "entregue", prepara: false, porDevolverMinor: 250_000n })]);
  assert.match(devolver, /Por devolver ao cliente: 2 500 Kz/);
  assert.doesNotMatch(devolver, /Pagamento:|Falta um artigo|<h2>Prontas/);
});

test("KAM-633: sem nada para o cliente escolher, a página diz que a conversa passa a uma pessoa", async () => {
  // Antes de registar: o que vai acontecer depende do pagamento e das definições.
  const PASSA = /passa para uma pessoa da loja, e enquanto lá estiver o assistente não responde a este cliente/;
  const confirmar = async (e: EncomendaAPreparar, extra: Partial<ListaDePreparacoes> = {}): Promise<string> =>
    /data-confirmar="(Registar que faltam[^"]*)"/.exec(await paginaCom([e], extra))![1]!;
  const nenhuma = await confirmar(ENCOMENDA, { saidasActivas: [] });
  assert.match(nenhuma, PASSA);
  assert.match(nenhuma, /mude «Artigo em falta» nas definições/);
  const ambas = ["seguir_sem_ele", "pedir_reembolso"];
  assert.match(await confirmar({ ...ENCOMENDA, estado: "aguarda_pagamento" }, { saidasActivas: ambas }), /ainda não está paga/);
  const todas = await confirmar(ENCOMENDA, { saidasActivas: ambas });
  assert.match(todas, /O cliente escolhe na conversa o que prefere/);
  assert.doesNotMatch(todas, PASSA);
  const seguir = await confirmar(ENCOMENDA, { saidasActivas: ["seguir_sem_ele"] });
  assert.match(seguir, /Se não puder seguir, a conversa passa/);
  // Um COM anterior não diz as saídas, e a página não as inventa.
  assert.match(await confirmar(ENCOMENDA), /^Registar que faltam estes artigos\? O cliente só é avisado/);

  // Depois de registar: quem não tem o que escolher não «ainda não decidiu».
  const com = (falta: Partial<NonNullable<EncomendaAPreparar["falta"]>>, resto: Partial<EncomendaAPreparar> = {}) =>
    paginaCom([em("em_preparacao", { falta: { ...EM_FALTA, ...falta }, ...resto })]);
  const parado = await com({ saidas: [] });
  assert.match(parado, /não tem como escolher na conversa: fale com ele no atendimento\. Enquanto a conversa estiver com uma pessoa da loja/);
  assert.doesNotMatch(parado, /ainda não decidiu/);
  assert.match(await com({ saidas: [] }, { clientePorAvisar: true }), /ainda não sabe, e não tem como escolher/);
  assert.match(await com({ saidas: ["seguir_sem_ele"] }), /O cliente ainda não decidiu/);
});

test("KAM-637: a loja sabe que há uma observação antes dos artigos, e abre-a com o pedido registado", async () => {
  const ver = await paginaCom([em("em_preparacao", { observacao: "ver" })]);
  assert.match(ver, new RegExp(`<form method="post" action="/painel/encomendas/${ORDEM}/contacto">`));
  assert.ok(ver.indexOf("Ver a observação") < ver.indexOf("Vestido"), "vem antes dos artigos");
  assert.match(await paginaCom([em("em_preparacao", { observacao: "ao_comecar" })]), /assim que carregar em «Começar a preparar»/);
  assert.match(await paginaCom([em("em_preparacao", { observacao: "depois" })]), /depois de confirmar o pagamento/);
  // Já pronta, não se manda ler antes de preparar.
  const pronta = await paginaCom([em("pronta", { observacao: "ver" })]);
  assert.match(pronta, /Ver a observação/);
  assert.doesNotMatch(pronta, /antes de preparar/);
  // Não saber diz-se uma vez, e não em cada encomenda.
  const porLer = await paginaCom([em("em_preparacao", { observacao: "por_ler" }), em("pronta", { observacao: "por_ler" })]);
  assert.equal(porLer.match(/Não conseguimos ver que encomendas/g)?.length, 1);
  // Sem observação, com um COM anterior, ou numa que já não se prepara, não se diz nada.
  for (const resto of [{}, { observacao: null }, { observacao: "ver", prepara: false, estado: "cancelada" }] as const) {
    assert.doesNotMatch(await paginaCom([em("em_preparacao", resto)]), /observação/);
  }
});

test("KAM-391: com o stock por pontos, a linha diz de onde se tira, uma vez por artigo", async () => {
  const saiDe = [
    { ponto: "Armazém <1>", sku: "vestido-m", qty: 2 },
    { ponto: "Loja Maianga", sku: "vestido-m", qty: 1 },
  ];
  const pagina = await paginaCom([em("em_preparacao", { saiDe })]);
  assert.deepEqual(pagina.match(/Tirar de: [^<]*/g), ["Tirar de: Armazém &lt;1&gt; (2), Loja Maianga (1)"]);
  assert.doesNotMatch(await paginaCom([em("em_preparacao")]), /Tirar de/);
});

test("o que o cliente não leva, o que parou e o que já se devolveu dizem-se", async () => {
  const sem = await paginaCom([em("em_preparacao", { semEle: [{ sku: "cinto", nome: "Cinto", qty: 1 }] })]);
  assert.match(sem, /Segue sem: 1 × Cinto\./);
  for (const [estado, texto] of [
    ["expirada", /Não a prepare nem a entregue\. O prazo para pagar acabou/],
    ["cancelada", /Não a prepare nem a entregue\. A encomenda foi cancelada/],
    ["aguarda_pagamento", /Pare de preparar\. O cliente deixou de pagar em dinheiro/],
  ] as const) {
    const parada = await paginaCom([em("pronta", { estado, prepara: false })]);
    assert.match(parada, texto);
    assert.deepEqual(botoes(parada), []);
  }
  const falta = { ...EM_FALTA, pedeReembolso: true, valorMinor: 0n };
  const outra = await paginaCom([em("em_preparacao", { falta, devolvidoMinor: 100_000n })]);
  assert.match(outra, /Já devolveu 1 000 Kz desta encomenda: desconte-os/);
  assert.match(outra, /Em falta: 1 × Cinto\. O cliente pediu/);
});

test("o prazo passado avisa no cimo e na encomenda", async () => {
  const atrasada = em("em_preparacao", { preparacao: { ...ENCOMENDA.preparacao!, atrasada: true } });
  const uma = await paginaCom([atrasada], { haMais: true });
  assert.match(uma, /Há 1 encomenda que passou do prazo de 24 horas da loja sem ficar pronta/);
  assert.match(uma, /Passou do prazo da loja \(25\/12\/2026 às 00:30\)/);
  assert.match(uma, /Mostram-se 1 encomendas, das por preparar às prontas/);
  assert.match(await paginaCom([atrasada, atrasada], { prazoHoras: 1 }), /Há 2 encomendas que passaram do prazo de 1 hora da loja sem ficar prontas/);
});

test("cada acção leva ao COM só o que é dela, e o mesmo toque grava uma vez", async () => {
  const d = new Duplo();
  const { app } = montar(d);
  const chave = { "idempotency-key": "chave-da-preparacao-repetida" };
  assert.equal((await app.fetch(post(PASSO, chave))).status, 200);
  const repetida = await app.fetch(post(PASSO, chave));
  assert.deepEqual([repetida.status, repetida.headers.get("idempotent-replayed")], [200, "true"]);
  assert.equal((await app.fetch(post({ ...PASSO, para: "pronta" }, chave))).status, 422);
  await app.fetch(post({ accao: "falta", encomenda: ORDEM, "falta:vestido-m": "2", "falta:cinto": "0", "falta:x": "" }));
  await app.fetch(post({ accao: "resolvida", falta: FALTA }));
  await app.fetch(post({ accao: "devolvida", encomenda: ORDEM, valor: "250000" }));
  await app.fetch(post({ accao: "reembolso", encomenda: ORDEM, versao: "5" }));
  assert.deepEqual(d.pedidos, [
    { tipo: "passo", orderId: ORDEM, para: "em_conferencia", version: 1 },
    { tipo: "falta", orderId: ORDEM, linhas: [{ sku: "vestido-m", qty: 2 }] },
    { tipo: "resolvida", faltaId: FALTA },
    { tipo: "devolvida", orderId: ORDEM, valorMinor: 250_000n },
    { tipo: "reembolso", orderId: ORDEM, version: 5, porque: "artigo_em_falta" },
  ].map((x) => [TENANT, DONO, x]));
});

test("cada recusa tem um texto, e o mesmo pedido pode repetir-se", async () => {
  const d = new Duplo();
  const { app, metricas } = montar(d);
  const chave = { "idempotency-key": "chave-da-preparacao-recusada" };
  for (const [resposta, estado, texto] of [
    [{ tipo: "ok", valor: { feito: false, motivo: "artigo_em_falta" } }, 409, /artigo em falta por resolver/],
    [{ tipo: "conflito", valor: {} }, 409, /Outra pessoa mexeu/],
    [{ tipo: "erro", erro: "NOT_FOUND" }, 409, /mudou entretanto/],
    [{ tipo: "erro", erro: "VALIDATION_ERROR" }, 409, /mudou entretanto/],
    [{ tipo: "erro", erro: "UPSTREAM_DOWN" }, 503, /Tente outra vez/],
  ] as const) {
    d.feito = resposta as Resposta<Feito>;
    const r = await app.fetch(post(PASSO, chave));
    assert.equal(r.status, estado);
    assert.match(await textoDe(r), texto);
  }
  assert.equal(metricas.valor("preparacao_gravar", "conflito"), 4);
  d.feito = { tipo: "ok", valor: { feito: true } };
  assert.equal((await app.fetch(post(PASSO, chave))).status, 200);
});

test("o que não serve recusa-se antes do COM", async () => {
  const d = new Duplo();
  const { app } = montar(d);
  const daFalta = (campos: Record<string, string>) => post({ accao: "falta", encomenda: ORDEM, ...campos });
  const pedidos: readonly (readonly [Request, number])[] = [
    [post([1]), 400],
    [post({ accao: "apagar" }), 400],
    [post({ ...PASSO, versao: "x" }), 400],
    [post({ ...PASSO, para: "paga" }), 400],
    [post({ accao: "reembolso", encomenda: ORDEM }), 400],
    [post({ accao: "devolvida", encomenda: ORDEM }), 400],
    [daFalta({}), 400],
    [daFalta({ "falta:cinto": "0" }), 400],
    [daFalta({ "falta:cinto": "1", "falta:x": "-1" }), 400],
    [daFalta({ "falta:cinto": "1.5" }), 400],
    [post({ ...PASSO, lixo: "x".repeat(CORPO_MAXIMO_DA_ACCAO) }), 400],
    [post(PASSO, { "idempotency-key": "x" }), 400],
    [post(PASSO, { "content-type": "text/plain" }), 415],
    [post(PASSO, { cookie: "" }), 401],
    [get(""), 401],
  ];
  for (const [i, [pedido, estado]] of pedidos.entries()) assert.equal((await app.fetch(pedido)).status, estado, `caso ${i}`);
  assert.deepEqual(d.pedidos, []);
});

test("sessão revogada não grava; flag desligada dá 404 e COM em baixo dá 503", async () => {
  const d = new Duplo();
  const m = montar(d);
  await m.revogacoes.revogar(SESSAO);
  assert.equal((await m.app.fetch(post(PASSO))).status, 401);
  assert.deepEqual(d.pedidos, []);
  const semFlag = montar(undefined).app;
  for (const pedido of [get(), post(PASSO)]) assert.equal((await semFlag.fetch(pedido)).status, 404);
  d.emBaixo = true;
  assert.equal((await montar(d).app.fetch(get())).status, 503);
});

test("o cliente do COM manda os nomes da API interna e lê o dinheiro como inteiro", async () => {
  const vistos: unknown[] = [];
  let resposta: unknown;
  const com = new ComercioPorHttp("http://com:3002", "x", async (url, init) => {
    const { actor: _, trace_id: __, ...corpo } = JSON.parse(String(init.body)) as Record<string, unknown>;
    vistos.push([new URL(url).pathname, corpo]);
    return Response.json(resposta);
  });
  const a = { id: DONO, traceId: "t" };
  const comFalta = { ...ENCOMENDA, falta: EM_FALTA, porDevolverMinor: 9n };
  const fio = (x: unknown) => JSON.parse(JSON.stringify(x, (_k, v: unknown) => (typeof v === "bigint" ? v.toString() : v))) as unknown;
  const lista = { encomendas: [ENCOMENDA, comFalta], haMais: false, conferencia: true, prazoHoras: 24 };
  resposta = { tipo: "ok", valor: fio(lista) };
  assert.deepEqual(await com.listarPreparacoes(TENANT, a), { tipo: "ok", valor: lista });
  resposta = { tipo: "ok", valor: { feito: true } };
  await com.preparar(TENANT, a, { tipo: "passo", orderId: "o", para: "pronta", version: 2 });
  await com.preparar(TENANT, a, { tipo: "falta", orderId: "o", linhas: [{ sku: "s", qty: 1 }] });
  await com.preparar(TENANT, a, { tipo: "resolvida", faltaId: "f" });
  await com.preparar(TENANT, a, { tipo: "devolvida", orderId: "o", valorMinor: 9n });
  resposta = { tipo: "ok", valor: { orderId: "o", estado: "reembolso_pendente", version: 6 } };
  assert.deepEqual(await com.preparar(TENANT, a, { tipo: "reembolso", orderId: "o", version: 5, porque: "artigo_em_falta" }), { tipo: "ok", valor: { feito: true } });
  assert.deepEqual(vistos, [
    ["/internal/preparations", {}],
    ["/internal/transition", { order_id: "o", preparacao: "pronta", expected_version: 2 }],
    ["/internal/report-missing-item", { order_id: "o", linhas: [{ sku: "s", qty: 1 }] }],
    ["/internal/resolve-missing-item", { falta_id: "f" }],
    ["/internal/resolve-missing-item", { order_id: "o", valor_minor: "9" }],
    ["/internal/transition", { order_id: "o", para: "reembolso_pendente", expected_version: 5, causa: "artigo_em_falta" }],
  ]);
  resposta = { tipo: "erro", erro: "UPSTREAM_DOWN" };
  assert.deepEqual(await com.listarPreparacoes(TENANT, a), resposta);
  assert.deepEqual(await com.preparar(TENANT, a, { tipo: "reembolso", orderId: "o", version: 5, porque: "artigo_em_falta" }), resposta);
});

test("há um texto para cada recusa e um nome para cada estado do COM", async () => {
  const contrato = await readFile(new URL("../../com/src/preparacao/contrato.ts", import.meta.url), "utf8");
  const codigos = (inicio: string) => {
    const bloco = contrato.split(inicio)[1]!.split(" as const;")[0]!;
    return [...bloco.matchAll(/"([a-z_]+)"/g)].map((m) => m[1]!).sort();
  };
  assert.deepEqual(Object.keys(TEXTOS_DAS_RECUSAS).sort(), codigos("RECUSAS_DA_PREPARACAO ="));
  assert.deepEqual(Object.keys(NOMES_DA_PREPARACAO).sort(), codigos("ESTADOS_DA_PREPARACAO ="));
});

test("o menu só mostra a preparação com a flag ligada, e o guião compila", async () => {
  const antes = process.env["COM_PREPARACAO"];
  const { app } = montar(new Duplo());
  const menu = async () => (await (await app.request(get())).text()).includes('<a href="/painel/preparacao">');
  try {
    delete process.env["COM_PREPARACAO"];
    assert.equal(await menu(), false);
    process.env["COM_PREPARACAO"] = "1";
    assert.equal(await menu(), true);
  } finally {
    if (antes === undefined) delete process.env["COM_PREPARACAO"];
    else process.env["COM_PREPARACAO"] = antes;
  }
  assert.doesNotThrow(() => new vm.Script(GUIAO_DA_PREPARACAO));
});
