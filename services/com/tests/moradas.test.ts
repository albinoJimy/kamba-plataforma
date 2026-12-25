/**
 * A morada de uma entrega (KAM-395): o que falta, quem a lê, e as duas rotas.
 *
 * O cofre é um duplo. A cifra mede-se em `packages/core-ts/tests_bd/`, e a encomenda com a
 * morada em `db/tests_entrada/test_morada_de_entrega.py`.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import type { EstadoDaMorada } from "@kamba/core-ts/identity";
import { Logger } from "@kamba/core-ts/logger";

import type { OperacoesDoCom } from "../src/adapters/registo_proprio/index.ts";
import { CABECALHO_INTERNO, CABECALHO_TENANT } from "../src/api/interna.ts";
import { createApp } from "../src/app.ts";
import { opcoesDeEntrega } from "../src/entregas/index.ts";
import {
  moradaDaEncomenda,
  operacoesDasMoradas,
  type CofreDasMoradas,
  type MontagemDaMorada,
  type PedidoDeMorada,
} from "../src/moradas/index.ts";
import type { ComTenant, Ctx } from "../src/port/index.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const CONTACTO = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";
const KILAMBA = "11111111-0000-4000-8000-000000000001";
const ZANGO = "11111111-0000-4000-8000-000000000002";
const MORADA = "22222222-0000-4000-8000-000000000001";
const ENCOMENDA = "33333333-0000-4000-8000-000000000001";
const CREDENCIAL = "ensaio-moradas";
const SEGREDO = "Rua Secreta 7, casa azul";

const ctx = (kind: Ctx["actor"]["kind"] = "agente"): Ctx => ({ tenantId: TENANT, actor: { kind, id: "quem" }, traceId: "t" });

const linha = (id: string, nome: string, municipio: string, bairros: string[]) => ({
  id, nome, provincia: "Luanda", municipio, bairros, preco_minor: "150000", currency: "AOA", activa: true, versao: 1,
});
const comTenant: ComTenant = async (_, trabalho) =>
  trabalho({
    query: async () => ({
      rows: [linha(KILAMBA, "Kilamba", "Belas", ["Kilamba"]), linha(ZANGO, "Zango", "Viana", ["Zango 1", "Zango 3"])],
    }),
  });

/** Um cofre que junta como o verdadeiro, e guarda o que lhe pediram. */
function cofre() {
  const pedidos: Record<string, unknown>[] = [];
  let estado: EstadoDaMorada = { moradaId: MORADA, temBairro: false, temReferencia: false, temPin: false };
  const duplo: CofreDasMoradas = {
    async guardar(p) {
      pedidos.push({ ...p });
      if (p.moradaId !== null && p.moradaId !== MORADA) return null;
      const antes = p.moradaId === null ? { temBairro: false, temReferencia: false, temPin: false } : estado;
      estado = {
        moradaId: MORADA,
        temBairro: antes.temBairro || p.bairro !== undefined,
        temReferencia: antes.temReferencia || p.referencia !== undefined,
        temPin: antes.temPin,
      };
      return estado;
    },
    async ler(_, antes) {
      await antes({ query: async (sql: string, p?: readonly unknown[]) => { pedidos.push({ sql, p }); return { rows: [] }; } } as never);
      return { bairro: "Zango 1", referencia: SEGREDO, pin: null };
    },
  };
  return { duplo, pedidos, comPin: () => { estado = { ...estado, temPin: true }; } };
}

const PEDIDO: PedidoDeMorada = { contactId: CONTACTO, zonaId: KILAMBA, moradaId: null, bairro: null, referencia: null };

test("diz o que falta, uma coisa de cada vez, e o pin vale pela referência", async () => {
  const c = cofre();
  const { guardar } = operacoesDasMoradas(comTenant, c.duplo);
  const falta = async (campos: Partial<PedidoDeMorada>) => {
    const r = await guardar(ctx(), { ...PEDIDO, ...campos });
    return r.tipo === "ok" ? r.valor.falta : r;
  };
  // Um só bairro na zona não se pergunta.
  assert.equal(await falta({}), "referencia");
  assert.equal(await falta({ moradaId: MORADA, referencia: SEGREDO }), null);
  assert.equal(await falta({ zonaId: ZANGO, referencia: SEGREDO }), "bairro");
  assert.equal(await falta({ zonaId: ZANGO, bairro: "Zango 3" }), "referencia");
  c.comPin();
  assert.equal(await falta({ zonaId: ZANGO, moradaId: MORADA }), null);
});

