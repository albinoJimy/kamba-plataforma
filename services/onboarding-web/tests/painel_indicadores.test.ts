/**
 * A página «Vendas» (KAM-412), pela superfície HTTP. As contas medem-se contra a base em
 * `db/tests_entrada/test_indicadores.py`.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import { CanalEmMemoria } from "../src/painel/canal.ts";
import { ComercioEmMemoria, ComercioPorHttp, type Resposta } from "../src/painel/comercio.ts";
import {
  duracao, indicadoresLigados, percentagem, type Indicadores, type Janela, type LeitorDosIndicadores,
} from "../src/painel/indicadores.ts";
import { rotasDoPainel } from "../src/painel/rotas.ts";
import { cunharSessao, NOME_DO_COOKIE_DO_PAINEL, novaSessao, RevogacoesEmMemoria } from "../src/painel/sessao.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const VIZINHA = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const DONO = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";
const SEGREDO = new Uint8Array(32).fill(7);
const INICIO = new Date("2026-12-25T09:00:00.000Z");

const JANELA: Janela = {
  dia: "2026-12-24", dias: 30, conversas: 41, conversasDesde: "2026-10-01", consultas: 42, clientesConsulta: 21,
  consultasDesde: "2026-10-01", carrinhos: 13, carrinhosItens: 29, carrinhosEncomendados: 6, carrinhosAbandonados: 2,
  clientesCarrinho: 11, carrinhosDesde: "2026-10-01", pedidosCriados: 9, clientesPedido: 8, pedidosPagos: 3, clientesPago: 2,
  pedidosCancelados: 1, pedidosExpirados: 2, gmvPagoMinor: 1_000_000n, devolvidoMinor: 0n, pedidosDevolvidos: 0, pagoMedianaS: 7_800,
};
const VAZIA = {
  conversas: null, conversasDesde: null, consultas: null, clientesConsulta: null, consultasDesde: null, carrinhos: null,
  carrinhosItens: null, carrinhosEncomendados: null, carrinhosAbandonados: null, clientesCarrinho: null, carrinhosDesde: null,
  pedidosCriados: 0, clientesPedido: 0, pedidosPagos: 0, clientesPago: 0, pedidosCancelados: 0, pedidosExpirados: 0,
  gmvPagoMinor: 0n, devolvidoMinor: 0n, pedidosDevolvidos: 0, pagoMedianaS: null,
};
const VALOR: Indicadores = {
  ate: "2026-12-24", calculadoAt: "2026-12-25T00:20:09.000Z", atrasado: false,
  janelas: [{ ...JANELA, dias: 1 }, { ...JANELA, dias: 7, pedidosCriados: 4, pedidosPagos: 1, pedidosExpirados: 0 }, JANELA],
  procuraDesde: "2026-12-20",
  procura: {
    "7": { termos: [], produtos: [], encontrados: 2 },
    "30": { termos: [{ nome: "arroz", vezes: 9 }], produtos: [{ nome: "Arroz <b>5 kg</b>", vezes: 7 }], encontrados: 40 },
  },
};

class Leitor implements LeitorDosIndicadores {
  resposta: Resposta<Indicadores> = { tipo: "ok", valor: VALOR };
  readonly pedidos: string[] = [];
  async lerIndicadores(tenantId: string): Promise<Resposta<Indicadores>> {
    this.pedidos.push(tenantId);
    return this.resposta;
  }
}

const montar = (indicadores?: LeitorDosIndicadores) =>
  rotasDoPainel({
    indicadores, comercio: new ComercioEmMemoria(), revogacoes: new RevogacoesEmMemoria(), canal: new CanalEmMemoria(),
    casos: { porId: async (id) => (id === DONO ? { tenantId: TENANT, fase: "activo" } : null) },
    anelDaAssinatura: [SEGREDO, null],
    relogio: () => INICIO,
  });
const COOKIE = `${NOME_DO_COOKIE_DO_PAINEL}=${cunharSessao(novaSessao(TENANT, DONO, INICIO), SEGREDO)}`;
const get = (caminho = "/painel/indicadores", cookie = COOKIE) => new Request(`http://127.0.0.1${caminho}`, { headers: { cookie } });

async function pagina(muda: Partial<Indicadores> = {}): Promise<string> {
  const l = new Leitor();
  l.resposta = { tipo: "ok", valor: { ...VALOR, ...muda } };
  const r = await montar(l).fetch(get());
  assert.equal(r.status, 200);
  return await r.text();
}
/** As células de uma linha, sem marcas. */
const linha = (html: string, nome: string): string[] =>
  [...html.split(`<th scope="row">${nome}</th>`)[1]!.split("</tr>")[0]!.matchAll(/<td>(.*?)<\/td>/g)].map((m) => m[1]!.replace(/(<[^>]+>)+/g, " ").trim());

