/**
 * As definições da loja no COM (KAM-425): a operação e as duas rotas.
 *
 * A base é um duplo que guarda linhas por tenant e chave. O que só a base real
 * prova (a corrida, a RLS e o registo) corre em `db/tests_integracao/test_com.py`,
 * com o processo inteiro.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import { CATALOGO, SQL_LER_DEFINICOES } from "@kamba/core-ts/definicoes";

import { CABECALHO_INTERNO, CABECALHO_TENANT } from "../src/api/interna.ts";
import { createApp } from "../src/app.ts";
import { meioDaDefinicao } from "../src/meios/index.ts";
import { meioDoPrazo } from "../src/meios/prazos.ts";
import { operacoesDasDefinicoes, SQL_GRAVAR_DEFINICAO } from "../src/definicoes/index.ts";
import type { ClienteSql, ComTenant, Ctx } from "../src/port/index.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const DONO = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";
const CHAVE = "atendimento.silencio_dono_min";
const CREDENCIAL = "ensaio-definicoes";

interface Linha {
  readonly versao: number;
  readonly valor: unknown;
  readonly actor: unknown;
}

/** Uma base com as linhas da chave, e `corrida`, que corre antes da gravação. */
function base(linhas: Linha[] = [], corrida: () => void = () => {}) {
  const tenants: string[] = [];
  const cliente: ClienteSql = {
    async query(sql, parametros = []) {
      if (sql === SQL_LER_DEFINICOES) {
        const ultima = linhas.at(-1);
        return { rows: ultima === undefined ? [] : [{ chave: CHAVE, versao: ultima.versao, valor: ultima.valor }] };
      }
      assert.equal(sql, SQL_GRAVAR_DEFINICAO);
      corrida();
      const [, , versao, valor, actor] = parametros;
      if (linhas.some((l) => l.versao === versao)) return { rows: [] };
      linhas.push({ versao: Number(versao), valor: valor === null ? null : JSON.parse(String(valor)), actor });
      return { rows: [{ versao }] };
    },
  };
  const comTenant: ComTenant = async (tenantId, trabalho) => {
    tenants.push(tenantId);
    return trabalho(cliente);
  };
  return { linhas, tenants, operacoes: operacoesDasDefinicoes(comTenant) };
}

const ctx = (kind: Ctx["actor"]["kind"] = "dono"): Ctx => ({
  tenantId: TENANT,
  actor: { kind, id: DONO },
  traceId: "trace-1",
});

test("a loja que nunca escolheu tem a omissão, e a primeira escolha é a versão 1", async () => {
  const b = base();
  assert.deepEqual(await b.operacoes.listar(ctx()), {
    tipo: "ok",
    valor: {
      // KAM-400: sem a lista da plataforma, os meios de pagamento não aparecem. Nem os prazos (KAM-398).
      itens: CATALOGO.filter((d) => meioDaDefinicao(d.chave) === undefined && meioDoPrazo(d.chave) === undefined).map((d) => ({ chave: d.chave, valor: d.omissao, versao: 0, daLoja: false, foraDoCatalogo: false })),
    },
  });
  assert.deepEqual(await b.operacoes.alterar(ctx(), { chave: CHAVE, valor: 60, versao: 0 }), {
    tipo: "ok",
    valor: { chave: CHAVE, valor: 60, versao: 1, daLoja: true, foraDoCatalogo: false },
  });
  assert.deepEqual(b.linhas, [{ versao: 1, valor: 60, actor: DONO }]);
  assert.deepEqual(b.tenants, [TENANT, TENANT]);
});

test("repor a omissão é uma versão nova com valor nulo, e fica no histórico", async () => {
  const b = base([{ versao: 1, valor: 60, actor: DONO }]);
  const r = await b.operacoes.alterar(ctx(), { chave: CHAVE, valor: null, versao: 1 });
  assert.deepEqual(r, { tipo: "ok", valor: { chave: CHAVE, valor: 30, versao: 2, daLoja: false, foraDoCatalogo: false } });
  assert.deepEqual(b.linhas.map((l) => l.valor), [60, null]);
});

test("com a versão velha, conflito com o valor em vigor e nada se escreve", async () => {
  const b = base([{ versao: 1, valor: 60, actor: DONO }, { versao: 2, valor: 90, actor: DONO }]);
  const r = await b.operacoes.alterar(ctx(), { chave: CHAVE, valor: 45, versao: 1 });
  assert.deepEqual(r, { tipo: "conflito", valor: { chave: CHAVE, valor: 90, versao: 2, daLoja: true, foraDoCatalogo: false } });
  assert.equal(b.linhas.length, 2);
});

