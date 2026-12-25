/**
 * A página «Segunda pessoa» do painel (KAM-433), pela superfície HTTP. O registo contra a base
 * mede-se em `packages/core-ts/tests_bd/segunda_pessoa.bd.test.ts`.
 */

import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { test } from "node:test";
import vm from "node:vm";

import { MetricasDoPainel } from "../src/painel/metricas.ts";
import { rotasDoPainel, type OpcoesDoPainel } from "../src/painel/rotas.ts";
import {
  GUIAO_DA_SEGUNDA_PESSOA,
  novoCodigo,
  resumoDoCodigo,
  type EstadoDaSegundaPessoa,
  type SegundaPessoaDoPainel,
} from "../src/painel/segunda_pessoa.ts";
import { cunharSessao, NOME_DO_COOKIE_DO_PAINEL, novaSessao, RevogacoesEmMemoria } from "../src/painel/sessao.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const CASO = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";
const PESSOA = "0b0b0b0b-0b0b-4b0b-8b0b-0b0b0b0b0b0b";
const OUTRA = "0d0d0d0d-0d0d-4d0d-8d0d-0d0d0d0d0d0d";
const CHAVE = new Uint8Array(32).fill(7);
const AGORA = new Date("2026-12-24T09:00:00.000Z");
const PRAZO = new Date("2026-12-27T09:30:00.000Z");
const SESSAO = novaSessao(TENANT, CASO, AGORA);
const COOKIE = `${NOME_DO_COOKIE_DO_PAINEL}=${cunharSessao(SESSAO, CHAVE)}`;

function montar(visto: Pick<EstadoDaSegundaPessoa, "pessoas" | "pedido"> & Partial<EstadoDaSegundaPessoa>, porta: Partial<SegundaPessoaDoPainel> = {}, ligada = true) {
  const feito: unknown[][] = [];
  const metricas = new MetricasDoPainel();
  const revogacoes = new RevogacoesEmMemoria();
  const segundaPessoa: SegundaPessoaDoPainel = {
    ler: async () => ({ parou: false, paradas: false, ...visto }),
    pedir: async (...a) => (feito.push(["pedir", ...a]), { codigo: "7KQ4-M2XD" }),
    cancelar: async (...a) => (feito.push(["cancelar", ...a]), true),
    retirar: async (...a) => (feito.push(["retirar", ...a]), "retirado"),
    ...porta,
  };
  const app = rotasDoPainel({
    segundaPessoa: ligada ? segundaPessoa : undefined,
    casos: { porId: async () => ({ tenantId: TENANT, fase: "activo" }) },
    anelDaAssinatura: [CHAVE, null], revogacoes, metricas, relogio: () => AGORA,
  } as unknown as OpcoesDoPainel);
  const gravar = (caminho = "", corpo: unknown = {}, tipo = "application/json") =>
    app.request(`/painel/segunda-pessoa${caminho}`, {
      method: "POST", headers: { cookie: COOKIE, "content-type": tipo }, body: JSON.stringify(corpo) });
  const pagina = async () => (await app.request("/painel/segunda-pessoa", { headers: { cookie: COOKIE } })).text();
  return { app, feito, metricas, revogacoes, gravar, pagina };
}

test("KAM-433: a página diz o que falta em cada estado, com a hora de Luanda", async () => {
  const vazia = await montar({ pessoas: [], pedido: null }).pagina();
  assert.match(vazia, /Falta registar uma segunda pessoa/);
  assert.match(vazia, /Pedir um código/);
  const espera = await montar({ pessoas: [], pedido: { estado: "em_espera", prazo: PRAZO } }).pagina();
  assert.match(espera, /27\/12\/26, 10:30/);
  assert.match(espera, /Cancelar/);
  assert.doesNotMatch(espera, /Pedir um código/);
  assert.match(await montar({ pessoas: [], pedido: { estado: "provado", prazo: PRAZO } }).pagina(), /escreva «olá» à loja/);
  assert.match(await montar({ pessoas: [], pedido: null, parou: true }).pagina(), /não chegou ao fim/);
  assert.doesNotMatch(vazia, /não chegou ao fim/);
  const activa = await montar({ pessoas: [{ contactId: PESSOA, desde: PRAZO, parada: false }], pedido: null }).pagina();
  assert.doesNotMatch(activa, /Falta registar/);
  assert.match(activa, new RegExp(`data-pessoa="${PESSOA}"`));
});

test("KAM-433: o código sai na resposta, e cada acção vai ao tenant e ao dono da sessão", async () => {
  const p = montar({ pessoas: [], pedido: null });
  assert.deepEqual(await (await p.gravar("", { tenant_id: "outro" })).json(), { codigo: "7KQ4-M2XD" });
  assert.equal((await p.gravar("/cancelar")).status, 200);
  assert.equal((await p.gravar("/retirar", { pessoa: PESSOA })).status, 200);
  assert.deepEqual(p.feito, [["pedir", TENANT], ["cancelar", TENANT], ["retirar", TENANT, CASO, PESSOA]]);
});

