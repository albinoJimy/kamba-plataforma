/**
 * A página «Pontos de levantamento» do painel (KAM-397), pela superfície HTTP.
 *
 * As barreiras do `POST` são as da `lista_da_loja.ts`, e medem-se no `painel_zonas.test.ts`.
 * Aqui fica o que é dos pontos: o horário, os textos e o desenho.
 */

import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import vm from "node:vm";

import { CanalEmMemoria } from "../src/painel/canal.ts";
import { ComercioEmMemoria, ComercioPorHttp, type Actor, type Resposta } from "../src/painel/comercio.ts";
import { MetricasDoPainel } from "../src/painel/metricas.ts";
import { paginaDaEncomenda } from "../src/painel/pagina.ts";
import {
  CORPO_MAXIMO_DO_PONTO,
  feriadosPorMarcar,
  GUIAO_DOS_PONTOS,
  lerMarcacao,
  lerPonto,
  LIMITES,
  LIMITES_DOS_DIAS,
  type GravacaoDePonto,
  type MarcacaoDeDias,
  type Ponto,
  type PontosDoPainel,
} from "../src/painel/pontos.ts";
import { rotasDoPainel } from "../src/painel/rotas.ts";
import type { Zona, ZonasDoPainel } from "../src/painel/zonas.ts";
import { NOME_DO_COOKIE_DO_PAINEL, RevogacoesEmMemoria, cunharSessao, novaSessao } from "../src/painel/sessao.ts";

const TENANT_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const CASO_A = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";
const SEGREDO = new Uint8Array(32).fill(7);
const INICIO = new Date("2026-12-24T09:00:00.000Z");
const PONTO: Ponto = {
  id: "11111111-1111-4111-8111-111111111111", nome: "Maianga", endereco: "Rua da Samba, 12", contactoPublico: "+244999000397",
  horario: ["08:00-12:30,14:00-18:00", "", "", "", "", "20:00-24:00", ""], diasMarcados: [], preparacaoMin: 45, activo: true, versao: 3,
};

/** O COM de duplo: a resposta que se lhe puser, e o que lhe pediram. */
class Duplo implements PontosDoPainel {
  readonly gravados: GravacaoDePonto[] = [];
  pontos: Ponto[] = [PONTO];
  resposta: Resposta<Ponto> = { tipo: "ok", valor: PONTO };

  async listarPontos(tenantId: string): Promise<Resposta<readonly Ponto[]>> {
    assert.equal(tenantId, TENANT_A);
    return { tipo: "ok", valor: this.pontos };
  }

  async gravarPonto(_t: string, _a: Actor, ponto: GravacaoDePonto): Promise<Resposta<Ponto>> {
    this.gravados.push(ponto);
    return this.resposta;
  }

  readonly marcados: MarcacaoDeDias[] = [];
  async marcarDias(tenantId: string, _a: Actor, marcacao: MarcacaoDeDias): Promise<Resposta<readonly Ponto[]>> {
    assert.equal(tenantId, TENANT_A);
    this.marcados.push(marcacao);
    return this.resposta.tipo === "erro" ? this.resposta : { tipo: this.resposta.tipo, valor: [this.resposta.valor] };
  }
}

function montar(pontos: PontosDoPainel | undefined, zonas?: ZonasDoPainel, entregaEmCasa = zonas !== undefined) {
  return rotasDoPainel({
    comercio: new ComercioEmMemoria(),
    pontos,
    zonas,
    entregaEmCasa,
    canal: new CanalEmMemoria(),
    revogacoes: new RevogacoesEmMemoria(),
    metricas: new MetricasDoPainel(),
    casos: { porId: async (id) => (id === CASO_A ? { tenantId: TENANT_A, fase: "activo" } : null) },
    anelDaAssinatura: [SEGREDO, null],
    relogio: () => INICIO,
  });
}

const COOKIE = `${NOME_DO_COOKIE_DO_PAINEL}=${cunharSessao(novaSessao(TENANT_A, CASO_A, INICIO), SEGREDO)}`;
const FECHADO = ["", "", "", ""];
const CORPO = {
  id: null, versao: 0, nome: "Talatona", endereco: "Via S8, junto ao BFA", contacto: "",
  horario: [["08:00", "12:30", "14:00", "18:00"], ...Array.from({ length: 6 }, () => FECHADO)],
  preparacao_min: "45", activo: true,
};