test("o texto entra numa linha e cortado, e o que não diz nada é como não vir", async () => {
  const c = cofre();
  const { guardar } = operacoesDasMoradas(comTenant, c.duplo);
  await guardar(ctx(), { ...PEDIDO, referencia: "  Rua 7,\n\n casa\u0000 azul " });
  await guardar(ctx(), { ...PEDIDO, referencia: "a".repeat(5_000), bairro: "b".repeat(500) });
  await guardar(ctx(), { ...PEDIDO, referencia: " .,! ", bairro: "" });
  // Um símbolo ocupa duas posições, e o cofre conta-as: corta-se por elas, sem deixar meio.
  await guardar(ctx(), { ...PEDIDO, referencia: "a" + "🏠".repeat(300) });
  assert.equal(c.pedidos[3]?.["referencia"], "a" + "🏠".repeat(149));
  assert.equal(c.pedidos[0]?.["referencia"], "Rua 7, casa azul");
  assert.deepEqual([String(c.pedidos[1]?.["referencia"]).length, String(c.pedidos[1]?.["bairro"]).length], [300, 80]);
  assert.deepEqual([c.pedidos[2]?.["referencia"], c.pedidos[2]?.["bairro"]], [undefined, undefined]);
});

test("um bairro de outra zona, uma zona que não está activa e uma morada que já não serve", async () => {
  const c = cofre();
  const { guardar } = operacoesDasMoradas(comTenant, c.duplo);
  const outra = await guardar(ctx(), { ...PEDIDO, bairro: "Zango 1" });
  assert.ok(outra.tipo === "erro" && "morada" in outra);
  assert.deepEqual([outra.morada.motivo, outra.morada.zona?.id], ["bairro_de_outra_zona", ZANGO]);
  const nenhuma = await guardar(ctx(), { ...PEDIDO, zonaId: CONTACTO });
  assert.ok(nenhuma.tipo === "erro" && "morada" in nenhuma && nenhuma.morada.motivo === "zona_indisponivel");
  assert.deepEqual(c.pedidos, [], "nada disto chega ao cofre");
  assert.deepEqual(await guardar(ctx(), { ...PEDIDO, moradaId: CONTACTO }), { tipo: "erro", erro: "NOT_FOUND" });
  assert.deepEqual(await guardar(ctx(), { ...PEDIDO, contactId: "x" }), { tipo: "erro", erro: "VALIDATION_ERROR" });
});

test("só o dono lê a morada, nos estados em que precisa dela, e a leitura fica auditada sem o texto", async () => {
  const c = cofre();
  const montagem = (estado: string, com: CofreDasMoradas | null = c.duplo): MontagemDaMorada => ({
    cofre: com,
    lerEncomenda: async () =>
      ({ tipo: "ok", valor: { orderId: ENCOMENDA, contactId: CONTACTO, estado } }) as never,
  });
  const nada = { tipo: "erro", erro: "NOT_FOUND" };
  assert.deepEqual(await moradaDaEncomenda(montagem("paga"), ctx("agente"), ENCOMENDA), nada);
  assert.deepEqual(await moradaDaEncomenda(montagem("paga"), ctx("dono"), "x"), nada);
  assert.deepEqual(await moradaDaEncomenda(montagem("entregue"), ctx("dono"), ENCOMENDA), nada);
  assert.deepEqual(c.pedidos, []);
  assert.deepEqual(await moradaDaEncomenda(montagem("paga", null), ctx("dono"), ENCOMENDA), { tipo: "erro", erro: "UPSTREAM_DOWN" });
  assert.deepEqual(await moradaDaEncomenda(montagem("paga"), ctx("dono"), ENCOMENDA), {
    tipo: "ok",
    valor: { orderId: ENCOMENDA, bairro: "Zango 1", referencia: SEGREDO, pin: null },
  });
  assert.equal(c.pedidos.length, 1);
  assert.match(String(c.pedidos[0]?.["sql"]), /'order\.address_view'/);
  assert.equal(JSON.stringify(c.pedidos).includes("Secreta"), false);
});

test("KAM-401: em dinheiro na entrega a morada vê-se por pagar, só se a base diz que já se prepara", async () => {
  const c = cofre();
  const montagem = (mais: object): MontagemDaMorada => ({
    cofre: c.duplo,
    lerEncomenda: async () =>
      ({ tipo: "ok", valor: { orderId: ENCOMENDA, contactId: CONTACTO, estado: "aguarda_pagamento", ...mais } }) as never,
  });
  assert.deepEqual(await moradaDaEncomenda(montagem({}), ctx("dono"), ENCOMENDA), { tipo: "erro", erro: "NOT_FOUND" });
  assert.deepEqual(c.pedidos, []);
  assert.equal((await moradaDaEncomenda(montagem({ contactoAntesDePaga: true }), ctx("dono"), ENCOMENDA)).tipo, "ok");
  assert.match(String(c.pedidos[0]?.["sql"]), /'order\.address_view'/);
});

