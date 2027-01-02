/**
 * A página do Assistente e os botões dele (KAM-526), pela superfície HTTP.
 *
 * A `ConversaDoDono` é a **real**, sobre portas em memória que sabem que resposta mostrou que botão, em
 * que loja. A prova no AGR está em `services/agr/tests/test_botao_do_painel.py`, e o SQL dos dois lados
 * em `packages/core-ts/tests_bd/dono.bd.test.ts` e `db/tests_agr/test_botao_do_painel.py`.
 */

import assert from "node:assert/strict";
import { afterEach, describe, it } from "node:test";
import vm from "node:vm";

import type { DesfechoDoAgr } from "@kamba/core-ts/agr";
import type { AgentInvocation } from "@kamba/core-ts/chr";
import { ConversaDoDono, type PortasDaConversa } from "@kamba/core-ts/dono";

import { GUIAO_DO_ASSISTENTE, paginaDoAssistente } from "../src/painel/assistente.ts";
import { CanalEmMemoria } from "../src/painel/canal.ts";
import { ComercioEmMemoria } from "../src/painel/comercio.ts";
import { paginaDoCanal } from "../src/painel/pagina.ts";
import { rotasDoPainel, type OpcoesDoPainel } from "../src/painel/rotas.ts";
import { cunharSessao, novaSessao, RevogacoesEmMemoria } from "../src/painel/sessao.ts";

const TENANT_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const TENANT_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const CASO = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";
const CASO_B = "0b0b0b0b-0b0b-4b0b-8b0b-0b0b0b0b0b0b";
const CHAVE = new Uint8Array(32).fill(7);
const INICIO = new Date("2026-12-27T09:00:00.000Z");
const RESPOSTA = "77777777-7777-4777-8777-777777777777";
const BOTAO = "confirm:88888888-8888-4888-8888-888888888888";

function montar(sobre: Partial<OpcoesDoPainel> = {}) {
  const invocacoes: AgentInvocation[] = [];
  const estado = { agr: 200, desfecho: "executado" as DesfechoDoAgr, semCanal: false };
  const portas: PortasDaConversa = {
    contexto: async (t) =>
      estado.semCanal
        ? "sem_canal"
        : {
            contactId: `${t.slice(0, 8)}-0000-4000-8000-0000000000c1`,
            conversationId: `${t.slice(0, 8)}-0000-4000-8000-0000000000d1`,
            channelId: `${t.slice(0, 8)}-0000-4000-8000-0000000000e1`,
            vertical: "vendedor",
            modo: "bot",
          },
    gravar: async () => "x",
    mostrou: async (p) => p.tenantId === TENANT_A && p.replyId === RESPOSTA && p.botao === BOTAO,
    invocar: async (i) => {
      invocacoes.push(i);
      return { estado: estado.agr, desfecho: estado.desfecho };
    },
    ler: async () => [],
  };
  const app = rotasDoPainel({
    comercio: new ComercioEmMemoria(),
    canal: new CanalEmMemoria(),
    revogacoes: new RevogacoesEmMemoria(),
    casos: { porId: async (id) => ({ tenantId: id === CASO ? TENANT_A : TENANT_B, fase: "activo" }) },
    anelDaAssinatura: [CHAVE, null],
    conversa: { conversa: new ConversaDoDono(portas) },
    assistente: true,
    relogio: () => INICIO,
    ...sobre,
  });
  const cookie = (t: string) => `kamba_painel=${cunharSessao(novaSessao(t, t === TENANT_A ? CASO : CASO_B, INICIO), CHAVE)}`;
  const carregar = (corpo: unknown, tenant = TENANT_A, tipo = "application/json") =>
    app.request("/painel/conversa/botao", {
      method: "POST",
      headers: { cookie: cookie(tenant), "content-type": tipo },
      body: JSON.stringify(corpo),
    });
  const abrir = () => app.request("/painel/assistente", { headers: { cookie: cookie(TENANT_A) } });
  return { app, cookie, carregar, abrir, invocacoes, estado };
}

