/**
 * As zonas de entrega da loja (KAM-396): casar um destino, gravar, e as duas rotas.
 *
 * A base é um duplo que guarda zonas. A taxa na encomenda mede-se no `orders.saga.test.ts`,
 * e o que só a base real prova (a corrida, a RLS, o prazo da instrução) corre nos ensaios
 * de `db/`.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import { Logger } from "@kamba/core-ts/logger";

import type { OperacoesDoCom } from "../src/adapters/registo_proprio/index.ts";
import { CABECALHO_INTERNO, CABECALHO_TENANT } from "../src/api/interna.ts";
import { createApp } from "../src/app.ts";
import {
  casarDestino,
  comEntrega,
  operacoesDasZonas,
  SQL_ALTERAR_ZONA,
  SQL_CRIAR_ZONA,
  SQL_ZONAS_ACTIVAS,
  SQL_ZONAS_DA_LOJA,
  type GravacaoDeZona,
  type ZonaDeEntrega,
} from "../src/entregas/index.ts";
import type { ClienteSql, ComTenant, Ctx } from "../src/port/index.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const DONO = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";
const CREDENCIAL = "ensaio-zonas";

const ctx = (kind: Ctx["actor"]["kind"] = "dono"): Ctx => ({
  tenantId: TENANT,
  actor: { kind, id: DONO },
  traceId: "trace-1",
});

let serie = 0;
function zona(nome: string, municipio: string, bairros: string[] = [], campos: Partial<ZonaDeEntrega> = {}): ZonaDeEntrega {
  return {
    id: `11111111-0000-4000-8000-${String(++serie).padStart(12, "0")}`,
    nome,
    provincia: "Luanda",
    municipio,
    bairros,
    precoMinor: 150_000n,
    currency: "AOA",
    activa: true,
    versao: 1,
    ...campos,
  };
}

// ------------------------------------------------------------- o destino

const KILAMBA = zona("Kilamba", "Belas", ["Kilamba", "Golf 2"]);
const ZANGO = zona("Zango", "Viana", ["Zango 1", "Zango 3", "Zango 8.000"]);
const VIANA = zona("Viana centro", "Viana", ["Vila de Viana", "Km 14"]);
const CAZENGA = zona("Cazenga", "Cazenga");
const ZONAS = [KILAMBA, ZANGO, VIANA, CAZENGA];

function lido(destino: string, zonas: readonly ZonaDeEntrega[] = ZONAS): string {
  const r = casarDestino(destino, zonas);
  if (r.resultado === "uma") return `${r.zona.nome}/${r.por}`;
  return r.resultado === "varias" ? r.zonas.map((z) => z.nome).sort().join("+") : "nenhuma";
}

test("um destino que nomeia uma zona casa pelo nome, pelo bairro ou pelo município", () => {
  for (const [destino, esperado] of [
    ["Kilamba", "Kilamba/nome"],
    ["no KILÂMBA", "Kilamba/nome"],
    ["Bairro do Golf 2", "Kilamba/bairro"],
    ["Zango 3, Viana", "Zango/bairro"],
    ["Rua 12, casa 4, Zango 3, Viana, Luanda", "Zango/bairro"],
    ["zango 8.000", "Zango/bairro"],
    ["Cazenga", "Cazenga/nome"],
    ["Hoji ya Henda, Cazenga", "Cazenga/nome"],
  ] as const) {
    assert.equal(lido(destino), esperado, destino);
  }
  assert.equal(lido("Belas"), "Kilamba/municipio");
});

test("um destino com duas zonas devolve as duas, e um que não se reconhece devolve nenhuma", () => {
  assert.equal(lido("Viana"), "Viana centro+Zango");
  assert.equal(lido("Kilamba ou Cazenga"), "nenhuma");
  assert.equal(lido("Kilamba, Cazenga"), "Cazenga+Kilamba");
  for (const destino of [
    "",
    "Talatona",
    "Kilamba Kiaxi",
    "perto do Kilamba",
    "em frente ao Zango 3",
    "Benfica, Belas",
    "Luanda",
    "923 456 789",
    "Talatona, na estrada para o Kilamba",
    "estrada para Viana",
    "não é no Kilamba",
  ]) {
    assert.equal(lido(destino), "nenhuma", destino);
  }
  assert.equal(lido("Kilamba", []), "nenhuma");
  for (const destino of ["para o Kilamba", "entregar para o Kilamba", "Kilamba, bloco X"]) {
    assert.equal(lido(destino), "Kilamba/nome", destino);
  }
});

test("uma zona com o nome do município não cobre os bairros que não lista", () => {
  const soAVila = [zona("Viana", "Viana", ["Vila de Viana"])];
  assert.equal(lido("Viana", soAVila), "Viana/nome");
  assert.equal(lido("Vila de Viana, Viana", soAVila), "Viana/nome");
  assert.equal(lido("Estalagem, Viana", soAVila), "nenhuma");
  assert.equal(lido("Zango 4, Viana, Luanda", soAVila), "nenhuma");
  assert.equal(lido("Estalagem, Viana", [zona("Viana", "Viana")]), "Viana/nome");
});

// ------------------------------------------------------------- gravar e ler

/** Uma base com zonas. `corrida` corre antes da escrita, e `falha` é a restrição que ela viola. */
function base(zonas: ZonaDeEntrega[] = [], { corrida = () => {}, falha = [] as string[] } = {}) {
  const autores: unknown[] = [];
  const linha = (z: ZonaDeEntrega) => ({ ...z, preco_minor: z.precoMinor.toString() });
  const cliente: ClienteSql = {
    async query(sql, parametros = []) {
      assert.equal(parametros[0], TENANT);
      if (sql === SQL_ZONAS_ACTIVAS) return { rows: zonas.filter((z) => z.activa).map(linha) };
      if (sql === SQL_ZONAS_DA_LOJA) return { rows: zonas.map(linha) };
      corrida();
      const restricao = falha.shift();
      if (restricao !== undefined) throw Object.assign(new Error("23514"), { constraint: restricao });
      const criar = sql === SQL_CRIAR_ZONA;
      if (!criar) assert.equal(sql, SQL_ALTERAR_ZONA);
      const [nome, provincia, municipio, bairros, preco, activa, autor] = parametros.slice(criar ? 1 : 3);
      const campos = {
        nome: String(nome), provincia: String(provincia), municipio: String(municipio),
        bairros: bairros as string[], precoMinor: BigInt(String(preco)), activa: activa === true,
      };
      autores.push(autor);
      if (criar) {
        if (zonas.some((z) => z.activa && z.nome.toLowerCase() === campos.nome.toLowerCase())) return { rows: [] };
        zonas.push(zona(campos.nome, campos.municipio, campos.bairros, campos));
        return { rows: [linha(zonas.at(-1) as ZonaDeEntrega)] };
      }
      const indice = zonas.findIndex((z) => z.id === parametros[1] && z.versao === parametros[2]);
      if (indice < 0) return { rows: [] };
      const antes = zonas[indice] as ZonaDeEntrega;
      zonas[indice] = { ...antes, ...campos, versao: antes.versao + 1 };
      return { rows: [linha(zonas[indice] as ZonaDeEntrega)] };
    },
  };
  const comTenant: ComTenant = async (tenantId, trabalho) => {
    assert.equal(tenantId, TENANT);
    return trabalho(cliente);
  };
  return { zonas, autores, operacoes: operacoesDasZonas(comTenant) };
}

