/**
 * A loja limitada e o recurso do dono no painel (KAM-529), pela superfície HTTP. As funções da base medem-se em
 * `db/tests_pagamentos/test_uma_pessoa_decide_o_recurso.py`.
 */

import assert from "node:assert/strict";
import { test } from "node:test";
import vm from "node:vm";

import { CanalEmMemoria } from "../src/painel/canal.ts";
import { LimitacaoNaBase, SQL_LIMITACAO, SQL_POR_MARCAR, SQL_RECORRER, type Limitacao, type LimitacaoDoPainel } from "../src/painel/limitacao.ts";
import { MetricasDoPainel } from "../src/painel/metricas.ts";
import { GUIAO_DA_LIMITACAO } from "../src/painel/pagina.ts";
import { rotasDoPainel, type OpcoesDoPainel } from "../src/painel/rotas.ts";
import { cunharSessao, NOME_DO_COOKIE_DO_PAINEL, novaSessao, RevogacoesEmMemoria } from "../src/painel/sessao.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const CASO = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";
const CHAVE = new Uint8Array(32).fill(7);
const AGORA = new Date("2026-12-27T09:00:00.000Z");
const SESSAO = novaSessao(TENANT, CASO, AGORA);
const COOKIE = `${NOME_DO_COOKIE_DO_PAINEL}=${cunharSessao(SESSAO, CHAVE)}`;
const LIMITADA: Limitacao = { desde: new Date("2026-12-25T23:30:00.000Z"), automatica: true, recurso: "por_pedir" };

function montar(limitacao: Partial<LimitacaoDoPainel> | null = {}, contratos?: { versaoNova: (id: string) => Promise<boolean> }) {
  const pedidos: string[] = [];
  const registado: string[] = [];
  const revogacoes = new RevogacoesEmMemoria();
  const app = rotasDoPainel({
    comercio: { listarEncomendas: async () => ({ tipo: "ok", valor: { itens: [], proximo: null } }) },
    canal: new CanalEmMemoria(),
    ...(limitacao === null
      ? {}
      : { limitacao: { porMarcar: async () => 0, ler: async () => LIMITADA, recorrer: async (t: string) => (pedidos.push(t), "pedido"), ...limitacao } }),
    ...(contratos === undefined ? {} : { contratos }),
    casos: { porId: async () => ({ tenantId: TENANT, fase: "activo" }) },
    log: { excepcao: (_: unknown, o: string) => registado.push(o), erro: () => {}, aviso: () => {}, info: () => {} },
    anelDaAssinatura: [CHAVE, null], revogacoes, metricas: new MetricasDoPainel(), relogio: () => AGORA,
  } as unknown as OpcoesDoPainel);
  const pagina = async (caminho: string) => {
    const r = await app.request(caminho, { headers: { cookie: COOKIE } });
    return { estado: r.status, texto: await r.text() };
  };
  const recorrer = (extra: Record<string, string> = {}, corpo = "{}") =>
    app.request("/painel/limitacao/recurso", {
      method: "POST", headers: { cookie: COOKIE, "content-type": "application/json", ...extra }, body: corpo });
  return { pedidos, registado, revogacoes, pagina, recorrer };
}

test("KAM-444: a loja que já vende lê no painel que há contratos novos, e uma falha não lhe tira a página", async () => {
  const vistos: string[] = [];
  const com = montar(null, { versaoNova: async (id) => (vistos.push(id), true) });
  assert.match((await com.pagina("/painel/canal")).texto, /Há uma versão nova dos contratos[^<]*<a href="\/entrar\/contratos">/);
  assert.deepEqual(vistos, [CASO]);
  assert.doesNotMatch((await montar(null, { versaoNova: async () => false }).pagina("/painel/canal")).texto, /contratos/);
  const falha = montar(null, { versaoNova: async () => { throw new Error("base"); } });
  const { estado, texto } = await falha.pagina("/painel/canal");
  assert.equal(estado, 200);
  assert.doesNotMatch(texto, /contratos/);
  assert.deepEqual(falha.registado, ["contratos"]);
});

