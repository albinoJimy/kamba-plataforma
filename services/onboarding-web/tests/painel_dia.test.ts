/**
 * O painel do dia e a confirmação de um pagamento nele (KAM-410), pela superfície HTTP.
 *
 * As contagens e a fila medem-se contra a base em `db/tests_entrada/test_painel_do_dia.py`, e a regra
 * da confirmação em `db/tests_agr/test_pagamento_no_painel.py`.
 */

import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import vm from "node:vm";

import { CanalEmMemoria } from "../src/painel/canal.ts";
import { ComercioEmMemoria, ComercioPorHttp, type Encomenda, type Resposta } from "../src/painel/comercio.ts";
import { PASSOS_DO_DIA, type EncomendaDoDia, type LeitorDoDia, type PainelDoDia } from "../src/painel/dia.ts";
import {
  GUIAO_DO_PAGAMENTO, pagamentoPeloAgr, ROTA_NO_AGR, TEXTOS_DA_SEGUNDA, textoDaDecisao,
  type Decisao, type Desfecho, type PagamentoDoPainel, type PedidoDeConfirmacao,
} from "../src/painel/pagamento.ts";
import { rotasDoPainel } from "../src/painel/rotas.ts";
import type { EntregaDaEncomenda } from "../src/painel/saida.ts";
import { cunharSessao, NOME_DO_COOKIE_DO_PAINEL, novaSessao, RevogacoesEmMemoria } from "../src/painel/sessao.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const VIZINHA = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const DONO = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";
const SEGREDO = new Uint8Array(32).fill(7);
const INICIO = new Date("2026-12-25T09:00:00.000Z");
const ORDEM = "11111111-1111-4111-8111-111111111111";
const DA_VIZINHA = "22222222-2222-4222-8222-222222222222";
const CHAVE = "7c1d5e3a-2b4f-4a6c-8d0e-1f2a3b4c5d6e";
const chaveNova = () => crypto.randomUUID();

const ENCOMENDA: Encomenda = {
  orderId: ORDEM, numeroPublico: "7K3M9QXA", estado: "pendente_confirmacao", totalMinor: 2_500_000n, currency: "AOA",
  criadoAt: "2026-12-24T23:30:00.000Z", contactId: "c",
  linhas: [
    { nome: "Vestido <azul>", qty: 2, precoMinor: 1_000_000n, cotada: false },
    { nome: "Cinto", qty: 10, precoMinor: 500_000n, cotada: true },
    { nome: "Embrulho", qty: 1, precoMinor: null, cotada: false },
  ],
};
const NA_FILA: EncomendaDoDia = {
  orderId: ORDEM, numeroPublico: "7K3M9QXA", estado: "paga", totalMinor: 2_500_000n, criadoAt: "2026-12-24T23:30:00.000Z",
  entregaModo: "levantamento", version: 3, entrega: null, prepara: true, cancelamentoPedido: false, preparacao: null,
  accao: "comecar", comUmColega: false,
};
const DIA: PainelDoDia = {
  dia: "2026-12-25", contagens: { encomendas: 7, pagas: 4, porPagar: 3, emPreparacao: 2 }, fila: [NA_FILA], haMais: false,
};
const DECIDIDO: Decisao = { decisao: "confirma", motivo: null, estado: "paga", segunda: null, numerario: false, incompletos: false };

class Dia implements LeitorDoDia {
  painel: Resposta<PainelDoDia> = { tipo: "ok", valor: DIA };
  readonly pedidos: string[] = [];
  async lerODia(tenantId: string): Promise<Resposta<PainelDoDia>> {
    this.pedidos.push(tenantId);
    return this.painel;
  }
}
class Pagamento implements PagamentoDoPainel {
  desfecho: Desfecho = { tipo: "decidido", ...DECIDIDO };
  readonly pedidos: PedidoDeConfirmacao[] = [];
  async confirmar(p: PedidoDeConfirmacao): Promise<Desfecho> {
    this.pedidos.push(p);
    return this.desfecho;
  }
}

