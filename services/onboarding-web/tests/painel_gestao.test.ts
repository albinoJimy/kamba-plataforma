/**
 * A gestão das vendas no painel (KAM-411), pela superfície HTTP.
 */

import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
import { test } from "node:test";

import { CanalEmMemoria } from "../src/painel/canal.ts";
import { ComercioEmMemoria, ComercioPorHttp, type Encomenda, type Oferta, type Resposta } from "../src/painel/comercio.ts";
import { TEXTOS_DAS_PASSAGENS } from "../src/painel/correccao.ts";
import {
  type CorreccoesDaEncomenda,
  type FeitoDaGestao,
  type FichaDoCliente,
  type GestaoDoPainel,
  type PedidoDeDevolucao,
  type Lista,
  type ReservaActiva,
  TEXTOS_DAS_CAUSAS,
  TEXTOS_DAS_RECUSAS_DA_GESTAO,
  TEXTOS_DOS_MOTIVOS_DA_CORRECCAO,
  type VendasPorFazer,
} from "../src/painel/gestao.ts";
import { MetricasDoPainel } from "../src/painel/metricas.ts";
import type { OpcoesDoPainel } from "../src/painel/rotas_comum.ts";
import { rotasDoPainel } from "../src/painel/rotas.ts";
import { NOME_DO_COOKIE_DO_PAINEL, RevogacoesEmMemoria, cunharSessao, novaSessao } from "../src/painel/sessao.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const DONO = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";
const SEGREDO = new Uint8Array(32).fill(7);
const INICIO = new Date("2026-12-24T09:00:00.000Z");
const SESSAO = novaSessao(TENANT, DONO, INICIO);
const COOKIE = `${NOME_DO_COOKIE_DO_PAINEL}=${cunharSessao(SESSAO, SEGREDO)}`;
const ORDEM = "11111111-1111-4111-8111-111111111111";
const CORRECCAO = "22222222-2222-4222-8222-222222222222";
const ZONA = "44444444-4444-4444-8444-444444444444";
const PONTO = "55555555-5555-4555-8555-555555555555";
const POR_PAGAR: Encomenda = {
  orderId: ORDEM, numeroPublico: "ES<00001", estado: "aguarda_pagamento", totalMinor: 1_250_000n, currency: "AOA",
  criadoAt: "2026-12-23T10:00:00.000Z", contactId: "33333333-3333-4333-8333-333333333333",
  linhas: [
    { sku: "arroz", nome: "Arroz 5 kg", qty: 2, precoMinor: 500_000n, cotada: false },
    { sku: "bolo", nome: "Bolo <de festa>", qty: 3, precoMinor: 250_000n, cotada: true },
  ],
  entrega: { zona: "Maianga", taxaMinor: 0n },
};
const RESERVA: ReservaActiva = {
  orderId: ORDEM, numeroPublico: "ES<00001", artigos: [{ nome: "Arroz <5 kg>", qty: 2 }],
  prazoAt: "2026-12-24T22:30:00.000Z", limiteAt: "2026-12-26T10:00:00.000Z",
  naoLiberta: null, naoProlonga: null, correccaoId: null,
};
const uma = <T>(x: T): Lista<T> => ({ linhas: [x], haMais: false });
const vazia = { linhas: [], haMais: false };

const PRAZO = "2026-12-28T10:00:00.000Z";