let n = 0;
const post = (corpo: unknown, caminho = "/painel/pontos") =>
  new Request(`http://127.0.0.1${caminho}`, {
    method: "POST",
    headers: { "content-type": "application/json", cookie: COOKIE, "idempotency-key": `chave-do-ponto-${(n += 1)}-0000` },
    body: JSON.stringify(corpo),
  });
const get = () => new Request("http://127.0.0.1/painel/pontos", { headers: { cookie: COOKIE } });

test("a página mostra os pontos com o horário nas horas de cada dia, e um vazio para acrescentar", async () => {
  const d = new Duplo();
  d.pontos.push({ ...PONTO, id: TENANT_A, nome: "<b>x", activo: false });
  const corpo = await (await montar(d).fetch(get())).text();
  assert.match(corpo, new RegExp(`data-id="${PONTO.id}" data-versao="3"`));
  assert.match(corpo, /Segunda, abre" value="08:00"> às <input type="time" aria-label="Segunda, fecha" value="12:30"/);
  assert.match(corpo, /Segunda, volta a fechar" value="18:00"/);
  assert.match(corpo, /Sábado, fecha" value="00:00"/, "um campo de hora não sabe mostrar 24:00");
  assert.match(corpo, /name="preparacao_min"[^>]* value="45"/);
  assert.match(corpo, /&lt;b&gt;x \(desligado\)/);
  assert.match(corpo, /1 de 10 pontos activos/);
  assert.match(corpo, /data-id="" data-versao="0"/);
  assert.doesNotMatch(corpo, /<b>x/);
});

test("sem pontos activos a página avisa que o Assistente não sabe onde se levanta", async () => {
  const d = new Duplo();
  d.pontos = [];
  assert.match(await (await montar(d).fetch(get())).text(), /pode deixar de registar encomendas/);
});

test("gravar leva o horário na forma do COM, e o que a página mostra volta igual", async () => {
  const d = new Duplo();
  assert.equal((await montar(d).fetch(post(CORPO))).status, 200);
  assert.deepEqual(d.gravados, [{
    id: null, versao: 0, nome: "Talatona", endereco: "Via S8, junto ao BFA", contactoPublico: null,
    horario: ["08:00-12:30,14:00-18:00", "", "", "", "", "", ""], preparacaoMin: 45, activo: true,
  }]);
});

for (const [caso, dia, esperado] of [
  ["um período", ["08:00", "18:00", "", ""], "08:00-18:00"],
  ["só o segundo par preenchido", ["", "", "14:00", "18:00"], "14:00-18:00"],
  ["fechar à meia-noite", ["20:00", "00:00", "", ""], "20:00-24:00"],
  ["dia e noite", ["00:00", "00:00", "", ""], "00:00-24:00"],
  ["falta a hora de fechar", ["08:00", "", "", ""], "horario"],
  ["fecha antes de abrir", ["18:00", "08:00", "", ""], "horario"],
  ["os períodos cruzam-se", ["08:00", "14:00", "13:00", "18:00"], "horario"],
  ["hora que não existe", ["08:00", "25:00", "", ""], "horario"],
  ["horas a menos", ["08:00", "18:00"], "horario"],
  ["semana toda fechada", FECHADO, "horario"],
] as readonly [string, string[], string][]) {
  test(`o horário de um dia, ${caso}`, () => {
    const lido = lerPonto({ ...CORPO, horario: [dia, ...Array.from({ length: 6 }, () => FECHADO)] });
    assert.equal(typeof lido === "string" ? lido : lido.horario[0], esperado);
  });
}

test("cada recusa tem um texto que o dono entende", async () => {
  const d = new Duplo();
  const app = montar(d);
  for (const [corpo, texto] of [
    [{ ...CORPO, horario: [] }, /Confirme o horário/],
    [{ ...CORPO, preparacao_min: "1,5" }, /minutos inteiros/],
    [{ ...CORPO, preparacao_min: "2881" }, /minutos inteiros/],
    [{ ...CORPO, contacto: null }, /Confirme os campos/],
    [{ ...CORPO, activo: 1 }, /Confirme os campos/],
  ] as const) {
    const r = await app.fetch(post(corpo));
    assert.equal(r.status, 400);
    assert.match(((await r.json()) as { texto: string }).texto, texto);
  }
  assert.deepEqual(d.gravados, []);
  d.resposta = { tipo: "erro", erro: "LIMIT_EXCEEDED" };
  const cheia = await app.fetch(post(CORPO));
  assert.equal(cheia.status, 429);
  assert.match(((await cheia.json()) as { texto: string }).texto, /já tem 10 pontos/);
});

const DIAS = "/painel/pontos/dias";
const FECHAR = { pontos: [PONTO.id], de: "2026-12-25", ate: "2026-12-25", accao: "fechado", horas: FECHADO };

test("KAM-474: a página mostra os dias marcados, as encomendas por levantar e os feriados que faltam", async () => {
  const d = new Duplo();
  d.pontos = [
    { ...PONTO, porLevantar: 3, diasMarcados: ["2026-12-24/2026-12-24=08:00-12:00,14:00-24:00", "2026-12-25/2027-01-02="] },
    { ...PONTO, id: TENANT_A, nome: "Zango", porLevantar: 1 },
    { ...PONTO, id: CASO_A, nome: "Velho", activo: false, porLevantar: 0 },
  ];
  const corpo = await (await montar(d).fetch(get())).text();
  assert.match(corpo, /24 de Dezembro de 2026: 08:00 às 12:00 e 14:00 às 24:00 <button type="submit">Retirar/);
  assert.match(corpo, /De 25 de Dezembro de 2026 a 2 de Janeiro de 2027: fechado <button/);
  assert.match(corpo, /name="de" value="2026-12-25"><input type="hidden" name="ate" value="2027-01-02"/);
  assert.match(corpo, /Há 3 encomendas por levantar/);
  assert.match(corpo, /Há 1 encomenda por levantar/);
  assert.match(corpo, /Não há encomendas por levantar/);
  // Fechar todos conta também as dos outros: o aviso deles está noutro cartão, recolhido.
  assert.match(corpo, /Em todos os pontos activos \(encomendas por levantar em todos: 4\)/);
  assert.match(corpo, /A lista pode não estar completa/);
  // «Todos» são os activos: o desligado não se marca às escondidas.
  assert.ok(corpo.includes(`data-todos="[&quot;${PONTO.id}&quot;,&quot;${TENANT_A}&quot;]"`));
  assert.match(corpo, /class="feriado" data-dia="2027-02-04">4 de Fevereiro de 2027</);
});

test("KAM-474: só se sugerem feriados por vir que ainda não estão marcados", () => {
  assert.deepEqual(feriadosPorMarcar([], INICIO), ["2026-12-25", "2027-01-01", "2027-02-04"]);
  assert.deepEqual(feriadosPorMarcar(["2026-12-20/2027-01-05="], INICIO), ["2027-02-04", "2027-03-08", "2027-03-23"]);
  // 23h30 em UTC do Natal já é dia 26 em Luanda.
  assert.equal(feriadosPorMarcar([], new Date("2026-12-25T23:30:00Z"))[0], "2027-01-01");
});

test("KAM-474: gravar os dias leva a forma do COM, e ver a página não marca nada", async () => {
  const d = new Duplo();
  const app = montar(d);
  await app.fetch(get());
  assert.deepEqual(d.marcados, []);
  assert.equal((await app.fetch(post(FECHAR, DIAS))).status, 200);
  await app.fetch(post({ ...FECHAR, pontos: [PONTO.id, CASO_A], accao: "outras", horas: ["08:00", "12:00", "", ""] }, DIAS));
  await app.fetch(post({ ...FECHAR, de: "2026-12-20", accao: "normal" }, DIAS));
  const dia = { de: "2026-12-25", ate: "2026-12-25" };
  assert.deepEqual(d.marcados, [
    { pontos: [PONTO.id], ...dia, horas: "" },
    { pontos: [PONTO.id, CASO_A], ...dia, horas: "08:00-12:00" },
    { pontos: [PONTO.id], ...dia, de: "2026-12-20", horas: null },
  ]);
});

for (const [caso, campos, esperado] of [
  ["um dia que já passou", { de: "2026-12-23" }, "datas"],
  ["ao contrário", { de: "2026-12-26" }, "datas"],
  ["mais de 60 dias", { ate: "2027-02-23" }, "datas"],
  ["sem data", { de: "", ate: "" }, "datas"],
  ["um período já acabado não se retira", { de: "2026-12-20", ate: "2026-12-23", accao: "normal" }, "datas"],
  ["outras horas em branco", { accao: "outras" }, "horas"],
  ["um par a meio", { accao: "outras", horas: ["08:00", "", "", ""] }, "horas"],
  ["uma acção que não há", { accao: "x" }, "campos"],
  ["nenhum ponto", { pontos: [] }, "campos"],
] as const) {
  test(`KAM-474: a marcação recusa, ${caso}`, () => {
    assert.equal(lerMarcacao({ ...FECHAR, ...campos }, INICIO), esperado);
  });
}

test("KAM-474: a recusa diz o campo, e os limites são os do COM", async () => {
  const d = new Duplo();
  const app = montar(d);
  const texto = async (corpo: unknown) => ((await (await app.fetch(post(corpo, DIAS))).json()) as { texto: string }).texto;
  assert.match(await texto({ ...FECHAR, de: "2026-12-01" }), /Confirme as datas/);
  assert.match(await texto({ ...FECHAR, accao: "outras" }), /Confirme as horas/);
  assert.deepEqual(d.marcados, []);
  d.resposta = { tipo: "erro", erro: "LIMIT_EXCEEDED" };
  assert.match(await texto(FECHAR), /até 40 períodos/);
  const doCom = async (f: string) => readFile(new URL(`../../com/src/levantamento/${f}`, import.meta.url), "utf8");
  assert.ok((await doCom("horario.ts")).includes(`DIAS_DE_UM_PERIODO = ${LIMITES_DOS_DIAS.dias};`));
  assert.ok((await doCom("pontos.ts")).includes(`PERIODOS_POR_PONTO = ${LIMITES_DOS_DIAS.periodos};`));
});

test("com a flag desligada as três rotas dão 404, e o menu não mostra a página", async () => {
  const semFlag = montar(undefined);
  assert.deepEqual([(await semFlag.fetch(get())).status, (await semFlag.fetch(post(CORPO))).status], [404, 404]);
  assert.equal((await semFlag.fetch(post(FECHAR, DIAS))).status, 404);
  const antes = process.env["COM_PONTOS_DE_LEVANTAMENTO"];
  const app = montar(new Duplo());
  const menu = async () => (await (await app.fetch(get())).text()).includes('<a href="/painel/pontos">');
  try {
    delete process.env["COM_PONTOS_DE_LEVANTAMENTO"];
    assert.equal(await menu(), false);
    process.env["COM_PONTOS_DE_LEVANTAMENTO"] = "1";
    assert.equal(await menu(), true);
  } finally {
    if (antes === undefined) delete process.env["COM_PONTOS_DE_LEVANTAMENTO"];
    else process.env["COM_PONTOS_DE_LEVANTAMENTO"] = antes;
  }
});

test("um COM anterior ao KAM-474 não conta as encomendas, e a página cala-se em vez de dizer que não há", async () => {
  const com = new ComercioPorHttp("http://com:3002", "x", async () => Response.json({ tipo: "ok", valor: { pontos: [PONTO] } }));
  assert.deepEqual(await com.listarPontos(TENANT_A, { id: CASO_A, traceId: "t" }), { tipo: "ok", valor: [PONTO] });
  const d = new Duplo();
  d.pontos = [PONTO];
  assert.doesNotMatch(await (await montar(d).fetch(get())).text(), /encomendas por levantar/);
});

test("o cliente do COM pede todos, e grava com os nomes da API", async () => {
  const vistos: Record<string, unknown>[] = [];
  let resposta: unknown = { tipo: "ok", valor: { pontos: [PONTO], porLevantar: { [PONTO.id]: 2 } } };
  const com = new ComercioPorHttp("http://com:3002", "x", async (url, init) => {
    vistos.push({ url, ...JSON.parse(String(init.body)) });
    return Response.json(resposta);
  });
  const a = { id: CASO_A, traceId: "t" };
  assert.deepEqual(await com.listarPontos(TENANT_A, a), { tipo: "ok", valor: [{ ...PONTO, porLevantar: 2 }] });
  resposta = { tipo: "ok", valor: { pontos: [PONTO] } };
  const marcacao = { pontos: [PONTO.id], de: "2026-12-25", ate: "2026-12-25", horas: null };
  assert.deepEqual(await com.marcarDias(TENANT_A, a, marcacao), { tipo: "ok", valor: [PONTO] });
  const { url, horas } = vistos.pop() ?? {};
  assert.deepEqual([url, horas], ["http://com:3002/internal/mark-pickup-days", null]);
  resposta = { tipo: "conflito", valor: PONTO };
  assert.deepEqual(await com.gravarPonto(TENANT_A, a, PONTO), { tipo: "conflito", valor: PONTO });
  assert.deepEqual([vistos[0]?.["url"], vistos[0]?.["todos"]], ["http://com:3002/internal/pickup-points", true]);
  assert.deepEqual(
    [vistos[1]?.["url"], vistos[1]?.["contacto_publico"], vistos[1]?.["preparacao_min"], vistos[1]?.["horario"]],
    ["http://com:3002/internal/save-pickup-point", "+244999000397", 45, PONTO.horario],
  );
});

test("a página da encomenda diz ao dono onde o cliente a levanta", () => {
  const e = {
    orderId: PONTO.id, numeroPublico: "K7H3Q1", estado: "criada", totalMinor: 1n, currency: "AOA",
    criadoAt: INICIO.toISOString(), contactId: CASO_A,
  } as const;
  assert.match(paginaDaEncomenda("n", { ...e, levantamentoPonto: "Maianga" }), /Levantar em: Maianga/);
  assert.doesNotMatch(paginaDaEncomenda("n", e), /Levantar em/);
});

test("os limites são os do COM, e um ponto com tudo no máximo cabe no corpo", async () => {
  const doCom = await readFile(new URL("../../com/src/levantamento/pontos.ts", import.meta.url), "utf8");
  const { nome, endereco, activos } = LIMITES;
  assert.ok(doCom.includes(`LIMITES_DO_PONTO = { nome: ${nome}, endereco: ${endereco}, activos: ${activos}, preparacaoMin: 2_880 }`));
  const cheio = { ...CORPO, nome: "ã".repeat(nome), endereco: "ã".repeat(endereco), horario: Array(7).fill(CORPO.horario[0]) };
  assert.ok(Buffer.byteLength(JSON.stringify(cheio)) < CORPO_MAXIMO_DO_PONTO);
});

test("o guião compila", () => {
  assert.doesNotThrow(() => new vm.Script(GUIAO_DOS_PONTOS));
});

test("KAM-615: sem um ponto activo nem por onde entregar, o dono lê que a loja não regista pedidos, e onde se resolve", async () => {
  const EM_BAIXO: Resposta<never> = { tipo: "erro", erro: "UPSTREAM_DOWN" };
  const cai = () => Promise.reject(new Error("em baixo"));
  const comZonas = (listarZonas: ZonasDoPainel["listarZonas"]): ZonasDoPainel => ({ listarZonas, gravarZona: async () => EM_BAIXO });
  const zona = (activa: boolean) => comZonas(async () => ({ tipo: "ok", valor: [{ activa } as Zona] }));
  const pagina = async (pontos: Ponto[] | Duplo["listarPontos"] | null, zonas?: ZonasDoPainel, entregaEmCasa?: boolean, caminho = "/painel/canal") => {
    const com = new Duplo();
    if (Array.isArray(pontos)) com.pontos = pontos;
    else if (pontos !== null) com.listarPontos = pontos;
    const pedido = new Request(`http://127.0.0.1${caminho}`, { headers: { cookie: COOKIE } });
    const r = await montar(pontos === null ? undefined : com, zonas, entregaEmCasa).request(pedido);
    assert.equal(r.status, 200);
    return r.text();
  };
  const faixa = /data-vender="sem_ponto"/;
  const desligado = { ...PONTO, activo: false };
  for (const caminho of ["/painel/canal", "/painel/encomendas"]) {
    assert.match(await pagina([], undefined, undefined, caminho), faixa, caminho);
  }
  const soPontos = /data-vender="sem_ponto">[^\n]*Escreva um <a href="\/painel\/pontos">ponto de levantamento<\/a>\.<\/p>/;
  assert.match(await pagina([desligado]), soPontos);
  assert.match(await pagina([], zona(true), false), soPontos, "sem a entrega em casa, uma zona não vende");
  assert.match(await pagina([], zona(false)), /ou uma <a href="\/painel\/zonas">zona de entrega<\/a>\./);
  assert.doesNotMatch(await pagina([desligado, PONTO], zona(false)), faixa, "há onde levantar");
  assert.doesNotMatch(await pagina([], zona(true)), faixa, "a loja que só entrega vende");
  assert.doesNotMatch(await pagina(null, zona(false)), faixa, "sem os pontos ligados a encomenda não os pede");
  for (const falha of [async () => EM_BAIXO, cai]) {
    assert.doesNotMatch(await pagina(falha), faixa, "sem ler os pontos não se sabe");
    assert.doesNotMatch(await pagina([], comZonas(falha)), faixa, "sem ler as zonas também não");
  }
});