test("a conversão é o primeiro número, em 7 e em 30 dias", async () => {
  const p = await pagina();
  const primeiro = p.indexOf("<strong>");
  assert.ok(primeiro > 0 && primeiro < p.indexOf("<table>"));
  assert.deepEqual([...p.matchAll(/<strong>([^<]+)<\/strong><br>([^<]+)<br><small>([^<]+)</g)].map((m) => m.slice(1, 4)), [
    ["25 %", "Últimos 7 dias", "1 de 4, 2 ainda por pagar"],
    ["33 %", "Últimos 30 dias", "3 de 9, 3 ainda por pagar"],
  ]);
  assert.match(p, /Contas até 24\/12\/2026, inclusive, em dias de Luanda\. Feitas a 25\/12\/2026 às 01:20/);
});

test("cada linha leva o número dela", async () => {
  const p = await pagina();
  for (const [nome, valor] of [
    ["Procuraram um produto", "21"], ["Puseram no carrinho", "11"], ["Encomendaram", "8"], ["Pagaram", "2"],
    ["Encomendas confirmadas", "9"], ["Pagas", "3"], ["Ainda por pagar", "3"], ["Canceladas", "1"],
    ["Expiradas sem pagamento", "2"], ["Valor médio das pagas", "3 333,33 Kz"], ["Tempo até ao pagamento", "2 h 10 min"],
    ["Conversas começadas", "41"], ["Pesquisas", "42"], ["Carrinhos criados", "13"], ["Artigos nos carrinhos", "29"],
    ["Carrinhos abandonados", "25 % 2 de 8"],
  ] as const) assert.equal(linha(p, nome)[1]!.replaceAll("\u00a0", " "), valor, nome);
  assert.deepEqual(linha(p, "18/12 a 24/12"), ["21", "11", "4", "1"]);
  assert.deepEqual(linha(p, "24/12"), ["21", "11", "9", "3"]);
});

test("o valor médio é do que ficou na loja, e o devolvido diz-se à parte (KAM-520)", async () => {
  const com = async (muda: Partial<Janela>): Promise<string[]> => {
    const p = await pagina({ janelas: [{ ...JANELA, dias: 7 }, { ...JANELA, ...muda }] });
    return ["Pagas", "Valor médio das pagas", "Devolvido aos clientes"].map((n) => linha(p, n)[1]!.replaceAll("\u00a0", " "));
  };
  // 10 000 de três pagas: uma parte de 1 000 devolvida; depois, uma de 4 000 por inteiro; por fim, todas.
  assert.deepEqual(await com({ devolvidoMinor: 100_000n }), ["3", "3 000 Kz", "1 000 Kz"]);
  assert.deepEqual(await com({ devolvidoMinor: 400_000n, pedidosDevolvidos: 1 }), ["3", "3 000 Kz", "4 000 Kz"]);
  assert.deepEqual(await com({ devolvidoMinor: 1_000_000n, pedidosDevolvidos: 3 }), ["3", "sem dados", "10 000 Kz"]);
});

test("o que não se sabe diz-se «sem dados», e só o que se sabe é zero", async () => {
  const p = await pagina({
    janelas: [7, 30].map((dias) => ({ ...VAZIA, dia: "2026-12-24", dias })), procuraDesde: null, procura: null,
  });
  assert.match(p, /<strong>sem dados<\/strong><br>Últimos 7 dias<br><small>nenhuma encomenda/);
  for (const nome of [
    "Procuraram um produto", "Puseram no carrinho", "Valor médio das pagas", "Tempo até ao pagamento", "Conversas começadas",
    "Pesquisas", "Carrinhos criados", "Artigos nos carrinhos", "Carrinhos abandonados",
  ]) assert.deepEqual(linha(p, nome), ["sem dados", "sem dados"], nome);
  for (const nome of ["Encomendaram", "Pagas", "Canceladas"]) assert.deepEqual(linha(p, nome), ["0", "0"], nome);
  assert.match(p, /Mais procurados: sem dados/);
});