class Duplo implements GestaoDoPainel {
  readonly pedidos: unknown[][] = [];
  reservas: Resposta<Lista<ReservaActiva>> = { tipo: "ok", valor: uma(RESERVA) };
  vendas: VendasPorFazer = { perdidas: vazia, carrinhos: vazia };
  feito: Resposta<FeitoDaGestao> = { tipo: "ok", valor: { feito: true } };
  correccoes: Resposta<CorreccoesDaEncomenda> = { tipo: "ok", valor: { correccoes: [], naoCorrige: null, maximoMinor: 0n } };
  ficha: Resposta<FichaDoCliente> = {
    tipo: "ok",
    valor: { nome: null, encomendas: vazia, totais: { encomendas: 0, pagas: 0, pagoMinor: 0n }, passagens: vazia },
  };
  async #fazer(...x: unknown[]) {
    this.pedidos.push(x);
    return this.feito;
  }
  async reservasActivas(tenantId: string) {
    assert.equal(tenantId, TENANT);
    return this.reservas;
  }
  async vendasPorFazer() {
    return { tipo: "ok", valor: this.vendas } as const;
  }
  libertarReserva = (t: string, a: { id: string }, o: string) => this.#fazer("libertar", t, a.id, o);
  prolongarReserva = (t: string, a: { id: string }, o: string, h: number, p: string) => this.#fazer("prolongar", t, a.id, o, h, p);
  proporCorreccao = (t: string, a: { id: string }, o: string, p: unknown) => this.#fazer("corrigir", t, a.id, o, p);
  retirarCorreccao = (t: string, a: { id: string }, c: string) => this.#fazer("retirar", t, a.id, c);
  devolverParte = (t: string, a: { id: string }, o: string, p: PedidoDeDevolucao) => this.#fazer("reembolsar", t, a.id, o, p.valorMinor, p.motivo, p.maximoMinor);
  async correccoesDaEncomenda() {
    return this.correccoes;
  }
  async fichaDoCliente(t: string, a: { id: string }, o: string) {
    this.pedidos.push(["ficha", t, a.id, o]);
    return this.ficha;
  }
}

function montar(gestao: GestaoDoPainel | undefined, encomenda: Encomenda = POR_PAGAR, mais: Partial<OpcoesDoPainel> = {}) {
  const comercio = new ComercioEmMemoria();
  comercio.encomendas.set(TENANT, [encomenda]);
  const metricas = new MetricasDoPainel();
  const revogacoes = new RevogacoesEmMemoria();
  const app = rotasDoPainel({
    comercio, gestao, metricas, revogacoes,
    canal: new CanalEmMemoria(),
    casos: { porId: async (id) => (id === DONO ? { tenantId: TENANT, fase: "activo" } : null) },
    anelDaAssinatura: [SEGREDO, null],
    relogio: () => INICIO,
    ...mais,
  });
  const pedir = async (caminho: string, metodo = "GET", cabecalhos: Record<string, string> = {}) =>
    app.fetch(new Request(`http://127.0.0.1${caminho}`, { method: metodo, headers: { cookie: COOKIE, ...cabecalhos } }));
  const gravar = async (corpo: unknown, cabecalhos: Record<string, string> = {}) =>
    app.fetch(
      new Request("http://127.0.0.1/painel/gestao", {
        method: "POST",
        headers: { cookie: COOKIE, "content-type": "application/json", "idempotency-key": randomUUID(), ...cabecalhos },
        body: typeof corpo === "string" ? corpo : JSON.stringify(corpo),
      }),
    );
  return { pedir, gravar, metricas, revogacoes, comercio };
}

const ler = async (r: Response | Promise<Response>): Promise<string> => (await r).text();

test("as reservas dizem os artigos, o prazo e o limite, com o que se pode fazer e sem valores", async () => {
  const html = await ler(montar(new Duplo()).pedir("/painel/gestao"));
  assert.match(html, new RegExp(`href="/painel/encomendas/${ORDEM}">ES&lt;00001</a>`));
  assert.match(html, /2 × Arroz &lt;5 kg&gt;/);
  assert.match(html, /Pode pagar até 24\/12\/2026 às 23:30\./);
  assert.match(html, /No máximo até 26\/12\/2026 às 11:00\./);
  for (const accao of ["libertar", "prolongar"]) assert.match(html, new RegExp(`data-accao="${accao}" data-encomenda="${ORDEM}"`));
  assert.match(html, new RegExp(`href="/painel/encomendas/${ORDEM}/correccao"`));
  assert.doesNotMatch(html, /\d Kz/u);
});

