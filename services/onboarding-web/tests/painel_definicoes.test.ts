/**
 * A página «Definições da loja» do painel (KAM-425), pela superfície HTTP.
 */

import assert from "node:assert/strict";
import { test } from "node:test";
import vm from "node:vm";

import { CATALOGO, type DefinicaoDaLoja, type Definicao } from "@kamba/core-ts/definicoes";

import { CanalEmMemoria } from "../src/painel/canal.ts";
import { ComercioEmMemoria, ComercioPorHttp, type Actor, type Resposta } from "../src/painel/comercio.ts";
import {
  type AlteracaoDeDefinicao,
  corpoDasDefinicoes,
  type DefinicoesDoPainel,
  GUIAO_DAS_DEFINICOES,
  TEXTOS,
  assuntoDa,
} from "../src/painel/definicoes.ts";
import { MetricasDoPainel } from "../src/painel/metricas.ts";
import { rotasDoPainel } from "../src/painel/rotas.ts";
import { NOME_DO_COOKIE_DO_PAINEL, RevogacoesEmMemoria, cunharSessao, novaSessao } from "../src/painel/sessao.ts";

const TENANT_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const TENANT_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const CASO_A = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";
const SEGREDO = new Uint8Array(32).fill(7);
const INICIO = new Date("2026-12-22T09:00:00.000Z");
const CHAVE = "atendimento.silencio_dono_min";

/** O COM de duplo: um valor por tenant, com o conflito de versão. */
class Duplo implements DefinicoesDoPainel {
  readonly pedidos: { tenantId: string; actor: string; alteracao?: AlteracaoDeDefinicao }[] = [];
  readonly porTenant = new Map<string, DefinicaoDaLoja>([[TENANT_B, this.uma(99, 3)]]);
  erro: string | null = null;

  uma(valor: number, versao: number): DefinicaoDaLoja {
    return { chave: CHAVE, valor, versao, daLoja: versao > 0, foraDoCatalogo: false };
  }

  de(tenantId: string): DefinicaoDaLoja {
    return this.porTenant.get(tenantId) ?? this.uma(30, 0);
  }

  async listarDefinicoes(tenantId: string, a: Actor): Promise<Resposta<readonly DefinicaoDaLoja[]>> {
    this.pedidos.push({ tenantId, actor: a.id });
    return this.erro === null ? { tipo: "ok", valor: [this.de(tenantId)] } : { tipo: "erro", erro: this.erro };
  }

  async alterarDefinicao(tenantId: string, a: Actor, x: AlteracaoDeDefinicao): Promise<Resposta<DefinicaoDaLoja>> {
    this.pedidos.push({ tenantId, actor: a.id, alteracao: x });
    if (this.erro !== null) return { tipo: "erro", erro: this.erro };
    const antes = this.de(tenantId);
    if (antes.versao !== x.versao) return { tipo: "conflito", valor: antes };
    const depois = this.uma(x.valor === null ? 30 : Number(x.valor), x.versao + 1);
    this.porTenant.set(tenantId, depois);
    return { tipo: "ok", valor: depois };
  }
}

function montar(definicoes: DefinicoesDoPainel | undefined = new Duplo()) {
  const metricas = new MetricasDoPainel();
  const revogacoes = new RevogacoesEmMemoria();
  const app = rotasDoPainel({
    comercio: new ComercioEmMemoria(),
    canal: new CanalEmMemoria(),
    revogacoes,
    metricas,
    casos: { porId: async (id) => (id === CASO_A ? { tenantId: TENANT_A, fase: "activo" } : null) },
    anelDaAssinatura: [SEGREDO, null],
    relogio: () => INICIO,
    ...(definicoes === undefined ? {} : { definicoes }),
  });
  return { app, metricas, revogacoes };
}

const SESSAO = novaSessao(TENANT_A, CASO_A, INICIO);
const COOKIE = `${NOME_DO_COOKIE_DO_PAINEL}=${cunharSessao(SESSAO, SEGREDO)}`;

let n = 0;
function patch(corpo: unknown, extra: Record<string, string> = {}, chave = CHAVE): Request {
  n += 1;
  return new Request(`http://127.0.0.1/painel/definicoes/${encodeURIComponent(chave)}`, {
    method: "PATCH",
    headers: { "content-type": "application/json", cookie: COOKIE, "idempotency-key": `chave-definicao-${n}-0000`, ...extra },
    body: JSON.stringify(corpo),
  });
}

const get = (cookie = COOKIE) => new Request("http://127.0.0.1/painel/definicoes", { headers: { cookie } });