test("uma fonte que nasceu a meio diz desde quando, e uma volta em falta diz-se", async () => {
  const p = await pagina({ atrasado: true, janelas: [{ ...JANELA, dias: 7 }, { ...JANELA, consultasDesde: "2026-12-18" }] });
  assert.deepEqual(linha(p, "Pesquisas"), ["42", "42 só desde 18/12"]);
  assert.match(p, /As contas de ontem ainda não se fizeram/);
  assert.doesNotMatch(await pagina(), /ainda não se fizeram/);
  assert.match(await pagina({ ate: null, calculadoAt: null, janelas: [], procura: null }), /Ainda não há contas feitas/);
});

test("os mais procurados, com o nome do produto escapado", async () => {
  const p = await pagina();
  assert.match(p, /<li>arroz: 9 vezes<\/li>/);
  assert.match(p, /<li>Arroz &lt;b&gt;5 kg&lt;\/b&gt;: 7 vezes<\/li>/);
  assert.match(p, /Produtos encontrados: 40 vezes/);
  assert.match(p, /Ainda nada chegou a 3 vezes/);
  assert.match(p, /Só desde 20\/12/);
  const falha = await pagina({ procura: { ...VALOR.procura!, "7": null } });
  assert.match(falha, /<h3>Últimos 7 dias<\/h3><p>sem dados<\/p>/);
});

test("a página é a da loja da sessão; desligada não existe, e o COM em baixo dá 503", async () => {
  const l = new Leitor();
  const app = montar(l);
  assert.equal((await app.fetch(get(`/painel/indicadores?tenant=${VIZINHA}`))).status, 200);
  assert.deepEqual(l.pedidos, [TENANT]);
  assert.equal((await app.fetch(get(undefined, ""))).status, 401);
  assert.equal((await montar().fetch(get())).status, 404);
  l.resposta = { tipo: "erro", erro: "UPSTREAM_DOWN" };
  assert.equal((await app.fetch(get())).status, 503);
  assert.deepEqual(l.pedidos, [TENANT, TENANT]);
});

test("o menu só mostra a página com ela ligada", async () => {
  const menu = async () => (await montar().fetch(get("/painel/encomendas"))).text();
  const antes = process.env["KAMBA_INDICADORES"];
  try {
    process.env["KAMBA_INDICADORES"] = "ligada";
    assert.match(await menu(), /href="\/painel\/indicadores">Vendas</);
    process.env["KAMBA_INDICADORES"] = "1";
    assert.doesNotMatch(await menu(), /href="\/painel\/indicadores"/);
  } finally {
    if (antes === undefined) delete process.env["KAMBA_INDICADORES"];
    else process.env["KAMBA_INDICADORES"] = antes;
  }
});

test("a resposta do COM lê-se com o dinheiro em inteiro, e uma sem forma é uma falha", async () => {
  let corpo: unknown = { ...VALOR, janelas: VALOR.janelas.map((j) => ({ ...j, gmvPagoMinor: String(j.gmvPagoMinor), devolvidoMinor: String(j.devolvidoMinor) })) };
  const com = new ComercioPorHttp("http://com", "cred", async (url) => {
    assert.equal(String(url), "http://com/internal/sales-indicators");
    return new Response(JSON.stringify({ tipo: "ok", valor: corpo }));
  });
  const dono = { id: DONO, traceId: "t" };
  assert.deepEqual(await com.lerIndicadores(TENANT, dono), { tipo: "ok", valor: VALOR });
  for (const j of [{}, { ...JANELA, gmvPagoMinor: "1", devolvidoMinor: undefined }]) {
    corpo = { ...VALOR, janelas: [j] };
    assert.equal((await com.lerIndicadores(TENANT, dono)).tipo, "erro");
  }
});

test("as percentagens e as durações nos extremos", () => {
  assert.deepEqual([percentagem(0, 0), percentagem(0, 9), percentagem(1, 1000), percentagem(999, 1000), percentagem(9, 9)],
    ["sem dados", "0 %", "1 %", "99 %", "100 %"]);
  assert.deepEqual([0, 59, 60, 3_600, 7_800, 86_400, 273_600].map(duracao),
    ["menos de 1 min", "menos de 1 min", "1 min", "1 h", "2 h 10 min", "1 dia", "3 dias 4 h"]);
  assert.deepEqual([undefined, "1", "ligada"].map((v) => indicadoresLigados({ KAMBA_INDICADORES: v })), [false, false, true]);
});