test("uma reserva em que não se mexe diz porquê, em vez do botão, e uma vez só", async () => {
  const d = new Duplo();
  d.reservas = { tipo: "ok", valor: uma({ ...RESERVA, naoLiberta: "em_verificacao", naoProlonga: "em_verificacao" }) };
  const presa = await ler(montar(d).pedir("/painel/gestao"));
  assert.doesNotMatch(presa, /data-accao=/);
  assert.equal(presa.split(TEXTOS_DAS_RECUSAS_DA_GESTAO["em_verificacao"]!).length, 2);
  d.reservas = { tipo: "ok", valor: { linhas: [{ ...RESERVA, prazoAt: null, naoProlonga: "por_referencia", correccaoId: CORRECCAO }], haMais: true } };
  const referencia = await ler(montar(d).pedir("/painel/gestao"));
  assert.match(referencia, /data-accao="libertar"/);
  assert.match(referencia, /pagamento por referência não se prolonga/);
  assert.match(referencia, /ainda não recebeu os dados para pagar/);
  assert.match(referencia, /Há uma mudança à espera da resposta do cliente/);
  assert.match(referencia, /Mostram-se só 1\./);
});

test("as vendas perdidas dizem a causa, e os carrinhos não dizem de quem são", async () => {
  const d = new Duplo();
  d.reservas = { tipo: "ok", valor: vazia };
  const perdida = { orderId: ORDEM, numeroPublico: "ES<00001", perdidaAt: "2026-12-23T23:30:00.000Z", artigos: [{ nome: "Arroz", qty: 1 }] };
  d.vendas = {
    perdidas: { linhas: [{ ...perdida, causa: "payment.expired" }, { ...perdida, causa: "constructor" }], haMais: false },
    carrinhos: uma({ mexidoAt: "2026-12-24T07:00:00.000Z", vencido: true, artigos: [{ nome: "Óleo <1 l>", qty: 3 }] }),
  };
  const html = await ler(montar(d).pedir("/painel/gestao"));
  assert.match(html, /Nenhuma encomenda por pagar tem artigos reservados/);
  assert.match(html, /24\/12\/2026 às 00:30\. Passou o prazo para pagar\./);
  assert.match(html, /24\/12\/2026 às 00:30\.<\/p>/);
  assert.match(html, /Parado desde 24\/12\/2026 às 08:00\. Já não volta sozinho ao cliente\./);
  assert.match(html, /3 × Óleo &lt;1 l&gt;/);
});

test("as cinco acções chegam ao COM com a loja e o dono da sessão", async () => {
  const d = new Duplo();
  const { gravar } = montar(d);
  const corrigir = { accao: "corrigir", encomenda: ORDEM, motivo: "sem_stock" };
  const linhas = [{ sku: "arroz", qty: 1 }, { sku: "bolo", qty: 0 }, { sku: "arroz", qty: 2 }];
  for (const corpo of [
    { accao: "libertar", encomenda: ORDEM },
    { accao: "prolongar", encomenda: ORDEM, horas: "24", prazo: PRAZO },
    { ...corrigir, linhas, entrega: "" },
    { ...corrigir, linhas, entrega: `zona:${ZONA}` },
    { ...corrigir, linhas, entrega: `ponto:${PONTO}` },
    { ...corrigir, linhas, entrega: "levantamento" },
    { accao: "retirar", correccao: CORRECCAO },
    { accao: "reembolsar", encomenda: ORDEM, motivo: "outro", valor_kz: "1500", maximo: "900000" },
  ]) {
    assert.equal((await gravar(corpo)).status, 200, JSON.stringify(corpo));
  }
  // A quantidade zero tira o artigo, e o mesmo artigo duas vezes soma-se.
  const pedido = { motivo: "sem_stock", linhas: [{ sku: "arroz", qty: 3 }] };
  assert.deepEqual(d.pedidos, [
    ["libertar", TENANT, DONO, ORDEM],
    ["prolongar", TENANT, DONO, ORDEM, 24, PRAZO],
    ["corrigir", TENANT, DONO, ORDEM, pedido],
    ["corrigir", TENANT, DONO, ORDEM, { ...pedido, entrega: { modo: "entrega", zona_id: ZONA } }],
    ["corrigir", TENANT, DONO, ORDEM, { ...pedido, entrega: { modo: "levantamento", ponto_id: PONTO } }],
    ["corrigir", TENANT, DONO, ORDEM, { ...pedido, entrega: { modo: "levantamento" } }],
    ["retirar", TENANT, DONO, CORRECCAO],
    ["reembolsar", TENANT, DONO, ORDEM, 150_000n, "outro", 900_000n],
  ]);
});

