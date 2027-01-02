/**
 * O stock do dono no painel e a importação por CSV (KAM-390).
 *
 * Aqui mede-se o que o painel faz: o que manda ao COM, com que tenant e que dono,
 * e o que mostra. Aplicar o ficheiro e guardar as reservas é do COM, e mede-se em
 * `services/com/tests/produtos.importacao.test.ts` e em `db/tests_entrada`.
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { ComercioEmMemoria, ComercioPorHttp, type Importacao, type Oferta } from "../src/painel/comercio.ts";
import { FICHEIRO_MAXIMO, TEXTOS_DA_LINHA, TEXTOS_DO_FICHEIRO, modelo, paginaDaImportacao } from "../src/painel/importacao.ts";
import { MetricasDoPainel } from "../src/painel/metricas.ts";
import { rotasDoPainel } from "../src/painel/rotas.ts";
import { NOME_DO_COOKIE_DO_PAINEL, RevogacoesEmMemoria, cunharSessao, novaSessao } from "../src/painel/sessao.ts";
import { STOCK_MAXIMO } from "../src/painel/validacao.ts";

const TENANT_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const TENANT_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const CASO_A = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";
const CHAVE = new Uint8Array(32).fill(7);
const AGORA = new Date("2026-12-22T09:00:00.000Z");
const V0 = "2026-12-22T08:00:00.000001Z";
const COOKIE = `${NOME_DO_COOKIE_DO_PAINEL}=${cunharSessao(novaSessao(TENANT_A, CASO_A, AGORA), CHAVE)}`;

function oferta(extra: Partial<Oferta> = {}): Oferta {
  return {
    sku: "arroz", nome: "Arroz", precoTipo: "fixo", precoMinor: 1_000_050n, currency: "AOA", stockModo: "indicativo",
    stockQuantidade: 12, stockReservada: 4, estado: "publicado", versao: V0, ...extra,
  };
}

function importacao(extra: Partial<Importacao> = {}): Importacao {
  return {
    estado: "concluida", linhas: 3, tratadas: 3, criadas: 1, actualizadas: 1, iguais: 0, porPublicar: 0, recusadas: [], ...extra,
  };
}

function montar(stockDoDono = true, codigoDeBarras = false) {
  const comercio = new ComercioEmMemoria();
  comercio.semear(TENANT_A, [oferta()]);
  comercio.semear(TENANT_B, [oferta({ sku: "so-de-b" })]);
  const metricas = new MetricasDoPainel();
  const revogacoes = new RevogacoesEmMemoria();
  const app = rotasDoPainel({
    comercio, metricas, revogacoes, stockDoDono, codigoDeBarras,
    canal: { ler: async () => { throw new Error("nao se usa"); } },
    casos: { porId: async (id) => (id === CASO_A ? { tenantId: TENANT_A, fase: "activo" } : null) },
    anelDaAssinatura: [CHAVE, null],
    precoMaximoKz: 50_000n,
    relogio: () => AGORA,
  });
  return { app, comercio, metricas, revogacoes };
}

let contador = 0;
function patch(corpo: unknown, sku = "arroz"): Request {
  contador += 1;
  return new Request(`http://127.0.0.1/painel/produtos/${sku}`, {
    method: "PATCH",
    headers: { "content-type": "application/json", cookie: COOKIE, "idempotency-key": `chave-do-stock-${String(contador).padStart(6, "0")}` },
    body: JSON.stringify(corpo),
  });
}

function get(caminho: string, cookie = COOKIE): Request {
  return new Request(`http://127.0.0.1${caminho}`, { headers: { cookie } });
}

function ficheiro(corpo: string | Uint8Array<ArrayBuffer>, consulta = "", extra: Record<string, string> = {}): Request {
  return new Request(`http://127.0.0.1/painel/importacao${consulta}`, {
    method: "POST", headers: { "content-type": "text/csv", cookie: COOKIE, ...extra }, body: corpo,
  });
}

// ------------------------------------------------------------ a quantidade

test("KAM-390: o dono grava so a quantidade, e o preco com centimos fica como estava", async () => {
  const m = montar();
  const r = await m.app.fetch(patch({ stock: 7, versao: V0 }));
  assert.equal(r.status, 200);
  const depois = m.comercio.ofertas.get(TENANT_A)!.get("arroz")!;
  assert.equal(depois.stockQuantidade, 7);
  assert.equal(depois.precoMinor, 1_000_050n);
  assert.deepEqual(m.comercio.gravacoes, [{ tenantId: TENANT_A, sku: "arroz", actor: CASO_A }]);
});

test("KAM-390: so com o stock, o preco nao viaja para o COM", async () => {
  const m = montar();
  const vistas: unknown[] = [];
  const original = m.comercio.alterarOferta.bind(m.comercio);
  m.comercio.alterarOferta = async (t, a, x) => { vistas.push(x.preco); return original(t, a, x); };
  await m.app.fetch(patch({ stock: 7, versao: V0 }));
  assert.deepEqual(vistas, [null]);
});

test("KAM-390: um COM que nao grava a quantidade nao da «gravado»", async () => {
  const m = montar();
  const original = m.comercio.alterarOferta.bind(m.comercio);
  // A `COM_STOCK_DO_DONO` ligada so no painel: o COM responde `ok` com a quantidade antiga.
  m.comercio.alterarOferta = async (t, a, { stock: _stock, ...x }) => original(t, a, x);
  assert.equal((await m.app.fetch(patch({ stock: 7, versao: V0 }))).status, 503);
});

test("KAM-390: preco e quantidade no mesmo pedido gravam os dois, e o zero e uma quantidade", async () => {
  const m = montar();
  m.comercio.semear(TENANT_A, [oferta({ stockReservada: 0 })]);
  assert.equal((await m.app.fetch(patch({ preco_tipo: "fixo", preco_minor: "1100000", stock: 0, versao: V0 }))).status, 200);
  const depois = m.comercio.ofertas.get(TENANT_A)!.get("arroz")!;
  assert.deepEqual([depois.precoMinor, depois.stockQuantidade], [1_100_000n, 0]);
});

test("KAM-390: abaixo do reservado e 409 com o minimo, e nada se grava", async () => {
  const m = montar();
  const r = await m.app.fetch(patch({ stock: 3, versao: V0 }));
  assert.equal(r.status, 409);
  assert.deepEqual(await r.json(), { erro: "stock_reservado", minimo: 4 });
  assert.equal(m.comercio.gravacoes.length, 0);
});

test("KAM-390: quantidades invalidas sao 400, e a versao velha e conflito", async () => {
  const m = montar();
  for (const stock of [-1, 1.5, "7", null, STOCK_MAXIMO + 1]) {
    const r = await m.app.fetch(patch({ stock, versao: V0 }));
    assert.equal(r.status, 400, String(stock));
    assert.deepEqual(await r.json(), { erro: "campo", campo: "stock" });
  }
  assert.equal((await m.app.fetch(patch({ stock: 7, versao: "2026-12-22T07:00:00.000001Z" }))).status, 409);
  assert.equal((await m.app.fetch(patch({ stock: 7, versao: V0 }, "so-de-b"))).status, 404);
  assert.equal(m.comercio.gravacoes.length, 0);
});

test("KAM-390: a pagina do produto diz o que a quantidade conta", async () => {
  const pagina = await (await montar().app.fetch(get("/painel/produtos/arroz"))).text();
  assert.match(pagina, /name="stock"[^>]* value="12"/);
  assert.match(pagina, /Não conte o que já está pago e por levantar\. Inclua as 4 reservadas/);
});

test("KAM-390: com a bandeira desligada nao ha campo, ligacao nem rota", async () => {
  const m = montar(false);
  assert.doesNotMatch(await (await m.app.fetch(get("/painel/produtos/arroz"))).text(), /name="stock"/);
  assert.doesNotMatch(await (await m.app.fetch(get("/painel/produtos"))).text(), /importacao/);
  assert.equal((await m.app.fetch(patch({ stock: 7, versao: V0 }))).status, 400);
  for (const p of [get("/painel/importacao"), get("/painel/importacao/modelo"), ficheiro("sku;stock\narroz;1\n")]) {
    assert.equal((await m.app.fetch(p)).status, 404);
  }
  assert.equal(m.comercio.importacoes.length, 0);
});

// ------------------------------------------------------------- a importação

test("KAM-390: o ficheiro vai ao COM tal como veio, com o dono, o maximo e as opcoes", async () => {
  const m = montar();
  const bytes = new Uint8Array([0xef, 0xbb, 0xbf, 0x73, 0x6b, 0x75, 0x0d, 0x0a, 0xe7]);
  const r = await m.app.fetch(ficheiro(bytes, "?publicar=1&confirmar_variacao=0&tenant_id=" + TENANT_B, { "x-kamba-tenant": TENANT_B }));
  assert.equal(r.status, 202);
  assert.deepEqual(await r.json(), { resultado: "aceite" });
  const [recebido] = m.comercio.importacoes;
  assert.deepEqual([recebido!.tenantId, recebido!.actor], [TENANT_A, CASO_A]);
  assert.deepEqual(new Uint8Array(recebido!.pedido.conteudo), bytes);
  assert.deepEqual({ ...recebido!.pedido, conteudo: null }, {
    conteudo: null, precoMaximoMinor: 5_000_000n, publicar: true, confirmarVariacao: false, repetir: false,
  });
});

test("KAM-390: repetida, em curso e recusada respondem coisas diferentes", async () => {
  const m = montar();
  m.comercio.respostaDaImportacao = { resultado: "repetida" };
  const repetida = await m.app.fetch(ficheiro("sku;stock\n"));
  assert.deepEqual([repetida.status, await repetida.json()], [200, { resultado: "repetida" }]);
  await m.app.fetch(ficheiro("sku;stock\n", "?repetir=1"));
  assert.equal(m.comercio.importacoes[1]!.pedido.repetir, true);
  m.comercio.respostaDaImportacao = { resultado: "em_curso" };
  assert.equal((await m.app.fetch(ficheiro("sku;stock\n"))).status, 409);
  m.comercio.respostaDaImportacao = { resultado: "recusada", motivo: "coluna_desconhecida", coluna: "Stok" };
  const recusada = await m.app.fetch(ficheiro("sku;Stok\n"));
  assert.equal(recusada.status, 422);
  assert.deepEqual(await recusada.json(), { erro: "ficheiro", texto: "Há uma coluna que não é do modelo. Coluna: Stok" });
});

test("KAM-390: ficheiro grande, tipo errado, sem sessao e sessao revogada nao chegam ao COM", async () => {
  const m = montar();
  assert.equal((await m.app.fetch(ficheiro(new Uint8Array(FICHEIRO_MAXIMO + 1)))).status, 413);
  assert.equal((await m.app.fetch(ficheiro("sku", "", { "content-type": "text/plain" }))).status, 415);
  assert.equal((await m.app.fetch(ficheiro("sku", "", { cookie: "" }))).status, 401);
  let vezes = 0;
  m.revogacoes.revogada = async () => (vezes += 1) > 1;
  assert.equal((await m.app.fetch(ficheiro("sku"))).status, 401, "revogada enquanto o ficheiro chegava");
  assert.equal(m.comercio.importacoes.length, 0);
  assert.equal(m.metricas.valor("importar", "invalido"), 2);
});

test("KAM-390: em curso, a pagina mostra o andamento e nao o formulario", async () => {
  const m = montar();
  m.comercio.ultimaImportacao.set(TENANT_A, importacao({ estado: "em_curso", linhas: 900, tratadas: 120 }));
  const pagina = await (await m.app.fetch(get("/painel/importacao"))).text();
  assert.match(pagina, /120 de 900 linhas/);
  assert.doesNotMatch(pagina, /type="file"/);
});

test("KAM-390: o relatorio diz a linha, o codigo e o que corrigir, escapado", async () => {
  const m = montar();
  m.comercio.ultimaImportacao.set(TENANT_A, importacao({
    porPublicar: 1,
    recusadas: [
      { numero: 7, sku: "<b>x</b>", motivo: "abaixo_do_reservado", minimo: 4 },
      { numero: 8, sku: null, motivo: "<i>novo</i>" },
    ],
  }));
  m.comercio.ultimaImportacao.set(TENANT_B, importacao({ recusadas: [{ numero: 1, sku: "SEGREDO-DE-B", motivo: "sku_invalido" }] }));
  const pagina = await (await m.app.fetch(get("/painel/importacao"))).text();
  assert.match(pagina, /<td>7<\/td><td>&lt;b&gt;x&lt;\/b&gt;<\/td><td>[^<]*reservada[^<]*O mínimo agora é 4\./);
  assert.match(pagina, /&lt;i&gt;novo&lt;\/i&gt;/);
  assert.match(pagina, /1 produto do ficheiro não está à venda/);
  assert.doesNotMatch(pagina, /SEGREDO-DE-B/);
});

test("KAM-390: o modelo descarrega-se como ficheiro", async () => {
  const r = await montar().app.fetch(get("/painel/importacao/modelo"));
  assert.match(r.headers.get("content-disposition") ?? "", /attachment/);
  assert.deepEqual(Buffer.from(await r.arrayBuffer()), Buffer.from(modelo(false, false), "utf8"));
});

test("KAM-390: o COM em baixo, ou com a bandeira desligada, e 503 e nao uma pagina vazia", async () => {
  const m = montar();
  const actor = { id: CASO_A, traceId: "t" };
  const desligado = new ComercioPorHttp("http://com:3002", "cred", async () =>
    new Response(JSON.stringify({ tipo: "erro", erro: "NOT_IMPLEMENTED" }), { status: 501 }));
  assert.deepEqual(await desligado.obterImportacao(TENANT_A, actor), { tipo: "erro", erro: "UPSTREAM_DOWN" });
  m.comercio.obterImportacao = async () => ({ tipo: "erro", erro: "UPSTREAM_DOWN" });
  m.comercio.importarCatalogo = async () => ({ tipo: "erro", erro: "UPSTREAM_DOWN" });
  assert.equal((await m.app.fetch(get("/painel/importacao"))).status, 503);
  assert.equal((await m.app.fetch(ficheiro("sku"))).status, 503);
});

test("KAM-390: o adaptador manda o ficheiro em base64 e le o relatorio", async () => {
  let visto: { url: string; corpo: Record<string, unknown> } | null = null;
  const com = new ComercioPorHttp("http://com:3002", "cred", async (url, init) => {
    visto = { url, corpo: JSON.parse(String(init.body)) as Record<string, unknown> };
    const valor = url.endsWith("get-import")
      ? { ...importacao({ recusadas: [{ numero: 2, sku: "x", motivo: "sku_repetido" }] }), id: "i", criadoAt: V0, concluidaAt: V0 }
      : { resultado: "aceite", importacao: importacao() };
    return new Response(JSON.stringify({ tipo: "ok", valor }));
  });
  const actor = { id: CASO_A, traceId: "t" };
  const pedido = { conteudo: new Uint8Array([0xe7, 0x00]), precoMaximoMinor: 5n, publicar: false, confirmarVariacao: true, repetir: false };
  assert.deepEqual(await com.importarCatalogo(TENANT_A, actor, pedido), { tipo: "ok", valor: { resultado: "aceite" } });
  assert.equal(visto!.url, "http://com:3002/internal/import-catalog");
  assert.deepEqual(visto!.corpo, {
    conteudo_base64: "5wA=", preco_maximo_minor: "5", publicar: false, confirmar_variacao: true, repetir: false,
    actor: { kind: "dono", id: CASO_A }, trace_id: "t",
  });
  assert.deepEqual(await com.obterImportacao(TENANT_A, actor), {
    tipo: "ok", valor: importacao({ recusadas: [{ numero: 2, sku: "x", motivo: "sku_repetido" }] }),
  });
});

// ------------------------------------------------------- as cópias do COM

test("KAM-390: os motivos, o modelo e os tectos sao os do COM", () => {
  const ler = (f: string): string => readFileSync(new URL(`../../com/src/produtos/${f}`, import.meta.url), "utf8");
  const lista = (texto: string, nome: string): string[] => {
    const corpo = new RegExp(`${nome} = \\[([^\\]]*)\\]`).exec(texto)![1]!;
    return [...corpo.matchAll(/"([a-z_]+)"/g)].map((x) => x[1]!);
  };
  const folha = ler("folha.ts");
  assert.deepEqual(Object.keys(TEXTOS_DO_FICHEIRO), lista(folha, "RECUSAS_DA_FOLHA"));
  assert.deepEqual(Object.keys(TEXTOS_DA_LINHA), [...lista(folha, "RECUSAS_DA_LINHA"), ...lista(ler("importacao.ts"), "RECUSAS_AO_APLICAR")]);
  const colunas = lista(folha, "COLUNAS_DA_FOLHA").join(";");
  const [cabecalho, ...exemplos] = modelo(false, false).replace("\ufeff", "").split("\r\n").filter((l) => l !== "");
  assert.equal(cabecalho, colunas);
  for (const e of exemplos) assert.ok(folha.includes(`"${e}\\r\\n"`), e);
  assert.match(folha, /BYTES_MAXIMOS_DA_FOLHA = 1024 \* 1024;/);
  assert.equal(FICHEIRO_MAXIMO, 1024 * 1024);
  assert.equal(Number(/STOCK_MAXIMO_DA_FOLHA = ([0-9_]+);/.exec(folha)![1]!.replaceAll("_", "")), STOCK_MAXIMO);
});

// ------------------------------------------------ KAM-385: o codigo de barras

const EAN = "4006381333931";

test("KAM-385: o dono grava so o codigo de barras, e vazio tira-o", async () => {
  const m = montar(true, true);
  assert.equal((await m.app.fetch(patch({ codigo_barras: "4 006381 333931", versao: V0 }))).status, 200);
  const depois = m.comercio.ofertas.get(TENANT_A)!.get("arroz")!;
  assert.deepEqual([depois.codigoBarras, depois.precoMinor, depois.stockQuantidade], [EAN, 1_000_050n, 12]);
  const pagina = await (await m.app.fetch(get("/painel/produtos/arroz"))).text();
  assert.ok(pagina.includes(`name="codigo_barras" inputmode="numeric" maxlength="20" value="${EAN}"`));
  assert.equal((await m.app.fetch(patch({ codigo_barras: "", versao: depois.versao }))).status, 200);
  assert.equal(m.comercio.ofertas.get(TENANT_A)!.get("arroz")!.codigoBarras, null);
});

test("KAM-385: um codigo errado e 400, e o de outro produto da loja e 409", async () => {
  const m = montar(true, true);
  m.comercio.semear(TENANT_A, [oferta(), oferta({ sku: "massa", codigoBarras: EAN })]);
  for (const codigo of ["4006381333930", "abc", 4006381333931, "0000000000000"]) {
    const r = await m.app.fetch(patch({ codigo_barras: codigo, versao: V0 }));
    assert.deepEqual([r.status, await r.json()], [400, { erro: "campo", campo: "codigo_barras" }], String(codigo));
  }
  const repetido = await m.app.fetch(patch({ codigo_barras: EAN, versao: V0 }));
  assert.deepEqual([repetido.status, await repetido.json()], [409, { erro: "codigo_repetido" }]);
  assert.equal(m.comercio.gravacoes.length, 0);
});

test("KAM-385: com a bandeira desligada, nem campo, nem coluna, nem gravacao", async () => {
  const m = montar(true, false);
  const r = await m.app.fetch(patch({ codigo_barras: EAN, stock: 7, versao: V0 }));
  assert.deepEqual([r.status, await r.json()], [400, { erro: "campo", campo: "codigo_barras_por_ligar" }]);
  assert.doesNotMatch(await (await m.app.fetch(get("/painel/produtos/arroz"))).text(), /name="codigo_barras"/);
  assert.doesNotMatch(await (await m.app.fetch(get("/painel/importacao"))).text(), /codigo_barras/);
});

test("KAM-385: um COM que nao grava o codigo nao da «gravado»", async () => {
  const m = montar(true, true);
  const original = m.comercio.alterarOferta.bind(m.comercio);
  m.comercio.alterarOferta = async (t, a, { codigoBarras: _codigo, ...x }) => original(t, a, x);
  assert.equal((await m.app.fetch(patch({ codigo_barras: EAN, versao: V0 }))).status, 503);
});

test("KAM-385: o adaptador manda o codigo ao COM e le o que ele guarda", async () => {
  const corpos: Record<string, unknown>[] = [];
  const com = new ComercioPorHttp("http://com:3002", "cred", async (_url, init) => {
    corpos.push(JSON.parse(String(init.body)) as Record<string, unknown>);
    return new Response(JSON.stringify({ tipo: "ok", valor: { ...oferta(), precoMinor: "5", codigoBarras: EAN } }));
  });
  const actor = { id: CASO_A, traceId: "t" };
  const r = await com.alterarOferta(TENANT_A, actor, { sku: "arroz", preco: null, codigoBarras: null, versao: V0 });
  assert.equal(corpos[0]!["codigo_barras"], null);
  assert.ok(r.tipo === "ok");
  assert.equal(r.valor.codigoBarras, EAN);
  await com.alterarOferta(TENANT_A, actor, { sku: "arroz", preco: null, stock: 1, versao: V0 });
  assert.ok(!("codigo_barras" in corpos[1]!));
});

test("KAM-385, KAM-668: o modelo tem as colunas que as flags ligam, com os nomes do COM", async () => {
  const r = await montar(true, true).app.fetch(get("/painel/importacao/modelo"));
  assert.deepEqual(Buffer.from(await r.arrayBuffer()), Buffer.from(modelo(true, false), "utf8"));
  const folha = readFileSync(new URL("../../com/src/produtos/folha.ts", import.meta.url), "utf8");
  const coluna = (nome: string): string => new RegExp(`${nome} = "([a-z_]+)"`).exec(folha)![1]!;
  const mais = (texto: string, celulas: readonly string[]): string[] =>
    texto.split("\r\n").map((l, i) => (celulas[i] === undefined ? l : `${l};${celulas[i]}`));
  assert.deepEqual(modelo(true, false).split("\r\n"), mais(modelo(false, false), [coluna("COLUNA_DO_CODIGO"), EAN, ""]));
  const comTipo = [coluna("COLUNA_DO_TIPO"), "Arroz", "Bolo"];
  assert.deepEqual(modelo(false, true).split("\r\n"), mais(modelo(false, false), comTipo));
  assert.deepEqual(modelo(true, true).split("\r\n"), mais(modelo(true, false), comTipo));
});

test("KAM-668: a pagina so explica o tipo com a ficha ligada", () => {
  assert.doesNotMatch(paginaDaImportacao("n", null), /O tipo é opcional/);
  assert.match(paginaDaImportacao("n", null, false, true), /O tipo é opcional/);
});

test("KAM-500: a lista e a página dizem se o nome foi recusado ou se só falta verificá-lo", async () => {
  const dizeres = {
    por_ler: [/<strong>Nome por verificar<\/strong>/, /falta verificar o nome\. Não foi recusado/],
    por_rever: [/<strong>Nome por rever<\/strong>/, /uma pessoa da KAMBÁ tem de ver o nome\. Já lhe foi pedido/],
    bloqueada: [/<strong>Nome recusado<\/strong>/, /não aceitam este nome/],
  } as const;
  for (const [nomePorAprovar, [lista, pagina]] of Object.entries(dizeres)) {
    // Pelo adaptador, que é quem lê o que o COM responde.
    const crua = { ...oferta({ estado: "rascunho" }), precoMinor: "1000000", nomePorAprovar };
    const http = new ComercioPorHttp("http://com", "x", (async (url: string) =>
      Response.json({ tipo: "ok", valor: url.endsWith("list-offers") ? { itens: [crua], truncada: false } : crua })) as never);
    const m = montar();
    m.comercio.listarOfertas = (t) => http.listarOfertas(t, { id: CASO_A, traceId: "t" });
    m.comercio.obterOferta = (...a) => http.obterOferta(...a);
    assert.match(await (await m.app.fetch(get("/painel/produtos"))).text(), lista);
    assert.match(await (await m.app.fetch(get("/painel/produtos/arroz"))).text(), pagina);
  }
  const m = montar();
  for (const caminho of ["/painel/produtos", "/painel/produtos/arroz"]) {
    assert.doesNotMatch(await (await m.app.fetch(get(caminho))).text(), /Nome por|Nome recusado|falta verificar/);
  }
});

test("KAM-549: a lista e a página dizem o que falta a um produto que ainda não conta", async () => {
  const dizeres = {
    sem_categoria: [/<strong>Falta a categoria<\/strong>/, /Escreva-a num ficheiro CSV/],
    categoria_restrita: [/<strong>Não se pode vender<\/strong>/, /não aceita produtos deste tipo/],
    por_publicar: [/<strong>Por pôr à venda<\/strong>/, /ainda não vêem este produto/],
    retirado: [/<strong>Retirado da venda<\/strong>/, /os clientes não o encontram/],
  } as const;
  for (const [faltaParaVender, [lista, pagina]] of Object.entries(dizeres)) {
    const crua = { ...oferta({ estado: "rascunho" }), precoMinor: "1000000", faltaParaVender };
    const http = new ComercioPorHttp("http://com", "x", (async (url: string) =>
      Response.json({ tipo: "ok", valor: url.endsWith("list-offers") ? { itens: [crua], truncada: false } : crua })) as never);
    const m = montar();
    m.comercio.listarOfertas = (t) => http.listarOfertas(t, { id: CASO_A, traceId: "t" });
    m.comercio.obterOferta = (...a) => http.obterOferta(...a);
    assert.match(await (await m.app.fetch(get("/painel/produtos"))).text(), lista);
    assert.match(await (await m.app.fetch(get("/painel/produtos/arroz"))).text(), pagina);
  }
});

test("KAM-683: o dono lê que produtos passam o valor de uma encomenda, e como o subir", async () => {
  const limite = { maximoMinor: "2000000", porque: "segunda_pessoa", produtos: 1, emParte: 0 };
  const comLimite = (l: unknown, acimaDoLimite?: string) => {
    const http = new ComercioPorHttp("http://com", "x", (async () =>
      Response.json({ tipo: "ok", valor: { itens: [{ ...oferta(), precoMinor: "9000000", ...(acimaDoLimite === undefined ? {} : { acimaDoLimite }) }], truncada: false, ...(l === undefined ? {} : { limite: l }) } })) as never);
    const m = montar();
    m.comercio.listarOfertas = (t) => http.listarOfertas(t, { id: CASO_A, traceId: "t" });
    return m;
  };
  const ler = async (m: ReturnType<typeof montar>, caminho = "/painel/produtos") => await (await m.app.fetch(get(caminho))).text();
  const pagina = await ler(comLimite(limite, "todo"));
  assert.match(pagina, /data-acima-do-limite="segunda_pessoa">O valor máximo de uma encomenda nesta loja é 20 000 Kz\. Produtos acima desse valor: 1\./);
  assert.match(pagina, /href="\/painel\/segunda-pessoa"/);
  assert.match(pagina, /<strong>Acima do valor máximo de uma encomenda<\/strong>/);
  assert.doesNotMatch(pagina, /só parte das opções/);
  const emParte = await ler(comLimite({ ...limite, porque: "confianca", produtos: 0, emParte: 3 }, "parte"));
  assert.match(emParte, /Produtos com só parte das opções acima desse valor: 3\. O valor sobe com o nível da loja/);
  assert.match(emParte, /<strong>Parte das opções acima/);
  assert.doesNotMatch(emParte, /não os consegue vender/);
  assert.match(await ler(comLimite({ ...limite, porque: "plano" })), /valor do plano da loja/);
  const dosDois = await ler(comLimite({ ...limite, porque: "confianca_e_plano" }));
  assert.match(dosDois, /têm de subir o nível e o plano/);
  // Uma razão que esta versão não conhece dá o aviso sem conselho; um COM anterior não manda nada.
  assert.match(await ler(comLimite({ ...limite, porque: "outra" })), /pessoa da loja\. <\/p>/);
  for (const caminho of ["/painel/produtos", "/painel/importacao"]) {
    assert.doesNotMatch(await ler(comLimite(undefined), caminho), /data-acima-do-limite|valor máximo de uma encomenda/);
  }
});

test("KAM-683: depois de importar, o aviso está no relatório, e a falta dele não fecha a página", async () => {
  const m = montar();
  const feita = { linhas: 1, tratadas: 1, criadas: 1, actualizadas: 0, iguais: 0, porPublicar: 0, recusadas: [] };
  const importacao = (estado: string) => { m.comercio.obterImportacao = async () => ({ tipo: "ok", valor: { ...feita, estado } }) as never; };
  const ler = async () => { const r = await m.app.fetch(get("/painel/importacao")); return [r.status, await r.text()] as const; };
  m.comercio.listarOfertas = async () => ({ tipo: "ok", valor: { itens: [], truncada: false, limite: { maximoMinor: 2_000_000n, porque: "confianca", produtos: 7, emParte: 0 } } });
  importacao("concluida");
  assert.match((await ler())[1], /Produtos acima desse valor: 7\./);
  importacao("em_curso");
  assert.doesNotMatch((await ler())[1], /data-acima-do-limite/);
  importacao("concluida");
  m.comercio.listarOfertas = async () => ({ tipo: "erro", erro: "UPSTREAM_DOWN" });
  const [estado, texto] = await ler();
  assert.equal(estado, 200);
  assert.match(texto, /Última importação/);
});