const NOVA: GravacaoDeZona = {
  id: null, versao: 0, nome: "Kilamba", provincia: "Luanda", municipio: "Belas",
  bairros: ["Kilamba"], precoMinor: 150_000n, activa: true,
};

test("o dono cria uma zona, arrumada, e repetir o pedido devolve a mesma", async () => {
  const b = base();
  const pedido = { ...NOVA, nome: "  Kilamba ", bairros: ["Golf  2", "golf 2", " ", "Kilamba"] };
  const criada = await b.operacoes.gravar(ctx(), pedido);
  assert.ok(criada.tipo === "ok");
  assert.deepEqual([criada.valor.nome, criada.valor.bairros, criada.valor.versao], ["Kilamba", ["Golf 2", "Kilamba"], 1]);
  assert.deepEqual(await b.operacoes.gravar(ctx(), pedido), criada);
  assert.equal(b.zonas.length, 1);
  assert.deepEqual(b.autores, [DONO]);
  // Desligada também: uma zona a mais não se apaga.
  const desligada = { ...NOVA, nome: "Golf", activa: false };
  assert.deepEqual(await b.operacoes.gravar(ctx(), desligada), await b.operacoes.gravar(ctx(), desligada));
  assert.equal(b.zonas.length, 2);
});

test("alterar pede a versão lida, e a mesma alteração outra vez não é um conflito", async () => {
  const b = base([zona("Kilamba", "Belas", ["Kilamba"])]);
  const id = b.zonas[0]?.id ?? "";
  const nova = { ...NOVA, id, versao: 1, precoMinor: 200_000n };
  const mudada = await b.operacoes.gravar(ctx(), nova);
  assert.ok(mudada.tipo === "ok" && mudada.valor.versao === 2);
  assert.deepEqual(await b.operacoes.gravar(ctx(), nova), mudada);
  const velha = await b.operacoes.gravar(ctx(), { ...nova, precoMinor: 1n });
  assert.ok(velha.tipo === "conflito");
  assert.equal((velha.valor as ZonaDeEntrega).precoMinor, 200_000n);
});