test("a mesma chave não devolve dinheiro duas vezes, e uma recusa pode repetir-se", async () => {
  const d = new Duplo();
  const { gravar } = montar(d);
  const corpo = { accao: "reembolsar", encomenda: ORDEM, motivo: "outro", valor_kz: "1500", maximo: "900000" };
  const chave = { "idempotency-key": "chave-de-ensaio-0001" };
  d.feito = { tipo: "erro", erro: "UPSTREAM_DOWN" };
  assert.equal((await gravar(corpo, chave)).status, 503);
  d.feito = { tipo: "ok", valor: { feito: true } };
  assert.equal((await gravar(corpo, chave)).status, 200);
  assert.equal((await gravar(corpo, chave)).headers.get("idempotent-replayed"), "true");
  assert.equal(d.pedidos.length, 2);
  assert.equal((await gravar({ ...corpo, valor_kz: "1501" }, chave)).status, 422);
  assert.equal(d.pedidos.length, 2);
});

test("o que o COM recusa diz-se por palavras, com o artigo, e uma avaria não parece um sucesso", async () => {
  const d = new Duplo();
  const { gravar, metricas } = montar(d);
  const corpo = { accao: "libertar", encomenda: ORDEM };
  for (const [motivo, texto] of Object.entries(TEXTOS_DAS_RECUSAS_DA_GESTAO)) {
    d.feito = { tipo: "ok", valor: { feito: false, motivo, sku: "arroz" } };
    const r = await gravar(corpo);
    assert.deepEqual([r.status, await r.json()], [409, { erro: "recusado", texto, sku: "arroz" }]);
  }
  d.feito = { tipo: "ok", valor: { feito: false, motivo: "valor_a_mais", maximoMinor: 1_249_999n } };
  assert.match(((await (await gravar(corpo)).json()) as { texto: string }).texto, /O máximo agora é 12.499\sKz\.$/u);
  d.feito = { tipo: "ok", valor: { feito: false } };
  assert.match(await ler(gravar(corpo)), /Recarregue a página/);
  for (const [erro, estado] of [["NOT_FOUND", 409], ["VALIDATION_ERROR", 400], ["UPSTREAM_DOWN", 503]] as const) {
    d.feito = { tipo: "erro", erro };
    assert.equal((await gravar(corpo)).status, estado);
  }
  assert.equal(metricas.valor("gestao_gravar", "indisponivel"), 1);
});

