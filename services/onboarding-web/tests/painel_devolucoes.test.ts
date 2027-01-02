/**
 * A página «Devoluções» do painel (KAM-404), pela superfície HTTP.
 */

import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import vm from "node:vm";

import { CanalEmMemoria } from "../src/painel/canal.ts";
import { ComercioEmMemoria, ComercioPorHttp, type Actor, type Resposta } from "../src/painel/comercio.ts";
import {
  CORPO_MAXIMO_DA_ACCAO,
  EXTRACTO_MAXIMO,
  GUIAO_DAS_DEVOLUCOES,
  MODELO_DO_EXTRACTO,
  TEXTOS_DA_ENTRADA,
  TEXTOS_DA_FALHA,
  TEXTOS_DAS_RECUSAS,
  TEXTOS_DO_EXTRACTO,
  type Caso,
  type DevolucoesDoPainel,
  type Entrada,
  type Feito,
  type NaoRecebida,
  type ResultadoDoExtracto,
} from "../src/painel/devolucoes.ts";
import { MetricasDoPainel } from "../src/painel/metricas.ts";
import { rotasDoPainel } from "../src/painel/rotas.ts";
import { NOME_DO_COOKIE_DO_PAINEL, RevogacoesEmMemoria, cunharSessao, novaSessao } from "../src/painel/sessao.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const DONO = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";
const SEGREDO = new Uint8Array(32).fill(7);
const INICIO = new Date("2026-12-24T09:00:00.000Z");
const CASO: Caso = {
  id: "11111111-1111-4111-8111-111111111111", numeroPublico: "ABCDEFGH", motivo: "pagamento_duplicado",
  valorMinor: 1_250_000n, desfecho: null, provaRef: null, criadoAt: "2026-12-20T09:00:00.000Z",
  prazoAt: "2026-12-23T09:00:00.000Z", atrasado: true, podeCredito: true, falha: null, repetido: null,
};
const ENTRADA: Entrada = {
  id: "22222222-2222-4222-8222-222222222222", data: "2026-12-24", valorMinor: 500_000n, referencia: "TRF1",
  estado: "por_associar", numeroPublico: null, caso: null, versao: 4,
};

const NAO_RECEBIDA: NaoRecebida = { orderId: "33333333-3333-4333-8333-333333333333", numeroPublico: "ABCD2345", valorMinor: 750_000n };

/** O COM de duplo: as respostas que se lhe puserem, e o que lhe pediram. */
class Duplo implements DevolucoesDoPainel {
  readonly pedidos: unknown[] = [];
  casos: Caso[] = [CASO];
  naoRecebidas: NaoRecebida[] = [];
  entradas: Entrada[] = [ENTRADA];
  porAssociar = 1;
  feito: Resposta<Feito> = { tipo: "ok", valor: { feito: true } };
  extracto: Resposta<ResultadoDoExtracto> = {
    tipo: "ok", valor: { aceite: true, novas: 1, repetidas: 0, associadas: 0, recusadas: [] },
  };
  emBaixo = false;

  async #listar<T>(tenantId: string, valor: T): Promise<Resposta<T>> {
    assert.equal(tenantId, TENANT);
    return this.emBaixo ? { tipo: "erro", erro: "UPSTREAM_DOWN" } : { tipo: "ok", valor };
  }
  listarCasos(tenantId: string) {
    return this.#listar(tenantId, { naoRecebidas: this.naoRecebidas, casos: this.casos, prazoDias: 3 });
  }
  listarEntradas(tenantId: string) {
    return this.#listar(tenantId, { entradas: this.entradas, porAssociar: this.porAssociar });
  }
  async resolverCaso(tenantId: string, a: Actor, x: unknown) {
    this.pedidos.push([tenantId, a.id, x]);
    return this.feito;
  }
  devolverTudo(tenantId: string, a: Actor, x: string) {
    return this.resolverCaso(tenantId, a, x);
  }
  async associarEntrada(tenantId: string, a: Actor, x: unknown) {
    this.pedidos.push([tenantId, a.id, x]);
    return this.feito;
  }
  async carregarExtracto(tenantId: string, a: Actor, x: unknown) {
    this.pedidos.push([tenantId, a.id, x]);
    return this.extracto;
  }
}