test("outra gravação a meio dá conflito com o que ela deixou", async () => {
  const zonas = [zona("Kilamba", "Belas", ["Kilamba"])];
  const b = base(zonas, {
    corrida: () => { zonas[0] = { ...(zonas[0] as ZonaDeEntrega), precoMinor: 9n, versao: 2 }; },
  });
  const r = await b.operacoes.gravar(ctx(), { ...NOVA, id: zonas[0]?.id ?? "", versao: 1, precoMinor: 1n });
  assert.ok(r.tipo === "conflito");
  assert.equal((r.valor as ZonaDeEntrega).precoMinor, 9n);
});

test("dois nomes que o cliente lê como o mesmo não ficam activos, e um desligado não conta", async () => {
  const b = base([zona("Sapú", "Kilamba Kiaxi"), zona("Zango", "Viana", [], { activa: false })]);
  assert.equal((await b.operacoes.gravar(ctx(), { ...NOVA, nome: "SAPU" })).tipo, "conflito");
  assert.equal((await b.operacoes.gravar(ctx(), { ...NOVA, nome: "Zango" })).tipo, "ok");
});

test("a décima primeira zona activa é LIMIT_EXCEEDED, e um nome que chegou primeiro relê-se", async () => {
  const cheia = base([], { falha: ["delivery_zones_dez_activas"] });
  assert.deepEqual(await cheia.operacoes.gravar(ctx(), NOVA), { tipo: "erro", erro: "LIMIT_EXCEEDED" });
  const corrida = base([], { falha: ["delivery_zones_nome_uq"] });
  assert.equal((await corrida.operacoes.gravar(ctx(), NOVA)).tipo, "ok");
  const avaria = base([], { falha: ["outra_ck"] });
  await assert.rejects(() => avaria.operacoes.gravar(ctx(), NOVA));
});

test("só o dono grava, e o que a base recusaria não chega lá", async () => {
  const b = base();
  const recusados: readonly [string, Ctx, Partial<GravacaoDeZona>][] = [
    ["o Assistente", ctx("agente"), {}],
    ["nome vazio", ctx(), { nome: " " }],
    ["nome comprido", ctx(), { nome: "a".repeat(25) }],
    ["um telefone", ctx(), { nome: "923 456 789" }],
    ["um telefone num bairro", ctx(), { bairros: ["923456789"] }],
    ["uma ligação", ctx(), { nome: "loja.ao/x" }],
    ["município vazio", ctx(), { municipio: "" }],
    ["preço negativo", ctx(), { precoMinor: -1n }],
    ["bairros a mais", ctx(), { bairros: Array.from({ length: 51 }, (_, n) => `Bairro ${n}`) }],
    ["versão numa zona nova", ctx(), { versao: 1 }],
    ["identificador que não é um", ctx(), { id: "x", versao: 1 }],
  ];
  for (const [nome, quem, campos] of recusados) {
    assert.deepEqual(await b.operacoes.gravar(quem, { ...NOVA, ...campos }), { tipo: "erro", erro: "VALIDATION_ERROR" }, nome);
  }
  assert.deepEqual(b.zonas, []);
  assert.deepEqual(await b.operacoes.gravar(ctx(), { ...NOVA, id: DONO, versao: 1 }), { tipo: "erro", erro: "NOT_FOUND" });
});

test("o Assistente lê só as activas, e o dono também as desligadas", async () => {
  const b = base([zona("Kilamba", "Belas"), zona("Zango", "Viana", [], { activa: false })]);
  const nomes = async (quem: Ctx, todas: boolean) => {
    const r = await b.operacoes.listar(quem, { todas, destino: null });
    return r.tipo === "ok" ? r.valor.zonas.map((z) => z.nome) : r;
  };
  assert.deepEqual(await nomes(ctx("agente"), false), ["Kilamba"]);
  assert.deepEqual(await nomes(ctx(), true), ["Kilamba", "Zango"]);
  assert.deepEqual(await nomes(ctx("agente"), true), { tipo: "erro", erro: "VALIDATION_ERROR" });
  const casada = await b.operacoes.listar(ctx(), { todas: true, destino: "Zango" });
  assert.ok(casada.tipo === "ok");
  assert.deepEqual(casada.valor.destino, { resultado: "nenhuma" }, "uma zona desligada não casa");
});

// ------------------------------------------------------------- as rotas

/** O COM com as zonas, e o que foi para o registo. */
function montar(zonas: ZonaDeEntrega[] | undefined, operacoes: Partial<OperacoesDoCom> = {}) {
  const registo: string[] = [];
  const log = new Logger("com", { destino: { write: (l: string) => { registo.push(l); return true; } } });
  const app = createApp(log, {
    log,
    credencial: CREDENCIAL,
    operacoes: operacoes as OperacoesDoCom,
    zonas: zonas === undefined ? undefined : base(zonas).operacoes,
  });
  const pedir = async (rota: string, corpo: Record<string, unknown>, kind = "dono") => {
    const r = await app.request(rota, {
      method: "POST",
      headers: { [CABECALHO_INTERNO]: CREDENCIAL, [CABECALHO_TENANT]: TENANT },
      body: JSON.stringify({ ...corpo, actor: { kind, id: DONO }, trace_id: "t" }),
    });
    return [r.status, await r.json()] as [number, any];
  };
  return { pedir, registo };
}