test("KAM-529: a página do canal diz desde quando, o que muda e como recorrer, sem dizer o que a regra mediu", async () => {
  const { estado, texto } = await montar().pagina("/painel/canal");
  assert.equal(estado, 200);
  assert.match(texto, /A loja está limitada/);
  assert.match(texto, /26\/12\/2026/, "o dia é o de Luanda");
  assert.match(texto, /não pode pôr produtos novos à venda/);
  assert.match(texto, /medida automática/);
  assert.match(texto, /<form class="limitacao">[\s\S]*Pedir que uma pessoa reveja/);
  assert.ok(texto.includes(GUIAO_DA_LIMITACAO));
  assert.doesNotMatch(texto, /entreg|risco \d|sinal|peso|limiar/i);
});

test("KAM-529: cada estado do recurso tem o seu texto, e só o que está por pedir tem botão", async () => {
  for (const [muda, dito] of [
    [{ recurso: "pedido" }, /Já pediu que a revejam/],
    [{ recurso: "mantido" }, /manteve a limitação/],
  ] as const) {
    const { texto } = await montar({ ler: async () => ({ ...LIMITADA, ...muda }) }).pagina("/painel/canal");
    assert.match(texto, dito);
    assert.doesNotMatch(texto, /class="limitacao"/);
  }
});

test("KAM-529: da limitação que uma pessoa decidiu também se recorre, e vê-a outra", async () => {
  const { texto } = await montar({ ler: async () => ({ ...LIMITADA, automatica: false }) }).pagina("/painel/canal");
  assert.match(texto, /Foi uma pessoa da KAMBÁ que a decidiu\.<\/p><form class="limitacao">[\s\S]*Pedir que outra pessoa reveja/);
  assert.doesNotMatch(texto, /medida automática/);
});

test("KAM-529: a página das encomendas avisa e leva ao canal; sem limitação, ou sem a porta, não se diz nada", async () => {
  assert.match((await montar().pagina("/painel/encomendas")).texto, /A loja está limitada\. <a href="\/painel\/canal">/);
  for (const porta of [null, { ler: async () => null }]) {
    for (const caminho of ["/painel/encomendas", "/painel/canal"]) {
      const { estado, texto } = await montar(porta).pagina(caminho);
      assert.equal(estado, 200);
      assert.doesNotMatch(texto, /limitad|limitacao/);
    }
  }
});

test("KAM-529: as vendas por marcar dizem-se nas encomendas, com a ligação para o botão, e só se ele existe", async (t) => {
  const antes = process.env["COM_SAIDA_E_ENTREGA"];
  t.after(() => (antes === undefined ? delete process.env["COM_SAIDA_E_ENTREGA"] : (process.env["COM_SAIDA_E_ENTREGA"] = antes)));
  const ver = async (porMarcar: () => Promise<number>) => (await montar({ ler: async () => null, porMarcar }).pagina("/painel/encomendas")).texto;
  process.env["COM_SAIDA_E_ENTREGA"] = "1";
  assert.match(await ver(async () => 3), /Tem 3 encomendas antigas, já pagas, por marcar como entregues\. Se já as entregou, marque-as em <a href="\/painel\/preparacao">/);
  assert.match(await ver(async () => 1), /Tem uma encomenda antiga, já paga, por marcar como entregue\. Se já a entregou, marque-a em/);
  assert.doesNotMatch(await ver(async () => 0), /por marcar/);
  assert.match(await ver(() => Promise.reject(new Error("sem base"))), /Não foi possível ver que encomendas/);
  delete process.env["COM_SAIDA_E_ENTREGA"];
  assert.doesNotMatch(await ver(async () => 3), /por marcar/);
});

test("KAM-529: uma leitura que falha não tira a página ao dono, diz-se e fica no registo", async () => {
  const p = montar({ ler: async () => Promise.reject(new Error("sem base")) });
  for (const caminho of ["/painel/encomendas", "/painel/canal"]) {
    const { estado, texto } = await p.pagina(caminho);
    assert.equal(estado, 200);
    assert.match(texto, /Não foi possível ver se a loja está limitada/);
  }
  assert.deepEqual(p.registado, ["limitacao", "limitacao"]);
});

