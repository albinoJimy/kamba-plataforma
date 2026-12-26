/**
 * A ficha do produto (KAM-388): arrumar, gravar, ler, e as duas rotas.
 *
 * A base é um duplo que guarda um produto. Os `CHECK` e o isolamento medem-se em
 * `db/tests/test_ficha_do_produto_schema.py`.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import { Logger } from "@kamba/core-ts/logger";

import type { OperacoesDoCom } from "../src/adapters/registo_proprio/index.ts";
import { CABECALHO_INTERNO, CABECALHO_TENANT } from "../src/api/interna.ts";
import { createApp } from "../src/app.ts";
import { type ClienteSql, type ComTenant, type Ctx, erro, ok } from "../src/port/index.ts";
import { arrumarFicha, operacoesDaFicha, type TextosDaFicha } from "../src/produtos/index.ts";
import type { ResultadoDoScreenDoCom } from "../src/screening/index.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const PESSOA = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";
const CREDENCIAL = "ensaio-ficha";

const ctx = (kind: Ctx["actor"]["kind"], id: string): Ctx => ({ tenantId: TENANT, actor: { kind, id }, traceId: "t" });
const DONO = ctx("dono", PESSOA);
const IMPORTACAO = ctx("agente", "grafo-dono");

const TEXTOS: TextosDaFicha = {
  descricao: "Camisa 100% algodão, corte direito.",
  caracteristicas: [{ nome: "Marca", valor: "Lua" }, { nome: "Medidas", valor: "120x60 cm" }],
  garantia: "12 meses",
};
const SEM_NADA: TextosDaFicha = { descricao: null, caracteristicas: [], garantia: null };

// ------------------------------------------------------------- arrumar

test("arrumar junta espaços e quebras, e deixa cair as linhas vazias", () => {
  const arrumada = arrumarFicha(
    {
      descricao: "  Camisa\n de  algodão ",
      caracteristicas: [{ nome: " Medidas ", valor: "120×60  cm" }, { nome: "", valor: " " }],
      garantia: "  ",
    },
    false,
  );
  assert.deepEqual(arrumada, {
    descricao: "Camisa de algodão", caracteristicas: [{ nome: "Medidas", valor: "120x60 cm" }], garantia: null,
  });
});

const linha = (nome: string, valor: string): Partial<TextosDaFicha> => ({ caracteristicas: [{ nome, valor }] });
for (const [campo, campos] of [
  ["descricao", { descricao: "Custa 5000 Kz" }],
  ["descricao", { descricao: "Ligue 923 45-67 89" }],
  ["descricao", { descricao: "Veja em loja.co" }],
  ["descricao", { descricao: "Custa 5 euros" }],
  ["descricao", { descricao: "São 10 dólares" }],
  ["descricao", { descricao: "Preço: 5000" }],
  ["descricao", { descricao: "Tecido de 1ª.qualidade" }],
  ["descricao", { descricao: "<b>Camisa</b>" }],
  ["descricao", { descricao: "a".repeat(301) }],
  ["garantia", { garantia: "a".repeat(81) }],
  ["garantia", { garantia: "10 USD" }],
  ["caracteristicas", linha("Marca", "")],
  ["caracteristicas", linha("", "Lua")],
  ["caracteristicas", linha("Marca: Lua", "x")],
  ["caracteristicas", linha("Linha 1234", "56789")],
  ["caracteristicas", linha("a".repeat(25), "x")],
  ["caracteristicas", linha("Cor", "a".repeat(61))],
  ["caracteristicas", { caracteristicas: Array.from({ length: 11 }, () => ({ nome: "Cor", valor: "azul" })) }],
  ["tamanho", {
    descricao: "a".repeat(300),
    caracteristicas: Array.from({ length: 10 }, () => ({ nome: "Cor", valor: "a".repeat(60) })),
  }],
] as readonly [string, Partial<TextosDaFicha>][]) {
  test(`o dono é avisado do campo que não serve: ${campo} ${JSON.stringify(campos).slice(0, 60)}`, () => {
    assert.equal(arrumarFicha({ ...SEM_NADA, ...campos }, false), campo);
    const aproveitada = arrumarFicha({ ...TEXTOS, ...campos }, true);
    assert.notEqual(typeof aproveitada, "string", "a importação aproveita o resto");
  });
}

// ------------------------------------------------------------- as operações

interface Produto extends Record<string, unknown> {
  nome: string;
}

function produto(campos: Partial<Produto> = {}): Produto {
  return { nome: "Camisa", estado: "publicado", descricao: null, caracteristicas: [], garantia: null, ficha_origem: null, ficha_recusada_at: null, ...campos };
}

test("palavras parecidas com moeda ou preço não se recusam", () => {
  for (const descricao of ["Tecido europeu de 1ª qualidade", "Não custa a lavar, e leva 5 kg", "Mala 40 x 30, n.º 7"]) {
    assert.deepEqual(arrumarFicha({ ...SEM_NADA, descricao }, false), { ...SEM_NADA, descricao });
  }
});

const TRIADA = { publicavel: true, regras: [] as readonly string[] } as ResultadoDoScreenDoCom;

function base(p: Produto | null, opcoes: { screen?: "recusa" | "cai" | "ninguem"; durante?: () => void } = {}) {
  const vistos: (readonly string[])[] = [];
  const auditados: (readonly unknown[])[] = [];
  const emitidos: unknown[] = [];
  const cliente: ClienteSql = {
    async query(sql, parametros = []) {
      if (sql.includes("audit_append")) {
        auditados.push(parametros);
        return { rows: [] };
      }
      if (sql.includes("evt_emitir")) {
        assert.deepEqual([parametros[0], parametros[2]], ["catalog.product_changed", TENANT]);
        emitidos.push(JSON.parse(String(parametros[5])));
        return { rows: [{ event_id: "e" }] };
      }
      if (sql.includes("screening_decision")) return { rows: [] };
      assert.deepEqual(parametros.slice(0, 2), [TENANT, "camisa"]);
      if (p === null) return { rows: [] };
      if (sql.includes("SET descricao = $3")) {
        const [descricao, caracteristicas, garantia, ficha_origem] = parametros.slice(2);
        Object.assign(p, { descricao, caracteristicas, garantia, ficha_origem, ficha_recusada_at: null });
      } else if (!sql.includes("FOR UPDATE") && parametros[2] === false && p["estado"] !== "publicado") {
        return { rows: [] };
      }
      return { rows: [{ ...p }] };
    },
  };
  const comTenant: ComTenant = async (tenantId, trabalho) => {
    assert.equal(tenantId, TENANT);
    return trabalho(cliente);
  };
  const avisos: string[] = [];
  const operacoes = operacoesDaFicha(comTenant, async (_ctx, pedido) => {
    assert.equal(pedido.soComVeredicto, true);
    vistos.push(pedido.textos);
    opcoes.durante?.();
    if (opcoes.screen === "cai") return erro("UPSTREAM_DOWN");
    if (opcoes.screen === "ninguem") {
      return ok({ ...TRIADA, publicavel: false, regras: ["classificador_indisponivel"] });
    }
    return ok(opcoes.screen === "recusa" ? { ...TRIADA, publicavel: false } : TRIADA);
  }, (d) => avisos.push(d));
  const versaoLida = async (): Promise<string> => {
    const r = await operacoes.ler(DONO, "camisa");
    return r.tipo === "ok" ? r.valor.versao : "";
  };
  const gravar = async (quem: Ctx, textos: TextosDaFicha, versao?: string | null) =>
    operacoes.gravar(quem, {
      sku: "camisa", textos, versao: versao !== undefined ? versao : quem === DONO ? await versaoLida() : null,
    });
  return { operacoes, gravar, versaoLida, vistos, auditados, emitidos, avisos };
}

const desfecho = (r: { tipo: string; valor?: unknown; erro?: unknown }): unknown =>
  r.tipo === "erro" ? r.erro : `${r.tipo}:${(r.valor as { desfecho: string }).desfecho}`;

test("o dono grava, o texto vai ao screening com o nome, e o resumo da auditoria não o leva", async () => {
  const p = produto();
  const b = base(p);
  const lida = await b.versaoLida();
  const r = await b.gravar(DONO, TEXTOS, lida);
  assert.ok(r.tipo === "ok" && r.valor.desfecho === "gravada");
  assert.deepEqual(r.valor.ficha, { ...TEXTOS, doDono: true, porCorrigir: false, versao: await b.versaoLida() });
  assert.notEqual(r.valor.ficha.versao, lida);
  assert.deepEqual(b.vistos, [["Camisa", TEXTOS.descricao, "Marca: Lua; Medidas: 120x60 cm", "12 meses"]]);
  assert.equal(b.auditados.length, 1);
  assert.equal(b.auditados[0]?.[5], "camisa");
  // A resposta perdeu-se e o dono repetiu com a versão antiga: nem conflito nem segunda linha.
  assert.equal(desfecho(await b.gravar(DONO, TEXTOS, lida)), "ok:gravada");
  assert.equal(b.auditados.length, 1);
  assert.deepEqual(b.avisos, [], "o dono já lê o desfecho no ecrã");
});

test("a ficha gravada diz à pesquisa que o produto mudou, uma vez e só se estiver publicado", async () => {
  for (const [estado, esperados] of [["publicado", 1], ["pausado", 0]] as const) {
    const b = base(produto({ estado }));
    const lida = await b.versaoLida();
    assert.equal(desfecho(await b.gravar(DONO, TEXTOS, lida)), "ok:gravada");
    assert.equal(desfecho(await b.gravar(DONO, TEXTOS, lida)), "ok:gravada");
    assert.deepEqual(b.emitidos, Array(esperados).fill({ sku: "camisa", estado: "publicado" }));
  }
});

test("um texto que o screening não deixa publicar não se grava, e sem classificador também não", async () => {
  for (const [screen, esperado] of [["recusa", "ok:recusada"], ["cai", "UPSTREAM_DOWN"], ["ninguem", "UPSTREAM_DOWN"]] as const) {
    const p = produto();
    const b = base(p, { screen });
    assert.equal(desfecho(await b.gravar(DONO, TEXTOS)), esperado);
    assert.deepEqual([p["descricao"], b.auditados.length], [null, 0]);
  }
});

test("uma ficha recusada por uma política nova: o cliente lê-a vazia, o dono lê-a, e gravar volta a mostrá-la", async () => {
  const recusada = {
    descricao: "Camisa", caracteristicas: ["Medidas: M"], garantia: "1 ano", ficha_origem: "dono", ficha_recusada_at: new Date(),
  };
  const p = produto(recusada);
  const b = base(p);
  const cliente = await b.operacoes.ler(ctx("agente", "grafo-vendedor"), "camisa");
  assert.ok(cliente.tipo === "ok");
  assert.deepEqual({ ...cliente.valor, versao: "" }, { ...SEM_NADA, doDono: true, porCorrigir: false, versao: "" });
  const dono = await b.operacoes.ler(DONO, "camisa");
  assert.ok(dono.tipo === "ok");
  assert.deepEqual([dono.valor.descricao, dono.valor.porCorrigir], ["Camisa", true]);

  // O mesmo texto, que uma pessoa entretanto aprovou, não é uma repetição: tem de o voltar a mostrar.
  const mesmo: TextosDaFicha = { descricao: "Camisa", caracteristicas: [{ nome: "Medidas", valor: "M" }], garantia: "1 ano" };
  assert.equal(desfecho(await b.gravar(DONO, mesmo)), "ok:gravada");
  assert.equal(p["ficha_recusada_at"], null);
  assert.equal(b.emitidos.length, 1, "a pesquisa volta a ler a ficha");
});

test("a importação aproveita o que serve, e nunca escreve por cima do dono", async () => {
  const p = produto();
  const b = base(p);
  assert.equal(desfecho(await b.gravar(IMPORTACAO, { ...TEXTOS, garantia: "10 USD" })), "ok:gravada");
  assert.deepEqual([p["garantia"], p["ficha_origem"]], [null, "ingestao"]);
  // Nada que sirva não apaga o que lá está.
  assert.equal(desfecho(await b.gravar(IMPORTACAO, SEM_NADA)), "ok:gravada");
  assert.equal(p["descricao"], TEXTOS.descricao);
  // O dono esvazia, sem screening, e a importação seguinte não a volta a encher.
  assert.equal(desfecho(await b.gravar(DONO, SEM_NADA)), "ok:gravada");
  assert.equal(b.vistos.length, 1);
  assert.equal(desfecho(await b.gravar(IMPORTACAO, TEXTOS)), "ok:do_dono");
  assert.equal(p["descricao"], null);
  assert.deepEqual(b.avisos, ["gravada", "gravada", "do_dono"]);
});

test("a importação que perde a corrida com o dono fica com a dele", async () => {
  const p = produto();
  const b = base(p, { durante: () => { p["ficha_origem"] = "dono"; p["garantia"] = "24 meses"; } });
  assert.equal(desfecho(await b.gravar(IMPORTACAO, TEXTOS)), "ok:do_dono");
  assert.equal(p["garantia"], "24 meses");
});

test("uma versão velha é conflito com a ficha de agora, e um nome novo a meio também", async () => {
  const velha = await base(produto({ garantia: "24 meses" })).gravar(DONO, TEXTOS, "v0");
  assert.ok(velha.tipo === "conflito" && velha.valor.desfecho === "mudou");
  assert.equal(velha.valor.ficha.garantia, "24 meses");
  for (const quem of [DONO, IMPORTACAO]) {
    const p = produto();
    const b = base(p, { durante: () => { p.nome = "Outro"; } });
    assert.equal(desfecho(await b.gravar(quem, TEXTOS)), "conflito:mudou");
    assert.equal(p["descricao"], null);
  }
});

test("só o dono e a importação gravam, e um produto que não existe é NOT_FOUND", async () => {
  const b = base(produto());
  assert.equal(desfecho(await b.gravar(ctx("agente", "grafo-vendedor"), TEXTOS)), "VALIDATION_ERROR");
  assert.equal(desfecho(await b.gravar(ctx("sistema", "x"), TEXTOS)), "VALIDATION_ERROR");
  assert.equal(desfecho(await b.gravar(DONO, TEXTOS, null)), "VALIDATION_ERROR");
  assert.equal(desfecho(await b.gravar(IMPORTACAO, TEXTOS, "v1")), "VALIDATION_ERROR");
  assert.equal(b.vistos.length, 0);
  assert.equal(desfecho(await base(null).gravar(DONO, TEXTOS)), "NOT_FOUND");
});

test("o Assistente só lê a ficha de um produto publicado", async () => {
  const b = base(produto({ estado: "rascunho", descricao: "Camisa", caracteristicas: ["Medidas: 1: 2"] }));
  assert.equal((await b.operacoes.ler(ctx("agente", "grafo-vendedor"), "camisa")).tipo, "erro");
  const r = await b.operacoes.ler(DONO, "camisa");
  assert.ok(r.tipo === "ok");
  assert.deepEqual(r.valor.caracteristicas, [{ nome: "Medidas", valor: "1: 2" }]);
  assert.equal(r.valor.doDono, false);
});

// ------------------------------------------------------------- as rotas

function montar(ligada: boolean) {
  const log = new Logger("com", { destino: { write: () => true } });
  const b = base(produto());
  const app = createApp(log, {
    log,
    credencial: CREDENCIAL,
    operacoes: {} as OperacoesDoCom,
    fichas: ligada ? b.operacoes : undefined,
  });
  const pedir = async (rota: string, corpo: Record<string, unknown>) =>
    (
      await app.request(rota, {
        method: "POST",
        headers: { [CABECALHO_INTERNO]: CREDENCIAL, [CABECALHO_TENANT]: TENANT },
        body: JSON.stringify({ ...corpo, actor: DONO.actor, trace_id: "t" }),
      })
    ).status;
  return { pedir, versaoLida: b.versaoLida };
}

test("as rotas: desligadas dão 501, sem forma 400, e o conflito 409", async () => {
  const { pedir, versaoLida } = montar(true);
  const corpo = { sku: "camisa", ...TEXTOS, versao: await versaoLida() };
  const desligada = montar(false).pedir;
  assert.equal(await desligada("/internal/product-details", { sku: "camisa" }), 501);
  assert.equal(await desligada("/internal/save-product-details", corpo), 501);
  assert.equal(await pedir("/internal/product-details", { sku: "camisa" }), 200);
  assert.equal(await pedir("/internal/product-details", {}), 400);
  assert.equal(await pedir("/internal/save-product-details", { ...corpo, versao: "v0" }), 409);
  assert.equal(await pedir("/internal/save-product-details", corpo), 200);
  for (const campos of [
    { sku: "" }, { descricao: 1 }, { garantia: [] }, { versao: 3 }, { caracteristicas: "Cor" },
    { caracteristicas: [null] }, { caracteristicas: [{ nome: "Cor" }] },
  ]) {
    assert.equal(await pedir("/internal/save-product-details", { ...corpo, ...campos }), 400, JSON.stringify(campos));
  }
});