function montar(devolucoes: DevolucoesDoPainel | undefined) {
  const metricas = new MetricasDoPainel();
  const revogacoes = new RevogacoesEmMemoria();
  const app = rotasDoPainel({
    comercio: new ComercioEmMemoria(),
    devolucoes,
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
const URL_DA_PAGINA = "http://127.0.0.1/painel/devolucoes";

let n = 0;
function post(corpo: unknown, extra: Record<string, string> = {}): Request {
  n += 1;
  return new Request(URL_DA_PAGINA, {
    method: "POST",
    headers: { "content-type": "application/json", cookie: COOKIE, "idempotency-key": `chave-da-devolucao-${n}-0000`, ...extra },
    body: JSON.stringify(corpo),
  });
}
function ficheiro(corpo: string | Uint8Array, extra: Record<string, string> = {}): Request {
  return new Request(`${URL_DA_PAGINA}/extracto`, {
    method: "POST", headers: { "content-type": "text/csv; charset=utf-8", cookie: COOKIE, ...extra }, body: corpo as Uint8Array<ArrayBuffer> | string,
  });
}
const get = (caminho = "", cookie = COOKIE) => new Request(`${URL_DA_PAGINA}${caminho}`, { headers: { cookie } });
const textoDe = async (r: Response) => ((await r.json()) as { texto: string }).texto;

const RESOLVER = { accao: "resolver", caso: CASO.id, desfecho: "reembolsado", prova: "trf9" };
const ASSOCIAR = { accao: "associar", entrada: ENTRADA.id, versao: "4", destino: "excedente", numero: "abcdefgh" };

test("a página mostra o que está por resolver, o lembrete do prazo e as entradas por associar", async () => {
  const d = new Duplo();
  d.casos.push(
    { ...CASO, atrasado: false, podeCredito: false, motivo: "disputa", repetido: "por_resolver", falha: { motivo: "conta_errada", em: CASO.criadoAt } },
    { ...CASO, atrasado: false, desfecho: "reembolsado", provaRef: "<b>TRF9" },
    { ...CASO, atrasado: false, repetido: "tratado" },
  );
  d.entradas.push(
    { ...ENTRADA, estado: "fora", referencia: "" },
    { ...ENTRADA, estado: "excedente", caso: "por_abrir" },
  );
  d.porAssociar = 900;
  const r = await montar(d).app.fetch(get());
  assert.equal(r.status, 200);
  const corpo = await r.text();
  assert.match(corpo, /Há 1 devolução que passou do prazo de 3 dias/);
  assert.match(corpo, /Passou do prazo da loja \(23\/12\/2026\)/);
  assert.match(corpo, /12 500 Kz, encomenda ABCDEFGH/);
  assert.match(corpo, /A última tentativa, a 20\/12\/2026, falhou: a conta do cliente está errada/);
  assert.match(corpo, /para não devolver em dobro/);
  assert.match(corpo, /Resolvidas \(1\)/);
  assert.match(corpo, /Devolvido\. Referência: &lt;b&gt;TRF9/);
  assert.match(corpo, new RegExp(`data-entrada="${ENTRADA.id}" data-versao="4"`));
  assert.match(corpo, /Mostram-se as 1 mais recentes de 900/);
  assert.match(corpo, /sem referência/);
  assert.match(corpo, /já tratou uma devolução deste valor/);
  assert.match(corpo, /A devolução está a ser registada/);
  // «Dinheiro a mais» diz quanto se devolve, e qual é o botão de quem pagou a encomenda.
  assert.match(corpo, /Os 5 000 Kz são todos para devolver\?.*só a diferença/);
  // O crédito e o engano só aparecem no excedente: dois dos três casos por resolver.
  assert.equal(corpo.match(/Guardar como crédito<\/button>/g)?.length, 2);
  assert.equal(corpo.match(/Não há nada a devolver<\/button>/g)?.length, 2);
  assert.doesNotMatch(corpo, /<b>TRF9/);
});

test("sem nada por tratar a página di-lo", async () => {
  const d = new Duplo();
  d.casos = [];
  d.entradas = [];
  d.porAssociar = 0;
  const corpo = await (await montar(d).app.fetch(get())).text();
  assert.match(corpo, /Não há devoluções por resolver/);
  assert.match(corpo, /Não há transferências por associar/);
  assert.doesNotMatch(corpo, /class="aviso"/);
});

test("cada acção leva ao COM só o que é dela, e o mesmo toque decide uma vez", async () => {
  const d = new Duplo();
  const { app } = montar(d);
  const chave = { "idempotency-key": "chave-da-devolucao-repetida" };
  assert.equal((await app.fetch(post(RESOLVER, chave))).status, 200);
  const repetida = await app.fetch(post(RESOLVER, chave));
  assert.deepEqual([repetida.status, repetida.headers.get("idempotent-replayed")], [200, "true"]);
  assert.equal((await app.fetch(post({ ...RESOLVER, desfecho: "credito" }, chave))).status, 422);
  // A prova que ficou escrita não vai com o crédito, nem o motivo com a devolução feita.
  await app.fetch(post({ ...RESOLVER, desfecho: "credito", falha: "outro" }));
  await app.fetch(post({ ...RESOLVER, desfecho: "falhou", falha: "outro" }));
  await app.fetch(post(ASSOCIAR));
  await app.fetch(post({ ...ASSOCIAR, destino: "fora" }));
  await app.fetch(post({ ...ASSOCIAR, destino: "excedente:mesmo" }));
  await app.fetch(post({ ...ASSOCIAR, destino: "pagamento:outro" }));
  await app.fetch(post({ accao: "escrever", data: "24/12/2026", valor_kz: "10", referencia: "" }));
  await app.fetch(post({ accao: "escrever", data: "24/12/2026", valor_kz: "10", referencia: "", outra: "sim" }));
  const casoId = CASO.id;
  const entradaId = ENTRADA.id;
  assert.deepEqual(d.pedidos, [
    { casoId, desfecho: "reembolsado", motivoDaFalha: null, provaRef: "TRF9" },
    { casoId, desfecho: "credito", motivoDaFalha: null, provaRef: null },
    { casoId, desfecho: "falhou", motivoDaFalha: "outro", provaRef: null },
    { entradaId, versao: 4, destino: "excedente", numeroPublico: "ABCDEFGH", mesmoDinheiro: null },
    { entradaId, versao: 4, destino: "fora", numeroPublico: null, mesmoDinheiro: null },
    { entradaId, versao: 4, destino: "excedente", numeroPublico: "ABCDEFGH", mesmoDinheiro: true },
    { entradaId, versao: 4, destino: "pagamento", numeroPublico: "ABCDEFGH", mesmoDinheiro: false },
    { data: "24/12/2026", valorKz: "10", referencia: "", outra: false },
    { data: "24/12/2026", valorKz: "10", referencia: "", outra: true },
  ].map((x) => [TENANT, DONO, x]));
});

test("KAM-676: quem diz que não recebeu aparece primeiro, e um toque devolve tudo", async () => {
  const d = new Duplo();
  const { app } = montar(d);
  assert.doesNotMatch(await (await app.fetch(get())).text(), /dizem que não receberam/);
  d.naoRecebidas = [NAO_RECEBIDA];
  const html = await (await app.fetch(get())).text();
  assert.match(html, /Clientes que dizem que não receberam<\/h2>[\s\S]*7 500 Kz, encomenda ABCD2345[\s\S]*Por resolver<\/h2>/);
  assert.equal((await app.fetch(post({ accao: "devolver", encomenda: NAO_RECEBIDA.orderId }))).status, 200);
  assert.deepEqual(d.pedidos, [[TENANT, DONO, NAO_RECEBIDA.orderId]]);
  d.feito = { tipo: "ok", valor: { feito: false, motivo: "nao_se_queixou" } };
  assert.match(await textoDe(await app.fetch(post({ accao: "devolver", encomenda: NAO_RECEBIDA.orderId }))), /já disse que recebeu/);
});

test("cada recusa tem um texto, e o mesmo pedido pode repetir-se", async () => {
  const d = new Duplo();
  const { app, metricas } = montar(d);
  const chave = { "idempotency-key": "chave-da-devolucao-recusada" };
  d.feito = { tipo: "ok", valor: { feito: false, motivo: "caso_ja_resolvido" } };
  const conflito = await app.fetch(post(RESOLVER, chave));
  assert.equal(conflito.status, 409);
  assert.equal(await textoDe(conflito), TEXTOS_DAS_RECUSAS["caso_ja_resolvido"]);
  d.feito = { tipo: "erro", erro: "VALIDATION_ERROR" };
  assert.match(await textoDe(await app.fetch(post(RESOLVER, chave))), /número da transferência/);
  assert.match(await textoDe(await app.fetch(post(ASSOCIAR))), /número da encomenda/);
  d.feito = { tipo: "erro", erro: "UPSTREAM_DOWN" };
  assert.equal((await app.fetch(post(RESOLVER, chave))).status, 503);
  assert.equal(metricas.valor("devolucao_gravar", "conflito"), 1);
  d.feito = { tipo: "ok", valor: { feito: true } };
  assert.equal((await app.fetch(post(RESOLVER, chave))).status, 200);
});

test("o que só o dono sabe pergunta-se com botões, e juntar-se a uma devolução diz-se", async () => {
  const d = new Duplo();
  const { app } = montar(d);
  const ler = async (corpo: unknown) => {
    const r = await app.fetch(post(corpo));
    const j = (await r.json()) as { texto?: string; escolhas?: { nome: string; valor: string }[] };
    return [r.status, j.texto, j.escolhas?.map((e) => `${e.nome}=${e.valor}`)];
  };
  d.feito = { tipo: "ok", valor: { feito: false, motivo: "caso_ja_decidido" } };
  for (const destino of ["excedente", "pagamento"]) {
    assert.deepEqual(await ler({ ...ASSOCIAR, destino }), [
      409, TEXTOS_DAS_RECUSAS["caso_ja_decidido"], [`destino=${destino}:mesmo`, `destino=${destino}:outro`],
    ]);
  }
  d.feito = { tipo: "ok", valor: { feito: true, juntou: true } };
  assert.match(String((await ler(ASSOCIAR))[1]), /não se abriu outra/);
  d.feito = { tipo: "ok", valor: { feito: true, juntou: false } };
  assert.deepEqual(await ler(ASSOCIAR), [200, undefined, undefined]);

  d.extracto = { tipo: "ok", valor: { aceite: true, novas: 0, repetidas: 1, associadas: 0, recusadas: [] } };
  const [estado, texto, escolhas] = await ler({ accao: "escrever", data: "24/12/2026", valor_kz: "10", referencia: "" });
  assert.deepEqual([estado, escolhas], [409, ["outra=sim"]]);
  assert.match(String(texto), /Já cá está uma transferência igual/);
  // Num ficheiro, a linha que já cá estava é o costume, e não uma pergunta.
  assert.equal((await app.fetch(ficheiro("x"))).status, 200);
});

test("o extracto chega ao COM byte a byte, e o relatório diz cada linha que não entrou", async () => {
  const d = new Duplo();
  const { app } = montar(d);
  d.extracto = {
    tipo: "ok",
    valor: { aceite: true, novas: 2, repetidas: 1, associadas: 1, recusadas: [{ numero: 5, motivo: "valor_de_saida" }] },
  };
  const bytes = new Uint8Array([0xe9, 0x3b, 0x0a]);
  const r = await app.fetch(ficheiro(bytes));
  assert.equal(r.status, 200);
  assert.deepEqual(await r.json(), {
    texto: "2 transferências novas, 1 associada pelo número da encomenda, 1 já cá estava, 1 por corrigir.",
    linhas: ["Linha 5: é dinheiro que saiu, e aqui só entram os recebidos."],
  });
  assert.deepEqual([...(d.pedidos[0] as [string, string, { conteudo: Uint8Array }])[2].conteudo], [...bytes]);
});

test("um extracto com colunas erradas recusa-se com o motivo e a coluna", async () => {
  const d = new Duplo();
  const { app } = montar(d);
  d.extracto = { tipo: "ok", valor: { aceite: false, motivo: "coluna_desconhecida", coluna: "descritivo" } };
  const r = await app.fetch(ficheiro("x"));
  assert.equal(r.status, 400);
  assert.match(await textoDe(r), /não é do modelo.*«descritivo»/);
  // Uma transferência escrita à mão que não serve não diz «linha 1».
  d.extracto = {
    tipo: "ok", valor: { aceite: true, novas: 0, repetidas: 0, associadas: 0, recusadas: [{ numero: 1, motivo: "data_invalida" }] },
  };
  const escrita = await app.fetch(post({ accao: "escrever", data: "x", valor_kz: "1" }));
  assert.equal(escrita.status, 400);
  assert.match(await textoDe(escrita), /^Não entrou: a data não se percebe/);
  d.extracto = { tipo: "erro", erro: "UPSTREAM_DOWN" };
  assert.equal((await app.fetch(ficheiro("x"))).status, 503);
});

test("o que não serve recusa-se antes do COM", async () => {
  const d = new Duplo();
  const { app } = montar(d);
  const pedidos: readonly (readonly [Request, number])[] = [
    [post([1]), 400],
    [post({ accao: "apagar" }), 400],
    [post({ ...ASSOCIAR, versao: "0" }), 400],
    [post({ ...ASSOCIAR, versao: "x" }), 400],
    [post({ ...RESOLVER, lixo: "x".repeat(CORPO_MAXIMO_DA_ACCAO) }), 400],
    [post(RESOLVER, { "idempotency-key": "x" }), 400],
    [post(RESOLVER, { "content-type": "text/plain" }), 415],
    [post(RESOLVER, { cookie: "" }), 401],
    [ficheiro("x", { "content-type": "application/json" }), 415],
    [ficheiro("x", { cookie: "" }), 401],
    [ficheiro("x".repeat(EXTRACTO_MAXIMO + 1)), 413],
    [get("", ""), 401],
    [get("/modelo", ""), 401],
  ];
  for (const [i, [pedido, estado]] of pedidos.entries()) assert.equal((await app.fetch(pedido)).status, estado, `caso ${i}`);
  assert.deepEqual(d.pedidos, []);
});

test("sessão revogada não grava; flag desligada dá 404 e COM em baixo dá 503", async () => {
  const d = new Duplo();
  const m = montar(d);
  await m.revogacoes.revogar(SESSAO);
  assert.equal((await m.app.fetch(post(RESOLVER))).status, 401);
  assert.equal((await m.app.fetch(ficheiro("x"))).status, 401);
  assert.deepEqual(d.pedidos, []);

  const semFlag = montar(undefined).app;
  for (const pedido of [get(), get("/modelo"), post(RESOLVER), ficheiro("x")]) {
    assert.equal((await semFlag.fetch(pedido)).status, 404);
  }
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
  resposta = { tipo: "ok", valor: { prazoDias: 3, casos: [{ ...CASO, valorMinor: "1250000" }] } };
  assert.deepEqual(await com.listarCasos(TENANT, a), { tipo: "ok", valor: { prazoDias: 3, casos: [CASO], naoRecebidas: [] } });
  resposta = { tipo: "ok", valor: { prazoDias: 3, casos: [], naoRecebidas: [{ ...NAO_RECEBIDA, valorMinor: "750000" }] } };
  assert.deepEqual(await com.listarCasos(TENANT, a), { tipo: "ok", valor: { prazoDias: 3, casos: [], naoRecebidas: [NAO_RECEBIDA] } });
  resposta = { tipo: "ok", valor: { porAssociar: 1, entradas: [{ ...ENTRADA, valorMinor: "500000" }] } };
  assert.deepEqual(await com.listarEntradas(TENANT, a), { tipo: "ok", valor: { porAssociar: 1, entradas: [ENTRADA] } });
  resposta = { tipo: "ok", valor: { feito: true } };
  await com.resolverCaso(TENANT, a, { casoId: "c", desfecho: "falhou", motivoDaFalha: "outro", provaRef: null });
  await com.devolverTudo(TENANT, a, "o");
  await com.associarEntrada(TENANT, a, { entradaId: "e", versao: 1, destino: "fora", numeroPublico: null, mesmoDinheiro: null });
  await com.carregarExtracto(TENANT, a, { conteudo: new Uint8Array([1, 2]) });
  await com.carregarExtracto(TENANT, a, { data: "d", valorKz: "1", referencia: "", outra: true });
  assert.deepEqual(vistos, [
    ["/internal/refund-cases", {}],
    ["/internal/refund-cases", {}],
    ["/internal/bank-entries", {}],
    ["/internal/resolve-refund", { refund_case_id: "c", desfecho: "falhou", motivo_da_falha: "outro", prova_ref: null }],
    ["/internal/refund-undelivered", { order_id: "o" }],
    ["/internal/settle-bank-entry", { bank_entry_id: "e", versao: 1, destino: "fora", numero_publico: null, mesmo_dinheiro: null }],
    ["/internal/import-bank-statement", { conteudo_base64: "AQI=" }],
    ["/internal/import-bank-statement", { data: "d", valor_kz: "1", referencia: "", outra: true }],
  ]);
  resposta = { tipo: "erro", erro: "UPSTREAM_DOWN" };
  assert.deepEqual(await com.listarCasos(TENANT, a), resposta);
  assert.deepEqual(await com.listarEntradas(TENANT, a), resposta);
});

test("há um texto para cada código do COM, e o modelo e o tecto são os dele", async () => {
  const doCom = async (nome: string) => await readFile(new URL(`../../com/src/devolucoes/${nome}.ts`, import.meta.url), "utf8");
  const [extracto, casos, entradas] = await Promise.all([doCom("extracto"), doCom("casos"), doCom("entradas")]);
  const codigos = (fonte: string, inicio: string) => {
    const bloco = fonte.split(inicio)[1]!.split(";")[0]!;
    return [...bloco.matchAll(/"([a-z_]+)"/g)].map((m) => m[1]!).sort();
  };
  assert.deepEqual(Object.keys(TEXTOS_DO_EXTRACTO).sort(), codigos(extracto, "RECUSAS_DO_EXTRACTO ="));
  assert.deepEqual(Object.keys(TEXTOS_DA_ENTRADA).sort(), codigos(extracto, "RECUSAS_DA_ENTRADA ="));
  assert.deepEqual(Object.keys(TEXTOS_DA_FALHA).sort(), codigos(casos, "MOTIVOS_DA_FALHA ="));
  assert.deepEqual(
    Object.keys(TEXTOS_DAS_RECUSAS).sort(),
    [...new Set([...codigos(casos, "type RecusaDaDevolucao ="), ...codigos(casos, "type RecusaDeDevolverTudo ="), ...codigos(entradas, "type RecusaDaAssociacao =")])].sort(),
  );
  assert.ok(extracto.includes("BYTES_MAXIMOS_DO_EXTRACTO = 256 * 1024;") && EXTRACTO_MAXIMO === 256 * 1024);
  assert.ok(extracto.includes('COLUNAS_DO_EXTRACTO = ["data", "valor_kz", "referencia"]'));
  assert.ok(extracto.includes(JSON.stringify(MODELO_DO_EXTRACTO.split("\r\n")[1]! + "\r\n")));
  const r = await montar(new Duplo()).app.fetch(get("/modelo"));
  assert.match(r.headers.get("content-disposition") ?? "", /modelo-do-extracto\.csv/);
  assert.equal(Buffer.from(await r.arrayBuffer()).toString("utf8"), MODELO_DO_EXTRACTO);
});

test("o menu só mostra as devoluções com a flag ligada, e o guião compila", async () => {
  const antes = process.env["COM_REEMBOLSOS_DO_DONO"];
  const { app } = montar(new Duplo());
  const menu = async () => (await (await app.request(get())).text()).includes('<a href="/painel/devolucoes">');
  try {
    delete process.env["COM_REEMBOLSOS_DO_DONO"];
    assert.equal(await menu(), false);
    process.env["COM_REEMBOLSOS_DO_DONO"] = "1";
    assert.equal(await menu(), true);
  } finally {
    if (antes === undefined) delete process.env["COM_REEMBOLSOS_DO_DONO"];
    else process.env["COM_REEMBOLSOS_DO_DONO"] = antes;
  }
  assert.doesNotThrow(() => new vm.Script(GUIAO_DAS_DEVOLUCOES));
});