test("KAM-529: o pedido é da loja da sessão, e o segundo toque responde o mesmo", async () => {
  const p = montar();
  const r = await p.recorrer({}, JSON.stringify({ tenant_id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb" }));
  assert.deepEqual([r.status, await r.json()], [200, { recurso: "pedido" }]);
  assert.deepEqual(p.pedidos, [TENANT]);
  const outra = await montar({ recorrer: async () => "ja_pedido" }).recorrer();
  assert.deepEqual([outra.status, await outra.json()], [200, { recurso: "pedido" }]);
});

test("KAM-529: o que não se pode pedir diz porquê", async () => {
  for (const [desfecho, texto] of [["sem_limitacao", /já não está limitada/]] as const) {
    const r = await montar({ recorrer: async () => desfecho }).recorrer();
    const corpo = (await r.json()) as { erro: string; texto: string };
    assert.deepEqual([r.status, corpo.erro], [409, desfecho]);
    assert.match(corpo.texto, texto);
  }
  assert.equal((await montar(null).recorrer()).status, 404);
});

test("KAM-529: sem sessão, com ela revogada, ou sem JSON não se pede nada", async () => {
  const p = montar();
  assert.equal((await p.recorrer({ cookie: "" })).status, 401);
  assert.equal((await p.recorrer({ "content-type": "text/plain" })).status, 400);
  await p.revogacoes.revogar(SESSAO);
  assert.equal((await p.recorrer()).status, 401);
  assert.deepEqual(p.pedidos, []);
});

test("KAM-529: a porta lê e pede dentro do tenant da sessão", async () => {
  const ditas: string[] = [];
  const linhas: Record<string, object[]> = {
    [SQL_LIMITACAO]: [{ desde: "2026-12-25T23:30:00.000Z", automatica: true, recurso: "mantido" }],
    [SQL_RECORRER]: [{ desfecho: "ja_pedido" }],
    [SQL_POR_MARCAR]: [{ n: 4 }],
  };
  const cliente = {
    query: async (sql: string | { text: string }, valores?: unknown[]) => {
      const texto = typeof sql === "string" ? sql : sql.text;
      ditas.push(`${texto} ${JSON.stringify(valores ?? [])}`);
      return { rows: linhas[texto] ?? [], rowCount: 0 };
    },
    release: () => {},
  };
  const porta = new LimitacaoNaBase({ connect: async () => cliente } as never);
  assert.deepEqual(await porta.ler(TENANT), { ...LIMITADA, recurso: "mantido" });
  assert.equal(await porta.recorrer(TENANT), "ja_pedido");
  assert.equal(await porta.porMarcar(TENANT), 4);
  linhas[SQL_LIMITACAO] = [];
  assert.equal(await porta.ler(TENANT), null);
  const contexto = ditas.findIndex((d) => d.includes(TENANT));
  assert.ok(contexto >= 0 && contexto < ditas.findIndex((d) => d.startsWith(SQL_LIMITACAO)), "o tenant antes da leitura");
});

test("KAM-529: o guião pede uma vez, e diz o que correu mal", async () => {
  for (const [resposta, dito, recarrega] of [
    [{ ok: true, status: 200 }, "A enviar...", 1],
    [{ ok: false, status: 409, json: async () => ({ texto: "Recusado." }) }, "Recusado.", 0],
    [{ ok: false, status: 401, json: async () => ({}) }, "A sessão terminou. Entre outra vez.", 0],
    [{ ok: false, status: 500, json: () => Promise.reject(new Error("html")) }, "Não foi possível enviar. Tente outra vez daqui a pouco.", 0],
    [null, "Sem ligação. Tente outra vez.", 0],
  ] as const) {
    const saida = { textContent: "" };
    const botao = { disabled: false };
    let recargas = 0;
    let enviar: ((ev: object) => Promise<void>) | undefined;
    const enviados: unknown[] = [];
    vm.runInNewContext(GUIAO_DA_LIMITACAO, {
      document: {
        querySelectorAll: () => [{
          querySelector: (s: string) => (s === ".saida" ? saida : botao),
          addEventListener: (_: string, f: (ev: object) => Promise<void>) => { enviar = f; },
        }],
      },
      fetch: async (caminho: string, i: { method: string }) => {
        enviados.push([i.method, caminho, botao.disabled]);
        if (resposta === null) throw new Error("rede");
        return resposta;
      },
      window: { location: { reload: () => { recargas += 1; } } },
    });
    await enviar?.({ preventDefault() {} });
    assert.deepEqual(enviados, [["POST", "/painel/limitacao/recurso", true]]);
    assert.deepEqual([saida.textContent, recargas, botao.disabled], [dito, recarrega, recarrega === 1]);
  }
});