const CORPO = {
  id: null, versao: 0, nome: "Kilamba", provincia: "Luanda", municipio: "Belas",
  bairros: [], preco_minor: "150000", currency: "AOA", activa: true,
};

test("com a flag desligada as duas rotas dão 501", async () => {
  const { pedir } = montar(undefined);
  assert.equal((await pedir("/internal/delivery-zones", {}))[0], 501);
  assert.equal((await pedir("/internal/save-delivery-zone", CORPO))[0], 501);
});

test("as rotas gravam, listam e casam, e o destino não vai para o registo", async () => {
  const { pedir, registo } = montar([]);
  const [estado, gravada] = await pedir("/internal/save-delivery-zone", CORPO);
  assert.equal(estado, 200);
  assert.equal(gravada.valor.precoMinor, "150000");
  const [, lista] = await pedir("/internal/delivery-zones", { destino: "Rua Secreta 7, Kilamba" }, "agente");
  assert.deepEqual([lista.valor.zonas.length, lista.valor.destino.resultado, lista.valor.destino.por], [1, "uma", "nome"]);
  assert.equal(registo.join("").includes("Secreta"), false);
});

test("um corpo sem forma é 400", async () => {
  const { pedir } = montar([]);
  for (const campos of [
    { currency: "USD" }, { currency: undefined }, { preco_minor: 1.5 }, { preco_minor: "-1" }, { bairros: "Kilamba" },
    { bairros: [1] }, { activa: "sim" }, { versao: "0" }, { id: 3 },
  ]) {
    assert.equal((await pedir("/internal/save-delivery-zone", { ...CORPO, ...campos }))[0], 400, JSON.stringify(campos));
  }
  for (const campos of [{ todas: "sim" }, { destino: 3 }, { destino: "a".repeat(301) }]) {
    assert.equal((await pedir("/internal/delivery-zones", campos))[0], 400, JSON.stringify(campos).slice(0, 40));
  }
});

const CARRINHO = {
  contact_id: DONO, draft_id: "d1", draft_version: 1, entrega_modo: "entrega", entrega_zona_id: DONO,
  linhas: [{ sku: "s", qty: 1 }], cart_id: "c", total_esperado_minor: "1", entrega_esperada_minor: "1",
};

test("a recusa da entrega leva o motivo e as zonas ao lado do código", async () => {
  const recusa = async () => ({
    tipo: "erro" as const, erro: "VALIDATION_ERROR" as const,
    entrega: { motivo: "zona_indisponivel" as const, zonas: [KILAMBA] },
  });
  const { pedir } = montar([], { proposeCart: recusa, createOrder: recusa });
  for (const rota of ["/internal/propose-cart", "/internal/create-order"]) {
    const [estado, corpo] = await pedir(rota, CARRINHO, "agente");
    assert.equal(estado, 400);
    assert.deepEqual([corpo.erro, corpo.motivo, corpo.zonas[0].id, corpo.zonas[0].precoMinor],
      ["VALIDATION_ERROR", "zona_indisponivel", KILAMBA.id, "150000"]);
  }
});

test("a zona e a taxa aceite vêm juntas, e só numa entrega", async () => {
  let chamadas = 0;
  const { pedir } = montar([], {
    createOrder: async () => { chamadas += 1; return { tipo: "erro", erro: "NOT_FOUND" }; },
  });
  for (const campos of [
    { entrega_modo: "levantamento" }, { entrega_zona_id: "kilamba" }, { entrega_esperada_minor: undefined },
    { entrega_zona_id: undefined }, { entrega_esperada_minor: 1.5 },
  ]) {
    assert.equal((await pedir("/internal/create-order", { ...CARRINHO, ...campos }))[0], 400, JSON.stringify(campos));
  }
  assert.equal(chamadas, 0);
  assert.equal((await pedir("/internal/create-order", CARRINHO))[0], 404);
});

test("um carrinho sem linhas não paga entrega", () => {
  const taxa = { zonaId: KILAMBA.id, zonaNome: "Kilamba", precoMinor: 150_000n };
  const vazio = { subtotalMinor: 0n, totalMinor: 0n, entrega: null, linhas: [] as number[] };
  assert.deepEqual(comEntrega(vazio, taxa), vazio);
  assert.equal(comEntrega({ ...vazio, subtotalMinor: 5n, linhas: [1] }, taxa).totalMinor, 150_005n);
});