test("a loja oferece a entrega só com zonas, e o levantamento sempre que não haja mais nada", () => {
  const zona = { id: KILAMBA } as never;
  assert.deepEqual(opcoesDeEntrega([], false, null).modalidades, ["levantamento"]);
  assert.deepEqual(opcoesDeEntrega([zona], false, null).modalidades, ["entrega"]);
  assert.deepEqual(opcoesDeEntrega([zona], true, null).modalidades, ["levantamento", "entrega"]);
  const recusa = { entrega: { motivo: "zona_em_falta", zonas: [] } } as never;
  assert.equal(opcoesDeEntrega([zona], true, recusa).motivo, "zona_em_falta");
});

// ------------------------------------------------------------- as rotas

function montar(comMoradas = true, operacoes: Partial<OperacoesDoCom> = {}) {
  const registo: string[] = [];
  const log = new Logger("com", { destino: { write: (l: string) => { registo.push(l); return true; } } });
  const c = cofre();
  const app = createApp(log, {
    log,
    credencial: CREDENCIAL,
    operacoes: operacoes as OperacoesDoCom,
    moradas: comMoradas ? operacoesDasMoradas(comTenant, c.duplo) : undefined,
  });
  const pedir = async (rota: string, corpo: Record<string, unknown>) => {
    const r = await app.request(rota, {
      method: "POST",
      headers: { [CABECALHO_INTERNO]: CREDENCIAL, [CABECALHO_TENANT]: TENANT },
      body: JSON.stringify({ ...corpo, actor: { kind: "agente", id: "a" }, trace_id: "t" }),
    });
    return [r.status, await r.json()] as [number, any];
  };
  return { pedir, registo };
}

const CORPO = { contact_id: CONTACTO, zona_id: KILAMBA };

test("a rota responde o que há e o que falta, sem repetir o texto nem o pôr no registo", async () => {
  assert.equal((await montar(false).pedir("/internal/save-delivery-address", CORPO))[0], 501);
  const { pedir, registo } = montar();
  const [estado, corpo] = await pedir("/internal/save-delivery-address", { ...CORPO, referencia: SEGREDO });
  assert.equal(estado, 200);
  assert.deepEqual(corpo.valor, { morada_id: MORADA, falta: null, tem_bairro: false, tem_referencia: true, tem_pin: false });
  const [recusada, outra] = await pedir("/internal/save-delivery-address", { ...CORPO, bairro: "Zango 1", referencia: SEGREDO });
  assert.deepEqual([recusada, outra.erro, outra.motivo, outra.zona.precoMinor], [400, "VALIDATION_ERROR", "bairro_de_outra_zona", "150000"]);
  assert.equal(registo.join("").includes("Secreta"), false);
  assert.equal(registo.join("").includes("Zango"), false);
  for (const campos of [{ contact_id: 1 }, { zona_id: null }, { referencia: 7 }, { bairro: {} }, { morada_id: 1 }]) {
    assert.equal((await pedir("/internal/save-delivery-address", { ...CORPO, ...campos }))[0], 400, JSON.stringify(campos));
  }
  assert.equal((await pedir("/internal/order-address", {}))[0], 400);
});

test("a morada só vem com uma zona de entrega, e chega à criação tal como veio", async () => {
  const pedidos: unknown[] = [];
  const { pedir } = montar(true, {
    createOrder: async (_, p) => { pedidos.push(p.moradaId); return { tipo: "erro", erro: "VALIDATION_ERROR", morada: { motivo: "morada_em_falta" } }; },
  });
  const carrinho = {
    contact_id: CONTACTO, draft_id: "d1", draft_version: 1, entrega_modo: "entrega", entrega_zona_id: KILAMBA,
    linhas: [{ sku: "s", qty: 1 }], cart_id: "c", total_esperado_minor: "1", entrega_esperada_minor: "1", morada_id: MORADA,
  };
  const [estado, corpo] = await pedir("/internal/create-order", carrinho);
  assert.deepEqual([estado, corpo.motivo, pedidos], [400, "morada_em_falta", [MORADA]]);
  for (const campos of [{ morada_id: "x" }, { entrega_modo: "levantamento", entrega_zona_id: undefined, entrega_esperada_minor: undefined }]) {
    const [recusado, r] = await pedir("/internal/create-order", { ...carrinho, ...campos });
    assert.deepEqual([recusado, r.motivo], [400, undefined], JSON.stringify(campos));
  }
  assert.equal(pedidos.length, 1);
});