function montar(dia: LeitorDoDia | undefined, pagamento: PagamentoDoPainel | undefined, encomenda: Encomenda = ENCOMENDA) {
  const revogacoes = new RevogacoesEmMemoria();
  const comercio = new ComercioEmMemoria();
  comercio.semear(TENANT, [], [encomenda]);
  comercio.semear(VIZINHA, [], [{ ...ENCOMENDA, orderId: DA_VIZINHA, numeroPublico: "9ZZZZZZZ" }]);
  const app = rotasDoPainel({
    comercio, dia, pagamento, revogacoes,
    canal: new CanalEmMemoria(),
    casos: { porId: async (id) => (id === DONO ? { tenantId: TENANT, fase: "activo" } : null) },
    anelDaAssinatura: [SEGREDO, null],
    relogio: () => INICIO,
  });
  return { app, revogacoes, comercio };
}

const SESSAO = novaSessao(TENANT, DONO, INICIO);
const COOKIE = `${NOME_DO_COOKIE_DO_PAINEL}=${cunharSessao(SESSAO, SEGREDO)}`;
const get = (caminho: string, cookie = COOKIE) => new Request(`http://127.0.0.1${caminho}`, { headers: { cookie } });
const DO_PAGAMENTO = `/painel/encomendas/${ORDEM}/pagamento`;
const post = (corpo: unknown, chave = chaveNova(), caminho = DO_PAGAMENTO, extra: Record<string, string> = {}) =>
  new Request(`http://127.0.0.1${caminho}`, {
    method: "POST",
    headers: { "content-type": "application/json", cookie: COOKIE, "idempotency-key": chave, ...extra },
    body: JSON.stringify(corpo),
  });
const VALOR = { valor: "25 000" };

async function paginaCom(muda: Partial<PainelDoDia>, pagamento: PagamentoDoPainel | undefined = new Pagamento()): Promise<string> {
  const d = new Dia();
  d.painel = { tipo: "ok", valor: { ...DIA, ...muda } };
  const r = await montar(d, pagamento).app.fetch(get("/painel/dia"));
  assert.equal(r.status, 200);
  return await r.text();
}

test("os cartões do dia e a fila, com o valor, o estado e a hora de Luanda", async () => {
  const pagina = await paginaCom({});
  assert.match(pagina, /25\/12\/2026, hora de Luanda/);
  assert.deepEqual([...pagina.matchAll(/<strong>(\d+)<\/strong><br>([^<]+)</g)].map((m) => [m[1], m[2]]), [
    ["7", "Encomendas de hoje"], ["4", "Pagas hoje"], ["3", "Por pagar agora"], ["2", "Em preparação agora"],
  ]);
  assert.match(pagina, new RegExp(`<a href="/painel/encomendas/${ORDEM}">7K3M9QXA</a>`));
  assert.match(pagina, /<strong>Paga<\/strong><br>25 000 Kz<br>Pedida a 25\/12\/2026 às 00:30/);
  assert.doesNotMatch(pagina, /class="aviso"|Um colega/);
  const outra = await paginaCom({
    contagens: { ...DIA.contagens, emPreparacao: null }, haMais: true,
    fila: [{ ...NA_FILA, comUmColega: true, preparacao: { estado: "em_conferencia", version: 2, atrasada: true } }],
  });
  assert.doesNotMatch(outra, /Em preparação agora/);
  assert.match(outra, /<strong>Paga, em conferência<\/strong>/);
  assert.match(outra, /Passou do prazo da loja/);
  assert.match(outra, /Um colega está a falar com este cliente/);
  assert.match(outra, /Mostram-se 1 encomendas/);
  assert.match(await paginaCom({ fila: [] }), /Nenhuma encomenda espera pela loja/);
});

