/**
 * Os avisos ao dono na página «Encomendas» do painel (KAM-434), pela superfície HTTP.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import { type AvisoAoDono, type AvisosAoDono, type LeitorDosAvisosAoDono } from "../src/painel/avisos_ao_dono.ts";
import { CanalEmMemoria } from "../src/painel/canal.ts";
import { ComercioEmMemoria } from "../src/painel/comercio.ts";
import { rotasDoPainel } from "../src/painel/rotas.ts";
import { NOME_DO_COOKIE_DO_PAINEL, RevogacoesEmMemoria, cunharSessao, novaSessao } from "../src/painel/sessao.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const DONO = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";
const SEGREDO = new Uint8Array(32).fill(7);
const INICIO = new Date("2026-12-24T09:00:00.000Z");
const COOKIE = `${NOME_DO_COOKIE_DO_PAINEL}=${cunharSessao(novaSessao(TENANT, DONO, INICIO), SEGREDO)}`;
const ENCOMENDA: AvisoAoDono = {
  tipo: "order.created", motivo: "janela_fechada", criadoAt: "2026-12-23T23:30:00.000Z",
  orderId: "11111111-1111-4111-8111-111111111111", numeroPublico: "ES<00001",
};
const STOCK: AvisoAoDono = { tipo: "stock.low", motivo: "janela_fechada", criadoAt: "2026-12-24T08:00:00.000Z", orderId: null, numeroPublico: null };
const NADA: AvisosAoDono = { haDono: true, porDar: [], incertos: [] };

async function pagina(avisosAoDono: LeitorDosAvisosAoDono | undefined): Promise<string> {
  const app = rotasDoPainel({
    comercio: new ComercioEmMemoria(),
    avisosAoDono,
    canal: new CanalEmMemoria(),
    revogacoes: new RevogacoesEmMemoria(),
    casos: { porId: async (id) => (id === DONO ? { tenantId: TENANT, fase: "activo" } : null) },
    anelDaAssinatura: [SEGREDO, null],
    relogio: () => INICIO,
  });
  const r = await app.fetch(new Request("http://127.0.0.1/painel/encomendas", { headers: { cookie: COOKIE } }));
  assert.equal(r.status, 200);
  return await r.text();
}
const com = (a: Partial<AvisosAoDono>): LeitorDosAvisosAoDono => ({
  avisosAoDono: async (tenant) => {
    assert.equal(tenant, TENANT);
    return { ...NADA, ...a };
  },
});

test("sem a flag, ou sem nada por dizer, a página fica como estava", async () => {
  assert.equal(await pagina(undefined).then((h) => /data-avisos|class="aviso"/.test(h)), false);
  assert.doesNotMatch(await pagina(com({})), /data-avisos|class="aviso"/);
});

test("o que está por receber leva a encomenda, o dia de Luanda e como o receber", async () => {
  const html = await pagina(com({ porDar: [ENCOMENDA, STOCK] }));
  assert.match(html, /data-avisos="por-dar"/);
  assert.match(html, /Nova encomenda <a href="\/painel\/encomendas\/11111111-1111-4111-8111-111111111111">ES&lt;00001<\/a>, 24\/12\/2026/);
  assert.match(html, /<a href="\/painel\/produtos">Stock baixo<\/a>/);
  assert.match(html, /Escreva-lhe «olá»/);
  assert.doesNotMatch(html, /sem-contacto|incertos/);
});

test("com a conversa do dono num colega, não lhe manda escrever «olá»", async () => {
  const html = await pagina(com({ porDar: [{ ...ENCOMENDA, motivo: "dono_fora_do_assistente" }] }));
  assert.match(html, /está com um colega/);
  assert.doesNotMatch(html, /«olá»/);
});

test("sem o contacto do dono diz que falta, e não manda escrever", async () => {
  const html = await pagina(com({ haDono: false, porDar: [ENCOMENDA] }));
  assert.match(html, /data-avisos="sem-contacto">Falta o contacto do dono/);
  assert.match(html, /data-avisos="por-dar"/);
  assert.doesNotMatch(html, /«olá»/);
});

test("o que talvez não tenha chegado mostra-se à parte", async () => {
  const html = await pagina(com({ incertos: [ENCOMENDA] }));
  assert.match(html, /data-avisos="incertos"><p>Avisos que podem não ter chegado/);
  assert.doesNotMatch(html, /por-dar/);
});

test("a base em baixo não tira a lista das encomendas", async () => {
  const html = await pagina({ avisosAoDono: async () => { throw new Error("base em baixo"); } });
  assert.match(html, /Não foi possível ver se há avisos/);
  assert.match(html, /name="estado"/);
});

test("o cliente a quem ninguém respondeu aparece sem ligação: não há página onde o resolver (KAM-447)", async () => {
  const html = await pagina(com({ porDar: [{ ...STOCK, tipo: "conversation.handoff_blocked" }] }));
  assert.match(html, /Cliente à espera de uma pessoa/);
  assert.doesNotMatch(html, /<a [^>]*>Cliente à espera de uma pessoa/);
});

test("KAM-441: a mudança no número leva à página do canal, e a que não saiu diz que não saiu", async () => {
  const numero: AvisoAoDono = { tipo: "channel.updated", motivo: "nao_saiu", criadoAt: "2026-12-24T08:00:00.000Z", orderId: null, numeroPublico: null };
  const html = await pagina(com({ porDar: [numero] }));
  assert.match(html, /<a href="\/painel\/canal">Mudança no número de WhatsApp da loja<\/a>/);
});
