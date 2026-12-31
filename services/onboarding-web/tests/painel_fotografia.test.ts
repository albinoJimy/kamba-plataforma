/** A fotografia do produto no painel (KAM-606), pela superfície HTTP. */

import assert from "node:assert/strict";
import { test } from "node:test";
import vm from "node:vm";

import { CanalEmMemoria } from "../src/painel/canal.ts";
import { ComercioEmMemoria, ComercioPorHttp, type Resposta } from "../src/painel/comercio.ts";
import { fotografiaPeloAgr, type Conferida } from "../src/painel/fotografia.ts";
import { MetricasDoPainel } from "../src/painel/metricas.ts";
import { rotasDoPainel } from "../src/painel/rotas.ts";
import { NOME_DO_COOKIE_DO_PAINEL, RevogacoesEmMemoria, cunharSessao, novaSessao } from "../src/painel/sessao.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const ENVIO = "7c1d5e3a-2b4f-4a6c-8d0e-1f2a3b4c5d6e";
const CHAVE = `t/${TENANT}/produto/2026/12/${ENVIO}`;
const GUARDADA: Conferida = { tipo: "guardada", fotoRef: CHAVE };
const CASO = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";
const SEGREDO = new Uint8Array(32).fill(7);
const INICIO = new Date("2026-12-30T09:00:00.000Z");
const COOKIE = `${NOME_DO_COOKIE_DO_PAINEL}=${cunharSessao(novaSessao(TENANT, CASO, INICIO), SEGREDO)}`;

const POSTA: Resposta<{ posta: boolean }> = { tipo: "ok", valor: { posta: true } };