test("as barreiras: flag, sessão, revogação, tipo, chave e corpo", async () => {
  const d = new Duplo();
  const { gravar, pedir, revogacoes } = montar(d);
  const bom = { accao: "libertar", encomenda: ORDEM };
  const desligada = montar(undefined);
  assert.equal((await desligada.gravar(bom)).status, 404);
  assert.equal((await desligada.pedir("/painel/gestao")).status, 404);
  assert.equal((await desligada.pedir(`/painel/encomendas/${ORDEM}/correccao`)).status, 404);
  assert.equal((await desligada.pedir(`/painel/encomendas/${ORDEM}/cliente`, "POST")).status, 404);
  assert.doesNotMatch(await ler(desligada.pedir(`/painel/encomendas/${ORDEM}`)), /correccao|ficha do cliente/);
  assert.equal((await gravar(bom, { cookie: "" })).status, 401);
  assert.equal((await gravar(bom, { "content-type": "text/plain" })).status, 415);
  assert.equal((await gravar(bom, { "idempotency-key": "curta" })).status, 400);
  const corrigir = { accao: "corrigir", encomenda: ORDEM, motivo: "outro", linhas: [], entrega: "" };
  for (const mau of [
    "{", "null", "[]", { accao: "libertar" }, { accao: "libertar", encomenda: "x" }, { accao: "outra", encomenda: ORDEM, motivo: "outro" },
    { accao: "prolongar", encomenda: ORDEM, horas: "0", prazo: PRAZO }, { accao: "prolongar", encomenda: ORDEM, horas: 24, prazo: PRAZO },
    { accao: "prolongar", encomenda: ORDEM, horas: "24" }, { accao: "prolongar", encomenda: ORDEM, horas: "24", prazo: "" },
    { accao: "retirar", encomenda: ORDEM }, { ...corrigir, motivo: "toString" }, { ...corrigir, entrega: undefined },
    { ...corrigir, entrega: "zona:x" }, { ...corrigir, entrega: `rua:${ZONA}` }, { ...corrigir, linhas: "x" },
    { ...corrigir, linhas: [null] }, { ...corrigir, linhas: [{ sku: "a", qty: 1.5 }] }, { ...corrigir, linhas: [{ sku: "a", qty: -1 }] },
    { accao: "reembolsar", encomenda: ORDEM, motivo: "outro", valor_kz: "0", maximo: "9" }, { accao: "reembolsar", encomenda: ORDEM, motivo: "outro", valor_kz: "1,5", maximo: "9" },
    { accao: "reembolsar", encomenda: ORDEM, motivo: "outro", valor_kz: "15" },
    { ...bom, lixo: "x".repeat(9000) },
  ]) {
    assert.equal((await gravar(mau)).status, 400, JSON.stringify(mau).slice(0, 80));
  }
  assert.equal((await pedir("/painel/encomendas/x/correccao")).status, 404);
  await revogacoes.revogar(SESSAO);
  assert.equal((await gravar(bom)).status, 401);
  assert.deepEqual(d.pedidos, []);
});

test("sem o COM, as páginas dizem que não se conseguiu, e não que está vazio", async () => {
  const d = new Duplo();
  const { pedir } = montar(d);
  d.reservas = d.correccoes = d.ficha = { tipo: "erro", erro: "UPSTREAM_DOWN" };
  assert.equal((await pedir("/painel/gestao")).status, 503);
  assert.equal((await pedir(`/painel/encomendas/${ORDEM}/correccao`)).status, 503);
  assert.equal((await pedir(`/painel/encomendas/${ORDEM}/cliente`, "POST")).status, 503);
});

const oferta = (sku: string, extra: Partial<Oferta> = {}): Oferta => ({
  sku, nome: `Produto ${sku}`, precoTipo: "fixo", precoMinor: 100_000n, currency: "AOA", stockModo: "contado",
  stockQuantidade: 5, stockReservada: 0, estado: "publicado", versao: "v", ...extra,
});