test("outra gravação entra entre a leitura e a escrita: conflito com o valor dela", async () => {
  const linhas: Linha[] = [];
  const b = base(linhas, () => {
    if (linhas.length === 0) linhas.push({ versao: 1, valor: 120, actor: "outro" });
  });
  const r = await b.operacoes.alterar(ctx(), { chave: CHAVE, valor: 45, versao: 0 });
  assert.equal(r.tipo, "conflito");
  assert.equal(r.tipo === "conflito" ? r.valor.valor : null, 120);
  assert.deepEqual(linhas.map((l) => l.valor), [120]);
});

test("gravar o que já vale não deixa uma linha; gravar a omissão por escolha deixa", async () => {
  const b = base([{ versao: 1, valor: 60, actor: DONO }]);
  assert.equal((await b.operacoes.alterar(ctx(), { chave: CHAVE, valor: 60, versao: 1 })).tipo, "ok");
  assert.equal(b.linhas.length, 1);
  const nova = base();
  assert.equal((await nova.operacoes.alterar(ctx(), { chave: CHAVE, valor: null, versao: 0 })).tipo, "ok");
  assert.equal(nova.linhas.length, 0);
  assert.equal((await nova.operacoes.alterar(ctx(), { chave: CHAVE, valor: 30, versao: 0 })).tipo, "ok");
  assert.equal(nova.linhas.length, 1);
});

test("um valor gravado que o catálogo já não aceita repõe-se, e não se confunde com a omissão", async () => {
  const b = base([{ versao: 1, valor: 9999, actor: DONO }]);
  const r = await b.operacoes.alterar(ctx(), { chave: CHAVE, valor: null, versao: 1 });
  assert.equal(r.tipo, "ok");
  assert.deepEqual(b.linhas.map((l) => l.valor), [9999, null]);
});

test("chave fora do catálogo, valor fora dos limites e quem não é o dono recusam-se sem ir à base", async () => {
  const b = base();
  const recusa = { tipo: "erro", erro: "VALIDATION_ERROR" };
  for (const [chave, valor] of [
    ["atendimento.nada", 60], [CHAVE, 4], [CHAVE, 241], [CHAVE, 30.5], [CHAVE, "60"], [CHAVE, true],
  ] as const) {
    assert.deepEqual(await b.operacoes.alterar(ctx(), { chave, valor, versao: 0 }), recusa, `${chave} ${valor}`);
  }
  for (const kind of ["agente", "sistema", "ops"] as const) {
    assert.deepEqual(await b.operacoes.alterar(ctx(kind), { chave: CHAVE, valor: 60, versao: 0 }), recusa, kind);
  }
  assert.deepEqual(b.tenants, []);
});

function pedido(rota: string, corpo: Record<string, unknown>): Request {
  return new Request(`http://127.0.0.1${rota}`, {
    method: "POST",
    headers: { "content-type": "application/json", [CABECALHO_INTERNO]: CREDENCIAL, [CABECALHO_TENANT]: TENANT },
    body: JSON.stringify({ actor: { kind: "dono", id: DONO }, trace_id: "trace-1", ...corpo }),
  });
}

test("as rotas: com a flag desligada 501, e ligada servem a operação", async () => {
  const desligada = createApp(undefined, { operacoes: {} as never, credencial: CREDENCIAL });
  for (const rota of ["/internal/store-settings", "/internal/update-store-setting"]) {
    assert.equal((await desligada.fetch(pedido(rota, {}))).status, 501, rota);
  }
  const b = base();
  const app = createApp(undefined, { operacoes: {} as never, credencial: CREDENCIAL, definicoes: b.operacoes });
  const gravada = await app.fetch(pedido("/internal/update-store-setting", { chave: CHAVE, valor: 60, versao: 0 }));
  assert.equal(gravada.status, 200);
  const lida = (await (await app.fetch(pedido("/internal/store-settings", {}))).json()) as {
    valor: { itens: { valor: number }[] };
  };
  assert.equal(lida.valor.itens[0]?.valor, 60);
  const velha = await app.fetch(pedido("/internal/update-store-setting", { chave: CHAVE, valor: 90, versao: 0 }));
  assert.equal(velha.status, 409);
});

test("a rota recusa um corpo sem `valor`: a ausência não é repor a omissão", async () => {
  const b = base([{ versao: 1, valor: 60, actor: DONO }]);
  const app = createApp(undefined, { operacoes: {} as never, credencial: CREDENCIAL, definicoes: b.operacoes });
  for (const corpo of [{ chave: CHAVE, versao: 1 }, { chave: CHAVE, valor: 60 }, { chave: CHAVE, valor: [60], versao: 1 }, { valor: 60, versao: 1 }, { chave: CHAVE, valor: 60, versao: -1 }]) {
    assert.equal((await app.fetch(pedido("/internal/update-store-setting", corpo))).status, 400, JSON.stringify(corpo));
  }
  assert.equal(b.linhas.length, 1);
});