function montar(comFotografia: boolean, resposta: Resposta<unknown> = { tipo: "ok", valor: undefined }, conferida?: Conferida, posta = POSTA, extra: object = {}) {
  const conferidas: string[][] = [];
  const postas: string[][] = [];
  const tiradas: string[][] = [];
  const avisos: string[] = [];
  const revogacoes = new RevogacoesEmMemoria();
  const comercio = new ComercioEmMemoria();
  comercio.obterOferta = async () => ({
    tipo: "ok",
    valor: {
      sku: "arroz", nome: "Arroz", precoTipo: "fixo", precoMinor: 100_000n, currency: "AOA", stockModo: "contado",
      stockQuantidade: 3, stockReservada: 0, estado: "publicado", versao: "v1", ...(comFotografia ? { comFotografia } : {}), ...extra,
    } as never,
  });
  const app = rotasDoPainel({
    comercio, revogacoes,
    fotografia: {
      tirarFotografia: async (tenantId, a, sku) => (tiradas.push([tenantId, a.id, sku]), resposta),
      porFotografia: async (tenantId, a, sku, fotoRef) => (postas.push([tenantId, a.id, sku, fotoRef]), posta),
    },
    log: { info: () => {}, warn: (x: { outcome: string }) => void avisos.push(x.outcome) } as never,
    fotografiaNova: conferida && {
      guardar: async (tenantId, sku, imagem, envio) => (conferidas.push([tenantId, sku, Buffer.from(imagem).toString(), envio]), conferida),
    },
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
  const por = async (cabecalhos: Record<string, string> = {}, sku = "arroz", body = "imagem") =>
    app.fetch(new Request(`http://127.0.0.1/painel/produtos/${sku}/fotografia/nova`, {
      method: "POST", headers: { "content-type": "image/jpeg", cookie: COOKIE, "idempotency-key": ENVIO, ...cabecalhos }, body,
    }));
  return { avisos, tiradas, pagina, tirar, por, conferidas, postas, comercio, revogacoes };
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

// ------------------------------------------------------------------ KAM-614

const textoDe = async (r: Response) => ((await r.json()) as { texto?: string }).texto ?? "";

test("a página pede uma imagem, com e sem fotografia, e já não diz que não volta", async () => {
  const sem = await montar(false, undefined, GUARDADA).pagina();
  assert.match(sem, /<form class="fotografia-nova cartao" data-sku="arroz" data-tem="nao">/);
  assert.match(sem, /Pôr fotografia/);
  assert.doesNotMatch(sem, /Tirar fotografia/);
  const com = await montar(true, undefined, GUARDADA).pagina();
  assert.match(com, /Tirar fotografia[\s\S]+Trocar fotografia/);
  assert.doesNotMatch(com, /Não a posso voltar a pôr/);
  assert.match(await montar(true).pagina(), /Não a posso voltar a pôr/, "desligada, a frase continua certa");
  for (const pagina of [sem, com]) new vm.Script(/<script nonce="[^"]+">([\s\S]+)<\/script>/.exec(pagina)?.[1] ?? "erro(");
});

test("um produto com variantes não a pede: o cliente não a via", async () => {
  assert.doesNotMatch(await montar(false, undefined, GUARDADA, POSTA, { comVariantes: true }).pagina(), /otografia/);
});

test("a imagem confere-se na loja da sessão, e só depois se põe", async () => {
  const m = montar(false, undefined, GUARDADA);
  assert.equal((await m.por()).status, 200);
  assert.deepEqual([m.conferidas, m.postas], [[[TENANT, "arroz", "imagem", ENVIO]], [[TENANT, CASO, "arroz", CHAVE]]]);
});

test("o que não serve não chega ao produto, e o dono lê porquê", async () => {
  for (const [conferida, estado, texto] of [
    [{ tipo: "recusada", motivo: "com_preco" }, 422, /preço escrito/],
    [{ tipo: "recusada", motivo: "novo" }, 422, /não serve/],
    [{ tipo: "ocupado" }, 429, /Espere/],
    [{ tipo: "indisponivel" }, 503, /Nada mudou.*daqui a pouco/],
    [{ tipo: "sem_quem_confira" }, 503, /fale com a KAMBÁ/],
  ] as const) {
    const m = montar(true, undefined, conferida);
    const r = await m.por();
    assert.equal(r.status, estado);
    assert.match(await textoDe(r), texto);
    assert.deepEqual([m.postas, m.avisos], [[], []]);
  }
  const m = montar(true, undefined, { tipo: "sem_resposta" });
  assert.match(await textoDe(await m.por()), /Nada mudou/);
  assert.deepEqual(m.avisos, ["painel_fotografia_por_por"], "a cópia pode ter ficado guardada");
});

test("um pedido sem forma, sem sessão ou sem a flag não chega ao AGR", async () => {
  const m = montar(false, undefined, GUARDADA);
  for (const [cabecalhos, estado] of [
    [{ cookie: "" }, 401], [{ "idempotency-key": "curta" }, 400], [{ "content-type": "application/json" }, 415],
  ] as const) assert.equal((await m.por(cabecalhos)).status, estado);
  assert.equal((await m.por({}, "arroz", "x".repeat(5 * 1024 * 1024 + 1))).status, 413);
  m.comercio.obterOferta = async () => ({ tipo: "erro", erro: "NOT_FOUND" });
  assert.equal((await m.por()).status, 404);
  assert.deepEqual(m.conferidas, []);
  assert.equal((await montar(true).por()).status, 404);
});

test("o COM em baixo, um envio antigo e uma sessão que acabou a meio dizem-se", async () => {
  for (const [posta, estado, texto] of [
    [{ tipo: "erro", erro: "UPSTREAM_DOWN" }, 503, /Tente outra vez/],
    [{ tipo: "erro", erro: "NOT_FOUND" }, 404, /já não existe/],
    [{ tipo: "ok", valor: { posta: false } }, 409, /Recarregue/],
  ] as const) {
    const r = await montar(true, undefined, GUARDADA, posta).por();
    assert.equal(r.status, estado);
    assert.match(await textoDe(r), texto);
  }
  const m = montar(true, undefined, GUARDADA);
  let leituras = 0;
  m.revogacoes.revogada = async () => ++leituras > 1;
  assert.equal((await m.por()).status, 401);
  assert.deepEqual([m.conferidas.length, m.postas, m.avisos], [1, [], ["painel_fotografia_por_por"]]);
});

test("o cliente do AGR lê o desfecho, e uma falha não é uma recusa", async () => {
  const pedidos: Request[] = [];
  const com = (estado: number, corpo: unknown) => fotografiaPeloAgr({
    agr: "http://agr", credencial: () => "x",
    buscar: (async (url: string, init: RequestInit) => (pedidos.push(new Request(url, init)), Response.json(corpo, { status: estado }))) as never,
  }).guardar(TENANT, "é/1", new Uint8Array([1, 2]), ENVIO);
  assert.deepEqual(await com(200, { outcome: "guardada", foto_ref: CHAVE }), GUARDADA);
  assert.deepEqual(await com(200, { outcome: "recusada", motivo: "pequena" }), { tipo: "recusada", motivo: "pequena" });
  assert.deepEqual(await com(429, {}), { tipo: "ocupado" });
  assert.deepEqual(await com(503, { outcome: "por_conferir", motivo: "sem_destino" }), { tipo: "sem_quem_confira" });
  for (const [estado, corpo] of [[503, {}], [503, null], [503, { motivo: "foto_por_ler" }], [401, {}], [200, { outcome: "outra" }], [200, null]] as const) {
    assert.deepEqual(await com(estado, corpo), { tipo: "indisponivel" });
  }
  const [r] = pedidos;
  assert.deepEqual(
    [r?.url, r?.headers.get("x-kamba-tenant"), r?.headers.get("idempotency-key"), r?.headers.get("x-kamba-interno"), r?.headers.get("x-kamba-sku")],
    ["http://agr/internal/painel/fotografia-do-produto", TENANT, ENVIO, "x", "%C3%A9%2F1"],
  );
  const semResposta = fotografiaPeloAgr({ agr: "http://agr", credencial: () => "x", buscar: (async () => { throw new Error("tempo"); }) as never });
  assert.deepEqual(await semResposta.guardar(TENANT, "arroz", new Uint8Array([1]), ENVIO), { tipo: "sem_resposta" });
  assert.deepEqual([...new Uint8Array(await (r as Request).arrayBuffer())], [1, 2]);
});