describe("KAM-526 — carregar num botão", () => {
  it("leva o botão e a resposta que o mostrou ao AGR, na loja da sessão", async () => {
    const m = montar();
    const r = await m.carregar({ resposta: RESPOSTA, botao: BOTAO, tenant_id: TENANT_B, contact_id: "x" });
    assert.equal(r.status, 200);
    assert.deepEqual(await r.json(), { ok: true });
    assert.equal(m.invocacoes.length, 1);
    assert.equal(m.invocacoes[0]?.tenant_id, TENANT_A);
    assert.equal(m.invocacoes[0]?.botao, BOTAO);
  });

  it("a sessão de outra loja com o botão desta leva 404, e nada chega ao AGR", async () => {
    const m = montar();
    const r = await m.carregar({ resposta: RESPOSTA, botao: BOTAO }, TENANT_B);
    assert.equal(r.status, 404);
    assert.deepEqual(await r.json(), { erro: "nao_encontrado" });
    assert.deepEqual(m.invocacoes, []);
  });

  it("diz cada falha com o seu código, sem correr o turno", async () => {
    const m = montar();
    assert.equal((await m.carregar({ resposta: "x", botao: BOTAO })).status, 400);
    assert.equal((await m.carregar({ resposta: RESPOSTA, botao: "outro" })).status, 404);
    // Um formulário de outra origem não manda JSON sem *preflight*.
    assert.equal((await m.carregar({ resposta: RESPOSTA, botao: BOTAO }, TENANT_A, "text/plain")).status, 400);
    m.estado.semCanal = true;
    const semCanal = await m.carregar({ resposta: RESPOSTA, botao: BOTAO });
    assert.equal(semCanal.status, 409);
    assert.deepEqual(await semCanal.json(), { erro: "sem_canal" });
    assert.deepEqual(m.invocacoes, []);
    m.estado.semCanal = false;
    m.estado.agr = 503;
    assert.equal((await m.carregar({ resposta: RESPOSTA, botao: BOTAO })).status, 502);
    m.estado.agr = 200;
    for (const [desfecho, status, erro] of [["descartado", 429, "ocupado"], ["entregue_ao_hnd", 409, "com_pessoa"]] as const) {
      m.estado.desfecho = desfecho;
      const r = await m.carregar({ resposta: RESPOSTA, botao: BOTAO });
      assert.deepEqual([r.status, await r.json()], [status, { erro }]);
      const escrita = await m.app.request("/painel/conversa", {
        method: "POST", headers: { cookie: m.cookie(TENANT_A), "content-type": "application/json" }, body: JSON.stringify({ texto: "ola" }),
      });
      assert.deepEqual([escrita.status, await escrita.json()], [status, { erro }]);
      assert.ok(GUIAO_DO_ASSISTENTE.includes(`${erro}: '`), "a página diz o que fazer");
    }
  });

  it("sem a flag, ou sem a conversa montada, as duas rotas dão 404", async () => {
    for (const sobre of [{ assistente: false }, { conversa: undefined }]) {
      const m = montar(sobre);
      assert.equal((await m.abrir()).status, 404);
      assert.equal((await m.carregar({ resposta: RESPOSTA, botao: BOTAO })).status, 404);
      assert.deepEqual(m.invocacoes, []);
    }
  });
});

describe("KAM-526 — a página", () => {
  afterEach(() => { delete process.env["KAMBA_ASSISTENTE_NO_PAINEL"]; });

  it("abre com o guião e o estilo debaixo do nonce, e só pede a fotografia se houver onde a guardar", async () => {
    const r = await montar().abrir();
    const html = await r.text();
    assert.equal(r.status, 200);
    const n = /script-src 'nonce-([0-9a-f]+)'/.exec(r.headers.get("content-security-policy") ?? "")?.[1];
    assert.ok(n !== undefined);
    assert.equal(html.split(`nonce="${n}"`).length - 1, 3);
    assert.ok(!html.includes('type="file"'));
    const comFoto = await (await montar({ foto: { foto: { enviar: async () => { throw new Error("x"); } } } }).abrir()).text();
    assert.ok(comFoto.includes('accept="image/jpeg,image/png"'));
  });

  it("o guião compila, e nunca põe texto como HTML", () => {
    assert.doesNotThrow(() => new vm.Script(GUIAO_DO_ASSISTENTE));
    assert.ok(!/innerHTML|outerHTML|insertAdjacentHTML|document\.write/.test(GUIAO_DO_ASSISTENTE));
  });

  it("KAM-659: a página não promete responder pelas vendas, e sem rede diz que a mensagem pode não ter seguido", () => {
    const html = paginaDoAssistente("n", true);
    assert.ok(!html.includes("Pergunte pelas vendas"));
    assert.ok(html.includes("só nas lojas que têm este serviço"));
    assert.ok(html.includes("a mensagem pode não ter seguido"));
    assert.ok(html.includes("!saida.dataset.porEnviar"), "uma leitura falhada não apaga o que se disse do envio");
  });

  it("o menu e a página «Canal» só ligam para ela com a flag", () => {
    const vista = { estado: "ativo", qualidade: null, escalao: null, nivel: null, visita: null, tectoPedidoMinor: null, porEntregar: null, avisos: [], restrito: false, aviso: null };
    const canal = (c: "painel" | "whatsapp"): string =>
      paginaDoCanal("n", vista as never, { owner_channel_wa: c === "whatsapp", canal: c } as never);
    assert.ok(!canal("painel").includes("/painel/assistente"));
    process.env["KAMBA_ASSISTENTE_NO_PAINEL"] = "ligada";
    for (const c of ["painel", "whatsapp"] as const) {
      const html = canal(c);
      assert.equal(html.split('href="/painel/assistente"').length - 1, 2, c);
      assert.ok(html.includes("aqui no painel</a>."), c);
    }
  });
});