test("a página mostra o valor da loja, os limites e o valor inicial, e só do tenant da sessão", async () => {
  const d = new Duplo();
  const r = await montar(d).app.fetch(get());
  assert.equal(r.status, 200);
  const corpo = await r.text();
  assert.match(corpo, /min="5" max="240" value="30"/);
  assert.match(corpo, /Entre 5 e 240 minutos\. Valor inicial: 30 minutos\./);
  assert.match(corpo, /data-versao="0"/);
  assert.doesNotMatch(corpo, /value="99"/);
  assert.deepEqual(d.pedidos, [{ tenantId: TENANT_A, actor: CASO_A }]);
});

test("cada definição do catálogo tem textos, e cada opção tem nome", () => {
  for (const d of CATALOGO) {
    assert.ok((TEXTOS[d.chave]?.titulo ?? "") !== "" && (TEXTOS[d.chave]?.ajuda ?? "") !== "", d.chave);
    if (d.tipo === "escolha") for (const o of d.opcoes) assert.ok(TEXTOS[d.chave]?.opcoes?.[o], `${d.chave}: ${o}`);
  }
});

test("KAM-648: as definições vêm por assunto, e cada linha do índice leva ao seu", () => {
  for (const d of CATALOGO) assert.ok(assuntoDa(d.chave), `${d.chave} não tem assunto`);
  const ligadas = Object.fromEntries(CATALOGO.flatMap((d) => TEXTOS[d.chave]?.flags ?? []).map((f) => [f, f.startsWith("COM_") ? "1" : "ligada"]));
  const itens = CATALOGO.map((d): DefinicaoDaLoja => ({ chave: d.chave, valor: d.omissao, versao: 0, daLoja: false, foraDoCatalogo: false }));
  const corpo = corpoDasDefinicoes(itens, CATALOGO, ligadas);
  const indice = [...corpo.matchAll(/<a href="#([a-z]+)">/g)].map((m) => m[1]);
  assert.deepEqual(indice, [...corpo.matchAll(/<section id="([a-z]+)">/g)].map((m) => m[1]));
  assert.equal(indice.length, 7);
  assert.equal(corpo.match(/<form /g)?.length, CATALOGO.length, "nenhuma se perdeu nem se repetiu");
  // Uma loja com um só assunto não precisa de índice.
  assert.doesNotMatch(corpoDasDefinicoes(itens.slice(0, 1), CATALOGO, {}), /<nav/);
});

test("a página desenha as três formas, avisa do valor que deixou de caber e omite o que o COM não conhece", () => {
  const catalogo: readonly Definicao[] = [
    { chave: "ensaio.ligado", tipo: "booleano", omissao: false },
    { chave: "ensaio.modo", tipo: "escolha", omissao: "manual", opcoes: ["manual", "automatico"] },
    { chave: "ensaio.nova", tipo: "booleano", omissao: false },
  ];
  const corpo = corpoDasDefinicoes(
    [
      { chave: "ensaio.ligado", valor: true, versao: 2, daLoja: true, foraDoCatalogo: false },
      { chave: "ensaio.modo", valor: "manual", versao: 1, daLoja: false, foraDoCatalogo: true },
    ],
    catalogo,
  );
  assert.match(corpo, /<option value="sim" selected>Sim<\/option><option value="nao">Não<\/option>/);
  assert.match(corpo, /<option value="manual" selected>/);
  assert.equal(corpo.match(/deixou de ser permitido/g)?.length, 1);
  assert.doesNotMatch(corpo, /ensaio\.nova/);
});

test("gravar leva o dono e a versão lida; o conflito dá 409 com o valor em vigor; repor manda nulo", async () => {
  const d = new Duplo();
  const { app, metricas } = montar(d);
  const r = await app.fetch(patch({ valor: 60, versao: 0 }));
  assert.equal(r.status, 200);
  assert.deepEqual(await r.json(), { definicao: d.uma(60, 1) });
  assert.deepEqual(d.pedidos.at(-1), { tenantId: TENANT_A, actor: CASO_A, alteracao: { chave: CHAVE, valor: 60, versao: 0 } });

  const velha = await app.fetch(patch({ valor: 90, versao: 0 }));
  assert.equal(velha.status, 409);
  assert.deepEqual(await velha.json(), { erro: "conflito", definicao: d.uma(60, 1) });
  assert.equal(metricas.valor("definicao_gravar", "conflito"), 1);

  assert.equal((await app.fetch(patch({ valor: null, versao: 1 }))).status, 200);
  assert.equal(d.pedidos.at(-1)?.alteracao?.valor, null);
});