test("cada passo do COM tem o seu botão ou a sua frase", async () => {
  const accoes = await readFile(new URL("../../com/src/dia/accao.ts", import.meta.url), "utf8");
  const doCom = [...accoes.split("ACCOES_DO_DIA = [")[1]!.split("] as const")[0]!.matchAll(/"([a-z_]+)"/g)].map((m) => m[1]!);
  assert.deepEqual(Object.keys(PASSOS_DO_DIA).sort(), doCom.sort());
  const com = async (muda: Partial<EncomendaDoDia>, pagamento?: PagamentoDoPainel) =>
    (await paginaCom({ fila: [{ ...NA_FILA, ...muda }] }, pagamento)).split("Da mais antiga")[1]!;
  const passo = (version: number, para: string) =>
    new RegExp(`data-accao="passo" data-encomenda="${ORDEM}" data-versao="${version}"><button type="submit" name="para" value="${para}"`);
  const preparada = (estado: string, version: number) => ({ preparacao: { estado, version, atrasada: false } });
  assert.match(await com({}), passo(0, "em_preparacao"));
  assert.match(await com({ accao: "conferir", ...preparada("em_preparacao", 1) }), passo(1, "em_conferencia"));
  assert.match(await com({ accao: "dar_por_pronta", ...preparada("em_conferencia", 2) }), passo(2, "pronta"));
  assert.match(await com({ accao: "entregar" }), /Entregue-a quando o cliente vier/);
  assert.match(await com({ accao: "entregar", entregaModo: "entrega" }), /Entregue-a ao cliente/);
  assert.match(await com({ accao: "responder_cancelamento" }), new RegExp(`href="/painel/encomendas/${ORDEM}">Responder ao pedido`));
  assert.match(await com({ accao: "resolver_falta" }), /href="\/painel\/preparacao">Resolver o artigo/);
  assert.match(await com({ accao: "esperar_segunda_pessoa" }), /Falta a segunda pessoa/);
  assert.match(await com({ accao: "esperar_verificacao" }), /verificado pela KAMBÁ/);
  assert.match(await com({ accao: "confirmacoes_paradas" }), /parou as confirmações de pagamento desta loja/);
  assert.match(await com({ accao: "confirmar_pagamento" }), new RegExp(`href="${DO_PAGAMENTO}">Confirmar o pagamento`));
  // Um passo que esta versão do painel não conhece não parte a página.
  assert.match(await com({ accao: "por_inventar" }), /Ver a encomenda/);
});

test("a entrega marca-se no dia, com os formulários da preparação, e só com ela ligada (KAM-408)", async () => {
  const pronta = { preparacao: { estado: "pronta", version: 4, atrasada: false }, entregaModo: "entrega" };
  const entrega = (estado: string, mais: Partial<EntregaDaEncomenda> = {}) => ({
    ...pronta,
    entrega: { estado, version: 5, saiuAt: "2026-12-25T08:00:00.000Z", prazoAt: "2026-12-25T12:00:00.000Z", atrasada: false, falhas: 0, motivo: null, novoDia: null, ...mais },
  });
  const com = async (muda: Partial<EncomendaDoDia>) =>
    (await paginaCom({ fila: [{ ...NA_FILA, ...muda }] })).split("Da mais antiga")[1]!.split("<script")[0]!;
  const botao = (versao: number, para: string, texto: string) =>
    new RegExp(`data-accao="entrega" data-encomenda="${ORDEM}" data-versao="${versao}">[^]*name="entrega" value="${para}"[^>]*>${texto}<`);
  const antes = process.env["COM_SAIDA_E_ENTREGA"];
  try {
    process.env["COM_SAIDA_E_ENTREGA"] = "1";
    assert.match(await com({ accao: "entregar", ...pronta }), botao(0, "em_transito", "Saiu para entrega"));
    assert.match(await com({ accao: "entregar", ...pronta, entregaModo: "levantamento" }), botao(0, "entregue", "Foi levantada"));
    const naRua = await com({ accao: "dizer_como_correu", estado: "aguarda_pagamento", ...entrega("em_transito") });
    assert.match(naRua, botao(5, "entregue", "Foi entregue"));
    assert.match(naRua, botao(5, "falhada", "Não foi possível entregar"));
    assert.match(naRua, /<strong>À espera de pagamento, a caminho<\/strong>/);
    assert.doesNotMatch(naRua, /Kz/, "por pagar, o valor não se diz");
    const falhada = await com({
      accao: "voltar_a_entregar", estado: "entrega_falhada", prepara: false,
      ...entrega("falhada", { falhas: 1, motivo: "cliente_ausente", novoDia: { dia: "2026-12-27", periodo: "manha" } }),
    });
    assert.match(falhada, botao(5, "em_transito", "Voltar a entregar"));
    assert.match(falhada, /O cliente escolheu 27\/12\/2026, de manhã/);
    assert.match(falhada, /data-porque="entrega_falhada" data-encomenda="[^"]+" data-versao="3"/);
    assert.match(falhada, /<strong>Entrega falhada<\/strong>/);
    assert.match(await com({ accao: "fechar_entrega", ...entrega("entregue") }), botao(5, "entregue", "Fechar a encomenda"));
    const porReceber = await com({ accao: "confirmar_pagamento", estado: "aguarda_pagamento", ...entrega("entregue") });
    assert.match(porReceber, /, entregue<\/strong>/);
    assert.match(porReceber, new RegExp(`href="${DO_PAGAMENTO}">Confirmar o pagamento`));

    process.env["COM_SAIDA_E_ENTREGA"] = "";
    assert.doesNotMatch(await com({ accao: "entregar", ...pronta }), /data-accao="entrega"/);
    const desligada = await com({ accao: "dizer_como_correu", ...entrega("em_transito") });
    assert.doesNotMatch(desligada, /data-accao="entrega"/);
    assert.match(desligada, /Ver a encomenda/);
  } finally {
    if (antes === undefined) delete process.env["COM_SAIDA_E_ENTREGA"];
    else process.env["COM_SAIDA_E_ENTREGA"] = antes;
  }
});