test("KAM-433: cada recusa diz porquê, e nada se grava", async () => {
  const p = montar({ pessoas: [], pedido: null }, {
    pedir: async () => "em_curso", cancelar: async () => false, retirar: async (_t, _d, p) => (p === PESSOA ? "com_pagamentos" : "com_retidos") });
  for (const [caminho, corpo, estado, texto] of [
    ["", {}, 409, /Já há uma pessoa à espera/],
    ["/cancelar", {}, 409, /Não há nenhum pedido/],
    ["/retirar", { pessoa: PESSOA }, 409, /pagamentos por confirmar/],
    ["/retirar", { pessoa: OUTRA }, 409, /KAMBÁ está a verificar/],
    ["/retirar", { pessoa: "x' OR 1=1" }, 404, /já não confirma/],
    ["/retirar", {}, 404, /já não confirma/],
  ] as const) {
    const r = await p.gravar(caminho, corpo);
    assert.equal(r.status, estado, caminho);
    assert.match(((await r.json()) as { texto: string }).texto, texto);
  }
});

test("KAM-495: com as confirmações paradas a página di-lo, sem dizer porquê, e não dá códigos", async () => {
  const pessoas = [{ contactId: PESSOA, desde: PRAZO, parada: true }];
  const p = montar({ pessoas, pedido: null, paradas: true }, { pedir: async () => "paradas" });
  const pagina = await p.pagina();
  assert.match(pagina, /A KAMBÁ parou as confirmações de pagamento desta loja\. Fale com a KAMBÁ/);
  assert.doesNotMatch(pagina, /Pedir um código|roub|suspens/i);
  const r = await p.gravar("");
  assert.deepEqual([r.status, ((await r.json()) as { erro: string }).erro], [409, "paradas"]);
  // Só uma pessoa parada: diz-se ao pé dela, e regista-se outra.
  const uma = await montar({ pessoas, pedido: null }).pagina();
  assert.match(uma, /parou as confirmações desta pessoa/);
  assert.match(uma, /Pedir um código/);
});

test("KAM-433: só JSON, e uma sessão revogada ou a flag desligada não gravam", async () => {
  const p = montar({ pessoas: [], pedido: null });
  // O que um formulário de outro sítio consegue enviar com o *cookie*.
  assert.equal((await p.gravar("", {}, "text/plain")).status, 400);
  await p.revogacoes.revogar(SESSAO);
  assert.equal((await p.gravar()).status, 401);
  assert.deepEqual(p.feito, []);
  const desligada = montar({ pessoas: [], pedido: null }, {}, false);
  assert.equal((await desligada.gravar()).status, 404);
  assert.equal((await desligada.app.request("/painel/segunda-pessoa", { headers: { cookie: COOKIE } })).status, 404);
});

test("KAM-433: o código não tem caracteres que se confundam, e o resumo é o que o AGR calcula", () => {
  const codigos = Array.from({ length: 200 }, novoCodigo);
  for (const c of codigos) assert.match(c, /^[2-9A-HJKMNP-Z]{4}-[2-9A-HJKMNP-Z]{4}$/);
  // Dois mil: um em cerca de cem saía sem algarismo nenhum.
  for (const c of Array.from({ length: 2_000 }, novoCodigo)) assert.match(c, /[2-9]/);
  assert.equal(new Set(codigos).size, 200);
  assert.equal(resumoDoCodigo("7KQ4-M2XD"), createHash("sha256").update("7KQ4M2XD").digest("hex"));
});

test("KAM-433: o guião mostra o código, e a recusa em texto", async () => {
  for (const [resposta, ok] of [[{ codigo: "7KQ4-M2XD" }, true], [{ texto: "Recusado." }, false]] as const) {
    const elementos: Record<string, { textContent: string; hidden: boolean }> = {
      codigo: { textContent: "", hidden: false }, novo: { textContent: "", hidden: true } };
    const saida = { textContent: "" };
    let enviar: ((ev: object) => Promise<void>) | undefined;
    const formulario = {
      dataset: { caminho: "/painel/segunda-pessoa", pessoa: "" },
      querySelector: (s: string) => (s === ".saida" ? saida : { disabled: false }),
      addEventListener: (_: string, f: (ev: object) => Promise<void>) => { enviar = f; },
    };
    vm.runInNewContext(GUIAO_DA_SEGUNDA_PESSOA, {
      document: { querySelectorAll: () => [formulario], getElementById: (id: string) => elementos[id] },
      fetch: async () => ({ ok, status: ok ? 200 : 409, json: async () => resposta }),
      window: { location: { reload: () => assert.fail("com o código à vista, a página não recarrega") } },
      JSON,
    });
    await enviar?.({ preventDefault() {} });
    assert.equal(elementos["codigo"]?.textContent, ok ? "EQUIPA 7KQ4-M2XD" : "");
    assert.equal(elementos["novo"]?.hidden, !ok);
    assert.equal(saida.textContent, ok ? "" : "Recusado.");
  }
});