test("a mesma `Idempotency-Key` grava uma vez, e com outro corpo é recusada", async () => {
  const d = new Duplo();
  const { app } = montar(d);
  const chave = { "idempotency-key": "chave-definicao-repetida-0000" };
  assert.equal((await app.fetch(patch({ valor: 60, versao: 0 }, chave))).status, 200);
  const repetida = await app.fetch(patch({ valor: 60, versao: 0 }, chave));
  assert.equal(repetida.status, 200);
  assert.equal(repetida.headers.get("idempotent-replayed"), "true");
  assert.equal(d.pedidos.length, 1);
  assert.equal((await app.fetch(patch({ valor: 61, versao: 0 }, chave))).status, 422);
});

test("o que não serve recusa-se antes do COM", async () => {
  const d = new Duplo();
  const { app } = montar(d);
  const casos: readonly (readonly [Request, number])[] = [
    [patch({ valor: 4, versao: 0 }), 400],
    [patch({ valor: 241, versao: 0 }), 400],
    [patch({ valor: "60", versao: 0 }), 400],
    [patch({ versao: 0 }), 400],
    [patch({ valor: 60 }), 400],
    [patch({ valor: 60, versao: -1 }), 400],
    [patch([1]), 400],
    [patch({ valor: 60, versao: 0, lixo: "x".repeat(5000) }), 400],
    [patch({ valor: 60, versao: 0 }, { "idempotency-key": "x" }), 400],
    [patch({ valor: 60, versao: 0 }, { "content-type": "text/plain" }), 415],
    [patch({ valor: 60, versao: 0 }, {}, "atendimento.nada"), 404],
    [patch({ valor: 60, versao: 0 }, { cookie: "" }), 401],
  ];
  for (const [i, [pedido, estado]] of casos.entries()) assert.equal((await app.fetch(pedido)).status, estado, `caso ${i}`);
  assert.equal((await app.fetch(get(""))).status, 401);
  assert.deepEqual(d.pedidos, []);
});

test("sessão revogada não lê nem grava; flag desligada e COM em baixo dão 503", async () => {
  const d = new Duplo();
  const m = montar(d);
  await m.revogacoes.revogar(SESSAO);
  assert.equal((await m.app.fetch(patch({ valor: 60, versao: 0 }))).status, 401);
  assert.deepEqual(d.pedidos, []);

  const semFlag = rotasSemDefinicoes();
  assert.equal((await semFlag.fetch(get())).status, 503);
  assert.equal((await semFlag.fetch(patch({ valor: 60, versao: 0 }))).status, 503);

  const embaixo = new Duplo();
  embaixo.erro = "UPSTREAM_DOWN";
  const { app } = montar(embaixo);
  assert.equal((await app.fetch(get())).status, 503);
  assert.equal((await app.fetch(patch({ valor: 60, versao: 0 }))).status, 503);
});

test("KAM-400: um meio de pagamento sem conta dá 404, e o mesmo pedido volta a tentar", async () => {
  const d = new Duplo();
  d.erro = "NOT_FOUND";
  const { app, metricas } = montar(d);
  const ligar = () => patch({ valor: true, versao: 0 }, { "idempotency-key": "ligar-o-meio-0001" }, "pagamento.numerario_loja");
  const r = await app.fetch(ligar());
  assert.deepEqual([r.status, await r.json()], [404, { erro: "nao_encontrado" }]);
  assert.equal(metricas.valor("definicao_gravar", "nao_encontrado"), 1);
  assert.equal((await app.fetch(ligar())).status, 404);
  assert.equal(d.pedidos.length, 2);
  assert.match(GUIAO_DAS_DEFINICOES, /Falta a conta de recebimento deste meio/);
});

function rotasSemDefinicoes() {
  return rotasDoPainel({
    comercio: new ComercioEmMemoria(),
    canal: new CanalEmMemoria(),
    revogacoes: new RevogacoesEmMemoria(),
    casos: { porId: async () => ({ tenantId: TENANT_A, fase: "activo" }) },
    anelDaAssinatura: [SEGREDO, null],
    relogio: () => INICIO,
  });
}