test("a correcção mostra as linhas, os artigos que se podem juntar e os destinos, sem o valor", async () => {
  const zonas = { listarZonas: async () => ({ tipo: "ok", valor: [{ id: ZONA, nome: "Talatona", activa: true }, { id: CORRECCAO, nome: "Fechada", activa: false }] }) };
  const pontos = { listarPontos: async () => ({ tipo: "ok", valor: [{ id: PONTO, nome: "Loja <1>", activo: true }] }) };
  const portas = { zonas, pontos } as unknown as Partial<OpcoesDoPainel>;
  const m = montar(new Duplo(), POR_PAGAR, portas);
  m.comercio.semear(TENANT, [
    oferta("feijao"), oferta("rascunho", { estado: "rascunho" }), oferta("camisola", { comVariantes: true }),
    oferta("consulta", { precoTipo: "sob_consulta", precoMinor: null }),
  ], [POR_PAGAR]);
  const html = await ler(m.pedir(`/painel/encomendas/${ORDEM}/correccao`));
  assert.match(html, /<input type="number"[^>]* value="2" required data-sku="arroz" data-nome="Arroz 5 kg">/);
  // Um preço combinado só deixa ficar com a linha ou tirá-la.
  assert.match(html, /<select data-sku="bolo" data-nome="Bolo &lt;de festa&gt;"><option value="3" selected>3, preço combinado<\/option><option value="0">Tirar<\/option>/);
  assert.match(html, /<option value="feijao">Produto feijao<\/option>/);
  assert.doesNotMatch(html, /Produto (rascunho|camisola|consulta)|Fechada|reembolsar/);
  assert.match(html, new RegExp(`<option value="zona:${ZONA}">Entregar em Talatona</option><option value="ponto:${PONTO}">Levantar em Loja &lt;1&gt;</option>`));
  assert.doesNotMatch(html, /\d Kz/u);
  // Quem levanta não deu morada: não se lhe oferece a entrega.
  const { entrega: _, ...levanta } = POR_PAGAR;
  assert.doesNotMatch(await ler(montar(new Duplo(), levanta, portas).pedir(`/painel/encomendas/${ORDEM}/correccao`)), /Entregar em/);
});