test("sem confirmar no painel, a fila manda ao WhatsApp", async () => {
  const d = new Dia();
  d.painel = { tipo: "ok", valor: { ...DIA, fila: [{ ...NA_FILA, accao: "confirmar_pagamento" }] } };
  const pagina = await (await montar(d, undefined).app.fetch(get("/painel/dia"))).text();
  assert.match(pagina, /pelo WhatsApp: escreva ao número da loja 7K3M9QXA e o valor/);
  assert.doesNotMatch(pagina, /\/pagamento"/);
});

test("o dia é o do tenant da sessão; desligado dá 404, e o COM em baixo 503", async () => {
  const d = new Dia();
  const { app } = montar(d, undefined);
  assert.equal((await app.fetch(get(`/painel/dia?tenant=${VIZINHA}`))).status, 200);
  assert.deepEqual(d.pedidos, [TENANT]);
  assert.equal((await app.fetch(get("/painel/dia", ""))).status, 401);
  assert.equal((await montar(undefined, undefined).app.fetch(get("/painel/dia"))).status, 404);
  d.painel = { tipo: "erro", erro: "UPSTREAM_DOWN" };
  const em_baixo = await app.fetch(get("/painel/dia"));
  assert.equal(em_baixo.status, 503);
  assert.match(await em_baixo.text(), /Não conseguimos abrir esta página agora/);
});

test("o detalhe da encomenda mostra as linhas, com o preço que o cliente aceitou", async () => {
  const pagina = await (await montar(undefined, undefined).app.fetch(get(`/painel/encomendas/${ORDEM}`))).text();
  assert.match(
    pagina,
    /<ul><li>2 × Vestido &lt;azul&gt;, 10 000 Kz cada<\/li><li>10 × Cinto, 5 000 Kz no total<\/li><li>1 × Embrulho<\/li><\/ul>/,
  );
});

test("a encomenda por pagar leva à confirmação, e só com ela ligada", async () => {
  const pagina = async (estado: Encomenda["estado"], p?: PagamentoDoPainel) =>
    (await montar(undefined, p, { ...ENCOMENDA, estado }).app.fetch(get(`/painel/encomendas/${ORDEM}`))).text();
  const ligacao = new RegExp(`href="${DO_PAGAMENTO}">Confirmar o pagamento`);
  assert.match(await pagina("aguarda_pagamento", new Pagamento()), ligacao);
  assert.doesNotMatch(await pagina("paga", new Pagamento()), ligacao);
  assert.doesNotMatch(await pagina("aguarda_pagamento"), ligacao);
});

test("por pagar, o valor não se lê na fila, na lista nem na encomenda; depois de paga, lê-se", async () => {
  const VALOR_A_VISTA = /25 ?000|10 000|5 000|2500000|Kz/;
  for (const [estado, porVer] of [["aguarda_pagamento", true], ["pendente_confirmacao", true], ["paga", false]] as const) {
    const d = new Dia();
    d.painel = { tipo: "ok", valor: { ...DIA, fila: [{ ...NA_FILA, estado, accao: "esperar_segunda_pessoa" }] } };
    const { app } = montar(d, undefined, { ...ENCOMENDA, estado, entrega: { zona: "Maianga", taxaMinor: 500_000n } });
    for (const caminho of ["/painel/dia", `/painel/encomendas?estado=${estado}`, `/painel/encomendas/${ORDEM}`]) {
      const pagina = await (await app.fetch(get(caminho))).text();
      assert.match(pagina, /7K3M9QXA/, caminho);
      (porVer ? assert.doesNotMatch : assert.match)(pagina, VALOR_A_VISTA, `${caminho} ${estado}`);
    }
  }
  const semODia = await (await montar(undefined, undefined).app.fetch(get(`/painel/encomendas/${ORDEM}`))).text();
  assert.match(semODia, VALOR_A_VISTA);
});

test("com uma parte recebida, o dono lê o que já confirmou, e nunca o total nem o que falta (KAM-510)", async () => {
  const parte = 250_000n; // de 2 500 000: faltam 22 500 Kz
  const dia = new Dia();
  dia.painel = { tipo: "ok", valor: { ...DIA, fila: [{ ...NA_FILA, estado: "aguarda_pagamento", accao: "confirmar_pagamento", recebidoMinor: parte }] } };
  const { app } = montar(dia, new Pagamento(), { ...ENCOMENDA, recebidoMinor: parte });
  for (const rota of ["/painel/dia", `/painel/encomendas/${ORDEM}`, DO_PAGAMENTO]) {
    const pagina = await (await app.fetch(get(rota))).text();
    assert.match(pagina, /Já confirmou 2.500 Kz desta encomenda\. Falta confirmar o resto\./, rota);
    assert.doesNotMatch(pagina, /2[25].?[05]00 Kz(?! desta)|25.000/, rota);
  }
  const sem = montar(new Dia(), new Pagamento());
  for (const rota of ["/painel/dia", `/painel/encomendas/${ORDEM}`, DO_PAGAMENTO]) {
    assert.doesNotMatch(await (await sem.app.fetch(get(rota))).text(), /Já confirmou/, rota);
  }
});

test("as datas da encomenda lêem-se com o dia primeiro (KAM-510)", async () => {
  const { app } = montar(new Dia(), new Pagamento());
  assert.match(await (await app.fetch(get(`/painel/encomendas/${ORDEM}`))).text(), /Data: 25\/12\/2026/);
  assert.match(await (await app.fetch(get("/painel/encomendas?estado=pendente_confirmacao"))).text(), /<td>25\/12\/2026<\/td>/);
});

test("a página do pagamento pede o valor e não diz o total", async () => {
  const pagina = await (await montar(undefined, new Pagamento()).app.fetch(get(DO_PAGAMENTO))).text();
  assert.match(pagina, /name="valor"/);
  assert.match(pagina, /7K3M9QXA/);
  assert.doesNotMatch(pagina, /25 ?000|2500000|10 000/);
});

test("a confirmação leva o que o dono escreveu, no tenant da sessão e com a chave dele", async () => {
  const p = new Pagamento();
  const { app } = montar(undefined, p);
  const r = await app.fetch(post({ ...VALOR, tenant_id: VIZINHA, numero_publico: "9ZZZZZZZ" }, CHAVE));
  assert.deepEqual([r.status, ((await r.json()) as { fim: boolean }).fim], [200, true]);
  assert.deepEqual(p.pedidos, [{ tenantId: TENANT, numeroPublico: "7K3M9QXA", valor: "25 000", chave: CHAVE }]);
  const repetida = await app.fetch(post({ ...VALOR }, CHAVE));
  assert.deepEqual([repetida.status, repetida.headers.get("idempotent-replayed"), p.pedidos.length], [200, "true", 1]);
  assert.equal((await app.fetch(post({ valor: "1" }, CHAVE))).status, 422);
});

test("a encomenda de outra loja não existe", async () => {
  const p = new Pagamento();
  const { app } = montar(undefined, p);
  const daVizinha = `/painel/encomendas/${DA_VIZINHA}/pagamento`;
  assert.equal((await app.fetch(get(daVizinha))).status, 404);
  assert.equal((await app.fetch(post(VALOR, chaveNova(), daVizinha))).status, 404);
  assert.deepEqual(p.pedidos, []);
});

test("o que não se decidiu não se guarda, e o mesmo pedido entra depois", async () => {
  const p = new Pagamento();
  const { app } = montar(undefined, p);
  for (const [tipo, estado, texto] of [
    ["indisponivel", 503, /Tente outra vez/],
    ["por_ligar", 503, /pelo WhatsApp/],
    ["valor_ilegivel", 400, /só o valor/],
    ["nao_encontrado", 409, /não tem um pagamento/],
    ["ja_pago", 409, /já está paga/],
    ["fechado", 409, /já não espera/],
  ] as const) {
    p.desfecho = { tipo };
    const r = await app.fetch(post(VALOR, CHAVE));
    assert.equal(r.status, estado, tipo);
    assert.match(((await r.json()) as { texto: string }).texto, texto);
  }
  p.desfecho = { tipo: "decidido", ...DECIDIDO, decisao: "rejeita", motivo: "valor_nao_bate" };
  const r = await app.fetch(post(VALOR, CHAVE));
  assert.deepEqual([r.status, ((await r.json()) as { fim: boolean }).fim], [200, false]);
});

test("o que não serve recusa-se antes do AGR", async () => {
  const p = new Pagamento();
  const { app, revogacoes } = montar(undefined, p);
  const pedidos: readonly (readonly [Request, number])[] = [
    [post({}), 400],
    [post({ valor: 25000 }), 400],
    [post({ valor: "2".repeat(41) }), 400],
    [post([VALOR]), 400],
    [post(VALOR, "chave-que-nao-e-um-uuid"), 400],
    [post(VALOR, chaveNova(), DO_PAGAMENTO, { "content-type": "text/plain" }), 400],
    [post(VALOR, chaveNova(), "/painel/encomendas/x/pagamento"), 404],
    [post(VALOR, chaveNova(), DO_PAGAMENTO, { cookie: "" }), 401],
  ];
  for (const [i, [pedido, estado]] of pedidos.entries()) assert.equal((await app.fetch(pedido)).status, estado, `caso ${i}`);
  const desligado = montar(undefined, undefined).app;
  for (const pedido of [get(DO_PAGAMENTO), post(VALOR)]) assert.equal((await desligado.fetch(pedido)).status, 404);
  await revogacoes.revogar(SESSAO);
  assert.equal((await app.fetch(post(VALOR))).status, 401);
  assert.deepEqual(p.pedidos, []);
});

test("cada decisão da base tem a sua frase, e nenhuma diz o valor", async () => {
  const errado = { decisao: "rejeita", motivo: "valor_nao_bate" };
  const casos: [Partial<Decisao>, RegExp][] = [
    [{}, /ficou confirmado/],
    [{ decisao: "parcial" }, /essa parte/],
    [{ decisao: "exige_segunda", segunda: "avisada" }, /pedimos à outra pessoa/],
    [{ decisao: "exige_segunda" }, /precisa também da confirmação/],
    [{ decisao: "retem" }, /verificação da KAMBÁ/],
    [{ decisao: "retem", numerario: true }, /Guarde o dinheiro/],
    [errado, /tem de dizer outra vez que pagou/],
    [{ ...errado, numerario: true }, /Conte o dinheiro/],
    [{ ...errado, incompletos: true }, /carregue outra vez/],
    [{ ...errado, incompletos: true, estado: "expirada" }, /só se confirma pelo valor inteiro/],
    [{ decisao: "rejeita", motivo: "valor_acima_do_dobro" }, /muito acima/],
    [{ decisao: "rejeita", motivo: "dono_em_espera" }, /nada mudou na encomenda\. Por segurança.*espera um dia/],
    [{ decisao: "rejeita", motivo: "confirmacoes_suspensas" }, /nada mudou na encomenda\. A KAMBÁ parou/],
    [{ decisao: "exige_segunda", segunda: "segunda_parada" }, /parou as confirmações dessa pessoa/],
    [{ decisao: "rejeita", motivo: "por_inventar" }, /^O pagamento não foi confirmado\.$/],
  ];
  for (const [muda, frase] of casos) {
    const texto = textoDaDecisao({ ...DECIDIDO, ...muda });
    assert.match(texto, frase);
    assert.doesNotMatch(texto, /\d/);
  }
  const agr = await readFile(new URL("../../agr/src/kamba_agr/tls/segunda_pessoa.py", import.meta.url), "utf8");
  const segundas = ["AVISADA", "POR_AVISAR", "FORA_DO_BOT", "SEM_NINGUEM", "SEGUNDA_PARADA"].map((n) => new RegExp(`^${n}: Final = "([a-z_]+)"`, "m").exec(agr)![1]!);
  assert.deepEqual(Object.keys(TEXTOS_DA_SEGUNDA).sort(), segundas.sort());
});

test("o cliente do AGR manda a credencial do painel e lê os códigos", async () => {
  const rota = await readFile(new URL("../../agr/src/kamba_agr/tls/pagamento_no_painel.py", import.meta.url), "utf8");
  assert.ok(rota.includes(`ROTA: Final = "${ROTA_NO_AGR}"`));
  const vistos: unknown[] = [];
  let resposta: () => Response = () => Response.json({ outcome: "decidido", ...DECIDIDO });
  const agr = pagamentoPeloAgr({
    agr: "http://agr:8000",
    credencial: () => "segredo",
    buscar: (async (url: string, init: RequestInit) => {
      vistos.push([url, new Headers(init.headers).get("x-kamba-interno"), JSON.parse(String(init.body))]);
      return resposta();
    }) as typeof fetch,
  });
  const pedido = { tenantId: TENANT, numeroPublico: "7K3M9QXA", valor: "25 000", chave: CHAVE };
  assert.deepEqual(await agr.confirmar(pedido), { tipo: "decidido", ...DECIDIDO });
  assert.deepEqual(vistos, [
    [`http://agr:8000${ROTA_NO_AGR}`, "segredo", { tenant_id: TENANT, numero_publico: "7K3M9QXA", valor: "25 000", chave: CHAVE }],
  ]);
  for (const [estado, corpo, tipo] of [
    [200, { outcome: "ja_pago" }, "ja_pago"],
    [200, { outcome: "decidido" }, "indisponivel"],
    [200, { outcome: "outra" }, "indisponivel"],
    [200, null, "indisponivel"],
    [400, { outcome: "corpo_invalido", error_code: "valor" }, "valor_ilegivel"],
    [400, { outcome: "corpo_invalido", error_code: "chave" }, "indisponivel"],
    [503, { outcome: "painel_por_ligar" }, "por_ligar"],
  ] as const) {
    resposta = () => Response.json(corpo, { status: estado });
    assert.deepEqual(await agr.confirmar(pedido), { tipo }, JSON.stringify(corpo));
  }
  resposta = () => { throw new Error("sem rede"); };
  assert.deepEqual(await agr.confirmar(pedido), { tipo: "indisponivel" });
});

test("o cliente do COM lê o dia e as linhas, com o dinheiro como inteiro", async () => {
  const vistos: string[] = [];
  const com = new ComercioPorHttp("http://com:3002", "x", async (url) => {
    const { pathname } = new URL(url);
    vistos.push(pathname);
    return Response.json({
      tipo: "ok",
      valor: pathname.endsWith("day-board")
        ? { ...DIA, fila: [{ ...NA_FILA, totalMinor: "2500000", recebidoMinor: "250000" }] }
        : {
            ...ENCOMENDA, totalMinor: "2500000", recebidoMinor: "250000",
            linhas: [
              { sku: "s", nome: "Vestido <azul>", qty: 2, precoMinor: "1000000", precoTipo: "fixo", origemPreco: "catalogo" },
              { sku: "c", nome: "Cinto", qty: 10, precoMinor: "500000", precoTipo: "sob_consulta", origemPreco: "cotacao_dono" },
            ],
          },
    });
  });
  const a = { id: DONO, traceId: "t" };
  assert.deepEqual(await com.lerODia(TENANT, a), { tipo: "ok", valor: { ...DIA, fila: [{ ...NA_FILA, recebidoMinor: 250_000n }] } });
  const r = await com.obterEncomenda(TENANT, a, ORDEM);
  assert.ok(r.tipo === "ok");
  assert.equal(r.valor.recebidoMinor, 250_000n);
  // O `sku` serve a correcção (KAM-411), e a página não o mostra.
  assert.deepEqual(r.valor.linhas, [{ sku: "s", ...ENCOMENDA.linhas![0] }, { sku: "c", ...ENCOMENDA.linhas![1] }]);
  assert.deepEqual(vistos, ["/internal/day-board", "/internal/get-order"]);
});

test("o guião guarda a chave sem resposta e muda-a depois de uma", async () => {
  const chaves: string[] = [];
  const respostas = [() => { throw new Error("sem rede"); }, () => ({ status: 503, json: async () => ({}) }),
    // Um 200 que não se lê: o dono não soube o que ficou decidido, e a chave não muda.
    () => ({ status: 200, json: async () => { throw new Error("cortado"); } }),
    () => ({ status: 200, json: async () => ({ texto: "não bate", fim: false }) }), () => ({ status: 200, json: async () => ({ texto: "ok", fim: true }) })];
  let enviar: (ev: { preventDefault(): void }) => Promise<void> = async () => {};
  const campo = { value: "25 000", disabled: false };
  const botao = { disabled: false };
  const saida = { textContent: "" };
  const formulario = {
    elements: { valor: campo },
    querySelector: (s: string) => (s === "button" ? botao : saida),
    addEventListener: (_: string, f: typeof enviar) => { enviar = f; },
  };
  let n = 0;
  const guardado = new Map<string, string>();
  vm.runInNewContext(GUIAO_DO_PAGAMENTO, {
    document: { querySelectorAll: () => [formulario] },
    window: { location: { pathname: DO_PAGAMENTO } },
    sessionStorage: {
      getItem: (k: string) => guardado.get(k) ?? null,
      setItem: (k: string, v: string) => guardado.set(k, v),
      removeItem: (k: string) => guardado.delete(k),
    },
    crypto: { randomUUID: () => `chave-${(n += 1)}` },
    fetch: async (_url: string, init: { headers: Record<string, string> }) => {
      chaves.push(init.headers["idempotency-key"]!);
      return respostas.shift()!();
    },
  });
  for (let i = 0; i < 5; i += 1) await enviar({ preventDefault() {} });
  assert.deepEqual(chaves, ["chave-1", "chave-1", "chave-1", "chave-1", "chave-2"]);
  assert.deepEqual([saida.textContent, campo.disabled, botao.disabled], ["ok", true, true]);
});

test("o menu só mostra o dia com a flag ligada", async () => {
  const antes = process.env["COM_PAINEL_DO_DIA"];
  try {
    for (const [valor, mostra] of [["", false], ["1", true]] as const) {
      process.env["COM_PAINEL_DO_DIA"] = valor;
      assert.equal((await paginaCom({})).includes('<a href="/painel/dia">Hoje'), mostra);
    }
  } finally {
    if (antes === undefined) delete process.env["COM_PAINEL_DO_DIA"];
    else process.env["COM_PAINEL_DO_DIA"] = antes;
  }
});