test("o cliente do COM: o tenant vai no cabeçalho, e a flag desligada lá (501) é indisponível", async () => {
  const vistos: { url: string; tenant: string | null; corpo: Record<string, unknown> }[] = [];
  let resposta: () => Response = () =>
    Response.json({ tipo: "ok", valor: { itens: [{ chave: CHAVE, valor: 60, versao: 1, daLoja: true, foraDoCatalogo: false }] } });
  const com = new ComercioPorHttp("http://com:3002", "x", async (url, init) => {
    vistos.push({ url, tenant: new Headers(init.headers).get("x-kamba-tenant"), corpo: JSON.parse(String(init.body)) });
    return resposta();
  });
  const a = { id: CASO_A, traceId: "t" };
  const lida = await com.listarDefinicoes(TENANT_A, a);
  assert.equal(lida.tipo === "ok" ? lida.valor[0]?.valor : null, 60);
  resposta = () => Response.json({ tipo: "erro", erro: "NOT_IMPLEMENTED" }, { status: 501 });
  assert.deepEqual(await com.alterarDefinicao(TENANT_A, a, { chave: CHAVE, valor: null, versao: 1 }), {
    tipo: "erro",
    erro: "UPSTREAM_DOWN",
  });
  assert.deepEqual(vistos.map((v) => [v.url, v.tenant]), [
    ["http://com:3002/internal/store-settings", TENANT_A],
    ["http://com:3002/internal/update-store-setting", TENANT_A],
  ]);
  assert.equal(vistos[1]?.corpo["valor"], null);
});

test("o menu só mostra as definições com a flag ligada", async () => {
  const antes = process.env["KAMBA_DEFINICOES_DA_LOJA"];
  const { app } = montar();
  const menu = async () => (await (await app.request(get())).text()).includes('<a href="/painel/definicoes">');
  try {
    delete process.env["KAMBA_DEFINICOES_DA_LOJA"];
    assert.equal(await menu(), false);
    process.env["KAMBA_DEFINICOES_DA_LOJA"] = "ligada";
    assert.equal(await menu(), true);
  } finally {
    if (antes === undefined) delete process.env["KAMBA_DEFINICOES_DA_LOJA"];
    else process.env["KAMBA_DEFINICOES_DA_LOJA"] = antes;
  }
});

test("o guião compila", () => {
  assert.doesNotThrow(() => new vm.Script(GUIAO_DAS_DEFINICOES));
});

test("uma definição só se mostra com a flag de que depende ligada (KAM-438, KAM-393, KAM-398, KAM-406, KAM-399, KAM-413)", () => {
  const itens = CATALOGO.map(
    (d): DefinicaoDaLoja => ({ chave: d.chave, valor: d.omissao, versao: 0, daLoja: false, foraDoCatalogo: false }),
  );
  const pagina = (ambiente: Record<string, string>): string => String(corpoDasDefinicoes(itens, CATALOGO, ambiente));
  // Entre aspas: `carrinho.lembrar` é o começo de `carrinho.lembrar_apos_min`.
  for (const [flags, chaves] of [
    [["KAMBA_LEMBRETES"], ["lembretes.marcacao", "lembretes.marcacao_antecedencia_h"]],
    [["KAMBA_CARRINHO_GUARDADO"], ["carrinho.guardar_dias"]],
    [["KAMBA_CARRINHO_GUARDADO", "KAMBA_LEMBRETE_DO_CARRINHO"], ["carrinho.lembrar", "carrinho.lembrar_apos_min"]],
    [["KAMBA_SUGESTOES"], ["carrinho.sugerir"]],
    [["KAMBA_IDENTIFICACAO_DO_CLIENTE"], ["cliente.pedir_segundo_contacto", "cliente.pedir_email", "cliente.pedir_observacoes", "cliente.exigir_nif"]],
    [
      ["KAMBA_REVISAO_DA_ENCOMENDA"],
      ["transferencia", "multicaixa_express", "numerario_loja", "numerario_entrega"].map((m) => `reserva.prazo_${m}_min`),
    ],
    [
      ["COM_PREPARACAO"],
      ["encomendas.conferencia", "encomendas.preparacao_prazo_h", "encomendas.falta_seguir", "encomendas.falta_reembolso"],
    ],
    [["COM_CANCELAMENTO"], ["encomendas.cancelar_paga"]],
    [
      ["COM_PREPARACAO", "COM_SAIDA_E_ENTREGA"],
      ["entregas.transito_prazo_h", "entregas.periodo_manha", "entregas.periodo_tarde", "entregas.periodo_noite"],
    ],
  ] as const) {
    const todas = Object.fromEntries(flags.map((f) => [f, f.startsWith("COM_") ? "1" : "ligada"]));
    for (const chave of chaves) {
      assert.ok(pagina(todas).includes(`"${chave}"`), chave);
      for (const falta of flags) {
        assert.ok(!pagina({ ...todas, [falta]: "" }).includes(`"${chave}"`), `${chave} sem ${falta}`);
      }
    }
  }
  assert.ok(pagina({}).includes(CHAVE));
});