test("depois de paga só se devolve uma parte, e uma fechada diz porquê", async () => {
  const d = new Duplo();
  d.correccoes = { tipo: "ok", valor: { correccoes: [], naoCorrige: "ja_paga", maximoMinor: 1_249_999n } };
  const paga = await ler(montar(d, { ...POR_PAGAR, estado: "paga" }).pedir(`/painel/encomendas/${ORDEM}/correccao`));
  assert.match(paga, /data-accao="reembolsar"/);
  assert.match(paga, /até 12.499\sKz\./u);
  assert.match(paga, /é a loja que o devolve/);
  assert.doesNotMatch(paga, /data-accao="corrigir"/);
  d.correccoes = { tipo: "ok", valor: { correccoes: [], naoCorrige: "ja_paga", maximoMinor: 50n } };
  assert.match(await ler(montar(d).pedir(`/painel/encomendas/${ORDEM}/correccao`)), /Não há mais nada desta encomenda/);
  d.correccoes = { tipo: "ok", valor: { correccoes: [], naoCorrige: "ja_fechada", maximoMinor: 0n } };
  const fechada = await ler(montar(d).pedir(`/painel/encomendas/${ORDEM}/correccao`));
  assert.match(fechada, /já está fechada/);
  assert.doesNotMatch(fechada, /<form class="gestao/);
});

test("o que já se corrigiu diz quem, porquê e o que o cliente respondeu", async () => {
  const d = new Duplo();
  const base = {
    id: CORRECCAO, motivo: "sem_stock", por: "dono", criadoAt: "2026-12-24T08:00:00.000Z", artigos: [{ nome: "Arroz", qty: 1 }],
    entregaModo: "entrega", zona: "Maianga", ponto: null, nova: null, valorMinor: null, desfecho: null,
  };
  const versao = { ...base, tipo: "versao_nova" } as const;
  const parte = { ...base, tipo: "reembolso_parcial", estado: "pedida", por: "ops", valorMinor: 150_000n } as const;
  d.correccoes = {
    tipo: "ok",
    valor: {
      correccoes: [
        { ...versao, estado: "proposta" },
        { ...versao, estado: "aceite", entregaModo: "levantamento", nova: { orderId: PONTO, numeroPublico: "NOVA0001" } },
        parte, { ...parte, desfecho: "reembolsado" },
      ],
      naoCorrige: null, maximoMinor: 0n,
    },
  };
  const html = await ler(montar(d).pedir(`/painel/encomendas/${ORDEM}/correccao`));
  assert.equal(html.match(new RegExp(`data-accao="retirar" data-correccao="${CORRECCAO}"`, "g"))?.length, 1);
  assert.match(html, /24\/12\/2026 às 09:00, pela loja\. Falta um artigo\./);
  assert.match(html, new RegExp(`Passou a ser a encomenda <a href="/painel/encomendas/${PONTO}">NOVA0001</a>`));
  assert.match(html, /Levantar na loja/);
  assert.match(html, /Devolver 1.500\sKz: Dinheiro por devolver\./u);
  assert.match(html, /Devolver 1.500\sKz: Devolvido\./u);
  assert.match(html, /pela KAMBÁ/);
});

test("a ficha pede-se por um botão, na origem do painel, e só mostra o que o cliente deu", async () => {
  const d = new Duplo();
  const e = { orderId: ORDEM, numeroPublico: "ES<00001", criadoAt: "2026-12-23T10:00:00.000Z", totalMinor: 1_250_000n };
  d.ficha = {
    tipo: "ok",
    valor: {
      nome: "Ana <Domingos>",
      encomendas: { linhas: [{ ...e, estado: "aguarda_pagamento" }, { ...e, estado: "entregue", totalMinor: 700_000n }], haMais: true },
      totais: { encomendas: 60, pagas: 41, pagoMinor: 9_900_000n },
      passagens: {
        linhas: [
          { motivo: "pedido_humano", abertaAt: "2026-12-20T08:00:00.000Z", retomadaAt: "2026-12-20T09:00:00.000Z" },
          { motivo: "outro", abertaAt: "2026-12-21T08:00:00.000Z", retomadaAt: null },
        ],
        haMais: false,
      },
    },
  };
  const { pedir } = montar(d);
  const caminho = `/painel/encomendas/${ORDEM}/cliente`;
  assert.match(await ler(pedir(`/painel/encomendas/${ORDEM}`)), new RegExp(`<form method="post" action="${caminho}">`));
  assert.deepEqual(d.pedidos, [], "abrir a encomenda não abre a ficha");
  assert.equal((await pedir(caminho)).status, 404, "não há GET que a abra por engano");
  assert.equal((await pedir(caminho, "POST", { "sec-fetch-site": "same-site" })).status, 403);
  assert.equal((await pedir("/painel/encomendas/x/cliente", "POST")).status, 404);
  assert.deepEqual(d.pedidos, []);
  const html = await ler(pedir(caminho, "POST", { "sec-fetch-site": "same-origin" }));
  assert.deepEqual(d.pedidos, [["ficha", TENANT, DONO, ORDEM]]);
  assert.match(html, /Nome: Ana &lt;Domingos&gt;/);
  assert.match(html, /Encomendas: 60\. Pagas: 41\./);
  assert.match(html, /Total pago: 99.000\sKz/u);
  assert.match(html, /À espera de pagamento<\/li>/, "por pagar, sem valor");
  assert.match(html, /Entregue, 7.000\sKz<\/li>/u);
  assert.match(html, /Mostram-se as 2 mais novas/);
  assert.match(html, /Pediu para falar com uma pessoa\. O Assistente retomou-a a 20\/12\/2026 às 10:00\./);
  assert.match(html, /A conversa passou para uma pessoa\. O Assistente ainda não a retomou\./);
  assert.doesNotMatch(html, new RegExp(POR_PAGAR.contactId));
});

test("o adaptador HTTP pede cada rota do COM, e lê os valores sem vírgula flutuante", async () => {
  const pedidos: [string, Record<string, unknown>][] = [];
  const respostas: Record<string, unknown> = {
    "request-partial-refund": { feito: false, motivo: "valor_a_mais", maximoMinor: "99" },
    "order-corrections": { correccoes: [{ id: CORRECCAO, valorMinor: "150000" }, { id: PONTO, valorMinor: null }], naoCorrige: "ja_paga", maximoMinor: "7" },
    "customer-record": { nome: null, encomendas: { linhas: [{ totalMinor: "5" }], haMais: false }, totais: { encomendas: 1, pagas: 1, pagoMinor: "5" }, passagens: vazia },
  };
  const com = new ComercioPorHttp("http://com", "x", async (url, init) => {
    const { actor: _, trace_id: __, ...corpo } = JSON.parse(String(init.body)) as Record<string, unknown>;
    const rota = url.split("/internal/")[1]!;
    pedidos.push([rota, corpo]);
    return new Response(JSON.stringify({ tipo: "ok", valor: respostas[rota] ?? { feito: true } }));
  });
  const a = { id: "dono", traceId: "t" };
  await com.reservasActivas(TENANT, a);
  await com.vendasPorFazer(TENANT, a);
  await com.libertarReserva(TENANT, a, ORDEM);
  await com.prolongarReserva(TENANT, a, ORDEM, 6, PRAZO);
  await com.proporCorreccao(TENANT, a, ORDEM, { motivo: "outro", linhas: [], entrega: { modo: "entrega", zona_id: ZONA } });
  await com.retirarCorreccao(TENANT, a, CORRECCAO);
  assert.deepEqual(await com.devolverParte(TENANT, a, ORDEM, { valorMinor: 150_000n, motivo: "outro", maximoMinor: 900_000n }), { tipo: "ok", valor: { feito: false, motivo: "valor_a_mais", maximoMinor: 99n } });
  const c = await com.correccoesDaEncomenda(TENANT, a, ORDEM);
  assert.deepEqual(c.tipo === "ok" && [c.valor.maximoMinor, ...c.valor.correccoes.map((x) => x.valorMinor)], [7n, 150_000n, null]);
  const f = await com.fichaDoCliente(TENANT, a, ORDEM);
  assert.deepEqual(f.tipo === "ok" && [f.valor.totais.pagoMinor, f.valor.encomendas.linhas[0]!.totalMinor], [5n, 5n]);
  const dela = { order_id: ORDEM };
  assert.deepEqual(pedidos, [
    ["active-reservations", {}], ["lost-sales", {}], ["release-reservation", dela], ["extend-reservation", { ...dela, horas: 6, prazo: PRAZO }],
    ["propose-correction", { ...dela, motivo: "outro", linhas: [], entrega: { modo: "entrega", zona_id: ZONA } }],
    ["withdraw-correction", { correccao_id: CORRECCAO }],
    ["request-partial-refund", { ...dela, valor_minor: "150000", motivo: "outro", maximo_minor: "900000" }], ["order-corrections", dela], ["customer-record", dela],
  ]);
});

test("os textos cobrem os motivos, as recusas e as causas do COM, e nenhum sobra", async () => {
  const fonte = async (nome: string) => readFile(new URL(`../../com/src/gestao/${nome}`, import.meta.url), "utf8");
  const nomes = (texto: string) => [...texto.matchAll(/"([a-z_]+)"/g)].map((m) => m[1]!);
  const contrato = await fonte("contrato.ts");
  const recusas = [...contrato.matchAll(/type Recusa[A-Za-z]+ =([\s\S]*?);/g)].flatMap((m) => nomes(m[1]!));
  const reembolso = nomes(/readonly motivo: ("por_pagar"[^}]*)\}/.exec(contrato)![1]!);
  assert.deepEqual([...new Set([...recusas, ...reembolso])].sort(), Object.keys(TEXTOS_DAS_RECUSAS_DA_GESTAO).sort());
  assert.deepEqual(nomes(/MOTIVOS_DA_CORRECCAO = \[(.*?)\]/.exec(contrato)![1]!), Object.keys(TEXTOS_DOS_MOTIVOS_DA_CORRECCAO));
  assert.deepEqual(nomes(/MOTIVOS_DA_FICHA[^=]*= \[([\s\S]*?)\]/.exec(await fonte("listas.ts"))![1]!), Object.keys(TEXTOS_DAS_PASSAGENS));
  assert.match(contrato, /CAUSA_DA_LOJA = "loja_liberta"/);
  assert.ok("loja_liberta" in TEXTOS_DAS_CAUSAS);
});
