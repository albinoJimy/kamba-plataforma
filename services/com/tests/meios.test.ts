/**
 * Os meios de pagamento (KAM-400): quais estão activos, o que o dono pode ligar, a
 * mudança depois da encomenda, e a rota.
 *
 * A base é um duplo. O SQL, a RLS e a corrida entre dois toques correm contra PostgreSQL
 * em `db/tests_entrada/test_meios_de_pagamento.py`; o meio na criação, no `orders.saga.test.ts`.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import { SQL_LER_DEFINICOES } from "@kamba/core-ts/definicoes";
import { Logger } from "@kamba/core-ts/logger";
import { SQL_TRANCAR_COBRANCA_DA_ENCOMENDA } from "@kamba/core-ts/pagamentos";
import { SQL_TECTO } from "@kamba/core-ts/ten";

import type { OperacoesDoCom } from "../src/adapters/registo_proprio/index.ts";
import { CABECALHO_INTERNO, CABECALHO_TENANT } from "../src/api/interna.ts";
import { createApp } from "../src/app.ts";
import { operacoesDasDefinicoes, SQL_GRAVAR_DEFINICAO } from "../src/definicoes/index.ts";
import {
  MEIOS_DE_PAGAMENTO,
  type MeioDePagamento,
  meiosActivos,
  meiosComQuemConfirme,
  meiosOferecidos,
  mudarMeio,
  SQL_CONTAS_DOS_MEIOS,
} from "../src/meios/index.ts";
import { SQL_MEIO_DA_ENCOMENDA, SQL_MUDAR_MEIO } from "../src/meios/mudanca.ts";
import { SQL_CONFIRMACOES_PARADAS, SQL_HA_DUAS_PESSOAS } from "../src/meios/segunda_pessoa.ts";
import { SQL_EMITIR, type Encomendas } from "../src/orders/index.ts";
import { SQL_CABE_POR_ENTREGAR, SQL_LIMITES_DA_CONFIANCA } from "../src/orders/tecto.ts";
import type { ClienteSql, Ctx } from "../src/port/index.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const ORDEM = "11111111-1111-4111-8111-111111111111";
const CLIENTE = "22222222-2222-4222-8222-222222222222";
const CREDENCIAL = "ensaio-meios";

const MANUAL = { provider: "manual", estado: "ativo", com_instrucoes: true };
const EXPRESS = { provider: "proxypay_rps", estado: "teste_sandbox_ok", com_instrucoes: false };

type Definicoes = Readonly<Record<string, boolean | number>>;

function base(contas: readonly Record<string, unknown>[], definicoes: Definicoes = {}, encomenda?: Record<string, unknown>, porEntregar?: string) {
  const consultas: string[] = [];
  const emitidos: unknown[][] = [];
  const gravadas: unknown[] = [];
  const mudancas: (readonly unknown[])[] = [];
  /** O que se perguntou à `por_entregar_cabe`; sem `porEntregar`, a regra está desligada. */
  const conferidas: (readonly unknown[])[] = [];
  const linha = encomenda === undefined ? undefined : {
    id: ORDEM, numero_publico: "K0001", estado: "aguarda_pagamento", confirmacao_dono: "nao_aplicavel",
    total_minor: "1000000", entrega_modo: "levantamento", meio_pagamento: "transferencia", cobranca_estado: "emitida",
    cobranca_metodo: "manual", cobranca_vencida: false, ...encomenda,
  };
  // As duas leituras de tabela, que no registo real só passam pelo repo-base.
  const ler = (sql: string, v: readonly unknown[]): readonly Record<string, unknown>[] | null => {
    if (sql === SQL_CONTAS_DOS_MEIOS) return contas;
    if (sql !== SQL_LER_DEFINICOES) return null;
    return (v[1] as string[]).filter((c) => c in definicoes).map((chave) => ({ chave, versao: 1, valor: definicoes[chave] }));
  };
  const cliente: ClienteSql = {
    async query(sql, v = []) {
      consultas.push(sql);
      const lidas = ler(sql, v);
      if (lidas !== null) return { rows: lidas };
      if (sql === SQL_GRAVAR_DEFINICAO) {
        gravadas.push(v[1]);
        return { rows: [{ versao: v[2] }] };
      }
      if (sql === SQL_EMITIR) {
        emitidos.push([v[0], JSON.parse(String(v[5]))]);
        return { rows: [{ event_id: "e" }] };
      }
      assert.equal(sql, SQL_TRANCAR_COBRANCA_DA_ENCOMENDA);
      return { rows: [] };
    },
  };
  const e = {
    ctx: { tenantId: TENANT, actor: { kind: "agente", id: "a" }, traceId: "t" },
    // O `emitir` do registo real: a tranca e o `evt_emitir`, e nenhuma leitura de tabela.
    emitir: {
      async query(sql: string, v: readonly unknown[] = []) {
        if (sql === SQL_CABE_POR_ENTREGAR) {
          conferidas.push(v);
          return { rows: [{ cabe: porEntregar }] };
        }
        assert.ok([SQL_EMITIR, SQL_TRANCAR_COBRANCA_DA_ENCOMENDA].includes(sql), sql);
        return cliente.query(sql, v);
      },
    },
    repo: {
      tenantId: TENANT,
      async noTenant(sql: string, v: readonly unknown[] = []) {
        consultas.push(sql);
        const lidas = ler(sql, [TENANT, ...v]);
        if (lidas !== null) return lidas;
        if (sql === SQL_MEIO_DA_ENCOMENDA) return linha === undefined || v[1] !== CLIENTE ? [] : [{ ...linha }];
        if (sql === SQL_LIMITES_DA_CONFIANCA) return [{ tecto_pedido_minor: "5000000", por_entregar_max_minor: porEntregar === undefined ? null : "25000000" }];
        assert.equal(sql, SQL_MUDAR_MEIO);
        if (linha === undefined || encomenda?.["paga_a_meio"] === true) return [];
        linha.meio_pagamento = String(v[1]);
        mudancas.push(v);
        return [{ id: ORDEM }];
      },
    },
  } as unknown as Encomendas;
  return { cliente, e, consultas, emitidos, gravadas, mudancas, conferidas };
}

const LIGADOS: Definicoes = { "pagamento.numerario_loja": true, "pagamento.numerario_entrega": true };

for (const [nome, contas, definicoes, modo, esperados] of [
  ["as duas contas e tudo ligado, para entregar", [MANUAL, EXPRESS], LIGADOS, "entrega", [...MEIOS_DE_PAGAMENTO]],
  ["para levantar, nao ha numerario na entrega", [MANUAL, EXPRESS], LIGADOS, "levantamento", ["transferencia", "multicaixa_express", "numerario_loja"]],
  ["sem o dono escolher, so o que ja recebia", [MANUAL, EXPRESS], {}, "entrega", ["transferencia", "multicaixa_express"]],
  ["o dono desligou a transferencia", [MANUAL, EXPRESS], { "pagamento.transferencia": false }, "entrega", ["multicaixa_express"]],
  ["so a conta manual", [MANUAL], {}, "entrega", ["transferencia"]],
  ["a manual sem instrucoes nao recebe transferencias", [{ ...MANUAL, com_instrucoes: false }], LIGADOS, "entrega", ["numerario_loja", "numerario_entrega"]],
  ["so a conta do facilitador", [EXPRESS], LIGADOS, "entrega", ["multicaixa_express"]],
  ["a do facilitador suspensa tira todos", [{ ...EXPRESS, estado: "suspenso" }, MANUAL], LIGADOS, "entrega", []],
  ["a manual suspensa tira so os dela", [EXPRESS, { ...MANUAL, estado: "suspenso" }], LIGADOS, "entrega", ["multicaixa_express"]],
  ["sem contas, nenhum", [], LIGADOS, "entrega", []],
] as readonly [string, readonly Record<string, unknown>[], Definicoes, string, readonly string[]][]) {
  test(`meios activos: ${nome}`, async () => {
    assert.deepEqual(await meiosActivos(base(contas, definicoes).e, MEIOS_DE_PAGAMENTO, modo), esperados);
  });
}

test("a plataforma so oferece o que a variavel diz, pela ordem dela, e um nome errado para o arranque", async () => {
  assert.deepEqual(meiosOferecidos({}), []);
  assert.deepEqual(meiosOferecidos({ COM_MEIOS_DE_PAGAMENTO: " multicaixa_express, transferencia ," }), ["transferencia", "multicaixa_express"]);
  assert.throws(() => meiosOferecidos({ COM_MEIOS_DE_PAGAMENTO: "1" }), /desconhecido/);
  assert.deepEqual(await meiosActivos(base([MANUAL, EXPRESS], LIGADOS).e, ["transferencia"], "entrega"), ["transferencia"]);
  const nada = base([MANUAL]);
  assert.deepEqual(await meiosActivos(nada.e, [], "entrega"), []);
  assert.deepEqual(nada.consultas, [], "desligada, nem se vai a base");
});

// ------------------------------------------------------- as definições da loja

const DONO: Ctx = { tenantId: TENANT, actor: { kind: "dono", id: "d" }, traceId: "t" };

function definicoesDe(b: ReturnType<typeof base>, oferecidos: readonly MeioDePagamento[]) {
  return operacoesDasDefinicoes(async (_t, trabalho) => trabalho(b.cliente), oferecidos);
}

test("um meio so se liga com a conta dele, e desliga-se sempre", async () => {
  const chave = "pagamento.numerario_loja";
  const sem = base([EXPRESS]);
  assert.deepEqual(await definicoesDe(sem, MEIOS_DE_PAGAMENTO).alterar(DONO, { chave, valor: true, versao: 0 }), { tipo: "erro", erro: "NOT_FOUND" });
  assert.deepEqual(sem.gravadas, []);
  const com = base([MANUAL]);
  assert.equal((await definicoesDe(com, MEIOS_DE_PAGAMENTO).alterar(DONO, { chave, valor: true, versao: 0 })).tipo, "ok");
  const ligada = base([], { "pagamento.transferencia": true });
  assert.equal(
    (await definicoesDe(ligada, MEIOS_DE_PAGAMENTO).alterar(DONO, { chave: "pagamento.transferencia", valor: false, versao: 1 })).tipo,
    "ok",
  );
  assert.deepEqual([com.gravadas, ligada.gravadas], [[chave], ["pagamento.transferencia"]]);
});

test("o meio que a plataforma nao oferece nao aparece nem se grava", async () => {
  const b = base([MANUAL]);
  const operacoes = definicoesDe(b, ["transferencia"]);
  const r = await operacoes.listar(DONO);
  assert.ok(r.tipo === "ok");
  assert.deepEqual(r.valor.itens.map((i) => i.chave), [
    "atendimento.silencio_dono_min", "pagamentos.prazo_devolucao_dias", "lembretes.marcacao",
    "lembretes.marcacao_antecedencia_h", "pagamento.transferencia", "carrinho.guardar_dias", "carrinho.lembrar",
    "carrinho.lembrar_apos_min", "carrinho.sugerir", "cliente.pedir_segundo_contacto", "cliente.pedir_email", "cliente.pedir_observacoes",
    "cliente.exigir_nif",
    "encomendas.conferencia", "encomendas.preparacao_prazo_h", "encomendas.falta_seguir", "encomendas.falta_reembolso",
    "encomendas.cancelar_paga", "encomendas.aprovar", "encomendas.aprovacao_prazo_min", "entregas.transito_prazo_h", "entregas.periodo_manha", "entregas.periodo_tarde",
    "entregas.periodo_noite",
  ]);
  assert.deepEqual(await operacoes.alterar(DONO, { chave: "pagamento.numerario_loja", valor: true, versao: 0 }), {
    tipo: "erro", erro: "VALIDATION_ERROR",
  });
});

// ------------------------------------------------------------------ a mudança

const PEDIDO = { orderId: ORDEM, contactId: CLIENTE };

test("sem meio so le: o de agora e os que ha, sem tranca e sem evento", async () => {
  const b = base([MANUAL, EXPRESS], {}, {});
  assert.deepEqual(await mudarMeio(b.e, MEIOS_DE_PAGAMENTO, PEDIDO), {
    tipo: "ok",
    valor: { orderId: ORDEM, numeroPublico: "K0001", meio: "transferencia", meios: ["transferencia", "multicaixa_express"], mudou: false },
  });
  assert.ok(!b.consultas.includes(SQL_TRANCAR_COBRANCA_DA_ENCOMENDA));
  assert.deepEqual(b.emitidos, []);
});

test("muda: a tranca primeiro, a coluna, e o evento; com a cobranca ja trocada, o toque igual nao emite outro", async () => {
  const b = base([MANUAL, EXPRESS], {}, {});
  const r = await mudarMeio(b.e, MEIOS_DE_PAGAMENTO, { ...PEDIDO, meio: "multicaixa_express" });
  assert.ok(r.tipo === "ok");
  assert.deepEqual([r.valor.mudou, r.valor.meio], [true, "multicaixa_express"]);
  assert.equal(b.consultas[0], SQL_TRANCAR_COBRANCA_DA_ENCOMENDA);
  assert.deepEqual(b.emitidos, [["order.payment_method_changed", { order_id: ORDEM, meio: "multicaixa_express" }]]);
  const trocada = base([MANUAL, EXPRESS], {}, { meio_pagamento: "multicaixa_express", cobranca_metodo: "referencia" });
  const outra = await mudarMeio(trocada.e, MEIOS_DE_PAGAMENTO, { ...PEDIDO, meio: "multicaixa_express" });
  assert.ok(outra.tipo === "ok" && !outra.valor.mudou);
  assert.deepEqual(trocada.emitidos, []);
});

test("mudar de meio pede a base o prazo do meio novo, e sem a flag nenhum (KAM-398)", async () => {
  for (const [ligada, prazo] of [[true, 600], [false, null]] as const) {
    const b = base([MANUAL, EXPRESS], { "reserva.prazo_multicaixa_express_min": 600 }, {});
    assert.equal((await mudarMeio(b.e, MEIOS_DE_PAGAMENTO, { ...PEDIDO, meio: "multicaixa_express" }, { prazoDaLoja: ligada })).tipo, "ok");
    assert.deepEqual(b.mudancas, [[ORDEM, "multicaixa_express", prazo]]);
  }
});

test("a cobranca que ficou para tras: pedir o mesmo meio emite outra vez, e so enquanto se muda", async () => {
  const evento = [["order.payment_method_changed", { order_id: ORDEM, meio: "multicaixa_express" }]];
  for (const [campos, emitidos] of [
    [{ cobranca_metodo: "manual" }, evento],
    [{ cobranca_metodo: "referencia", cobranca_estado: "cancelada" }, evento],
    [{ cobranca_metodo: null, cobranca_estado: null }, []],
    [{ cobranca_metodo: "manual", cobranca_estado: "paga" }, []],
  ] as const) {
    const b = base([MANUAL, EXPRESS], {}, { meio_pagamento: "multicaixa_express", ...campos });
    const r = await mudarMeio(b.e, MEIOS_DE_PAGAMENTO, { ...PEDIDO, meio: "multicaixa_express" });
    assert.ok(r.tipo === "ok");
    assert.deepEqual([r.valor.mudou, b.emitidos], [emitidos.length > 0, emitidos], JSON.stringify(campos));
  }
});

test("uma encomenda de antes diz o meio pela cobranca que tem", async () => {
  for (const [metodo, meio] of [["referencia", "multicaixa_express"], ["manual", "transferencia"], [null, null]] as const) {
    const b = base([MANUAL], {}, { meio_pagamento: null, cobranca_metodo: metodo });
    const r = await mudarMeio(b.e, MEIOS_DE_PAGAMENTO, PEDIDO);
    assert.ok(r.tipo === "ok");
    assert.equal(r.valor.meio, meio);
  }
});

test("por aceitar pela loja nao se muda, e diz-se porque", async () => {
  const b = base([MANUAL, EXPRESS], {}, { estado: "criada", confirmacao_dono: "pendente" });
  const r = await mudarMeio(b.e, MEIOS_DE_PAGAMENTO, { ...PEDIDO, meio: "multicaixa_express" });
  assert.deepEqual(r, { tipo: "erro", erro: "VALIDATION_ERROR", meio: { motivo: "por_aceitar", meios: [] } });
  assert.deepEqual(b.emitidos, []);
});

for (const campos of [
  { estado: "paga" },
  { estado: "expirada" },
  { cobranca_estado: "pendente_confirmacao" },
  { cobranca_estado: "paga" },
  { cobranca_vencida: true },
  { cobranca_com_recebido: true },
  { paga_a_meio: true },
]) {
  test(`nao se muda com ${JSON.stringify(campos)}`, async () => {
    const b = base([MANUAL, EXPRESS], {}, campos);
    const r = await mudarMeio(b.e, MEIOS_DE_PAGAMENTO, { ...PEDIDO, meio: "multicaixa_express" });
    assert.deepEqual(r, { tipo: "erro", erro: "VALIDATION_ERROR", meio: { motivo: "pagamento_em_curso", meios: [] } });
    assert.deepEqual(b.emitidos, []);
  });
}

test("um meio desligado devolve os activos, e a encomenda de outro cliente nao existe", async () => {
  const b = base([MANUAL], {}, { meio_pagamento: "multicaixa_express" });
  assert.deepEqual(await mudarMeio(b.e, MEIOS_DE_PAGAMENTO, { ...PEDIDO, meio: "numerario_loja" }), {
    tipo: "erro", erro: "VALIDATION_ERROR", meio: { motivo: "meio_inactivo", meios: ["transferencia"] },
  });
  for (const pedido of [{ ...PEDIDO, contactId: ORDEM }, { ...PEDIDO, orderId: "x" }]) {
    assert.deepEqual(await mudarMeio(b.e, MEIOS_DE_PAGAMENTO, pedido), { tipo: "erro", erro: "NOT_FOUND" });
  }
});

test("KAM-676: so se passa a pagar antes se ainda cabe, sem contar a propria encomenda", async () => {
  const nova = (cabe: string) => base([MANUAL, EXPRESS], LIGADOS, { meio_pagamento: "numerario_loja", cobranca_metodo: "cod" }, cabe);
  const cheia = nova("acima_do_limite");
  const vista = await mudarMeio(cheia.e, MEIOS_DE_PAGAMENTO, PEDIDO);
  assert.ok(vista.tipo === "ok");
  assert.deepEqual(vista.valor.meios, ["numerario_loja"]);
  assert.deepEqual(await mudarMeio(cheia.e, MEIOS_DE_PAGAMENTO, { ...PEDIDO, meio: "transferencia" }), {
    tipo: "erro", erro: "VALIDATION_ERROR", meio: { motivo: "meio_inactivo", meios: ["numerario_loja"] },
  });
  assert.deepEqual(cheia.emitidos, []);
  assert.deepEqual(cheia.conferidas, [["1000000", ORDEM, null, false], ["1000000", ORDEM, null, true]]);
  const livre = nova("cabe");
  const r = await mudarMeio(livre.e, MEIOS_DE_PAGAMENTO, { ...PEDIDO, meio: "transferencia" });
  assert.ok(r.tipo === "ok" && r.valor.mudou);
});

// ------------------------------------------------- a regra das duas pessoas

/** A `base`, com o limiar das duas pessoas e quem a loja tem para confirmar. */
function comLimiar(contas: readonly Record<string, unknown>[], haDuas: boolean, encomenda?: Record<string, unknown>, paradas = false) {
  const b = base(contas, LIGADOS, { total_minor: "2000001", ...encomenda });
  const { emitir, repo } = b.e;
  const e = {
    ...b.e,
    emitir: {
      query: async (sql: string, v: readonly unknown[] = []) =>
        sql === SQL_TECTO ? { rows: [{ tecto: "2000000" }] } : emitir.query(sql, v),
    },
    repo: {
      ...repo,
      noTenant: async (sql: string, v: readonly unknown[] = []) =>
        sql === SQL_CONFIRMACOES_PARADAS ? (paradas ? [{ paradas: 1 }] : []) : sql === SQL_HA_DUAS_PESSOAS ? (haDuas ? [{ ha: 1 }] : []) : repo.noTenant(sql, v),
    },
  } as unknown as Encomendas;
  return { ...b, e };
}

test("KAM-433: acima do limiar sem duas pessoas, sobra o que se confirma sozinho", async () => {
  const todos = ["transferencia", "multicaixa_express", "numerario_loja"] as const;
  for (const [contas, haDuas, total, escolha, esperado] of [
    [[MANUAL, EXPRESS], false, 2_000_001n, todos, ["multicaixa_express"]],
    [[MANUAL, EXPRESS], false, 2_000_000n, todos, todos],
    [[MANUAL, EXPRESS], true, 2_000_001n, todos, todos],
    [[MANUAL], false, 2_000_001n, ["transferencia"], "sem_quem_confirme"],
    // Ninguém pergunta o meio: cobra-se pelo facilitador se a loja o tem.
    [[MANUAL], false, 2_000_001n, null, "sem_quem_confirme"],
    [[MANUAL, EXPRESS], false, 2_000_001n, null, []],
    // Uma loja sem conta nenhuma não é este caso.
    [[], false, 2_000_001n, null, []],
    [[], false, 2_000_001n, [], []],
  ] as readonly [readonly Record<string, unknown>[], boolean, bigint, readonly MeioDePagamento[] | null, unknown][]) {
    assert.deepEqual(await meiosComQuemConfirme(comLimiar(contas, haDuas).e, CLIENTE, total, escolha), esperado);
  }
});

test("KAM-495: com as confirmacoes paradas, abaixo do limiar tambem so sobra o que se confirma sozinho", async () => {
  const todos = ["transferencia", "multicaixa_express", "numerario_loja"] as const;
  assert.deepEqual(
    await meiosComQuemConfirme(comLimiar([MANUAL, EXPRESS], true, {}, true).e, CLIENTE, 100n, todos), ["multicaixa_express"]);
  assert.equal(
    await meiosComQuemConfirme(comLimiar([MANUAL], true, {}, true).e, CLIENTE, 100n, ["transferencia"]), "sem_quem_confirme");
});

test("KAM-433: nao se muda para a conta manual sem duas pessoas, e com a flag desligada muda-se", async () => {
  const pedido = { ...PEDIDO, meio: "transferencia" } as const;
  const express = { meio_pagamento: "multicaixa_express", cobranca_metodo: "referencia" };
  const b = comLimiar([MANUAL, EXPRESS], false, express);
  assert.deepEqual(await mudarMeio(b.e, MEIOS_DE_PAGAMENTO, pedido, { duasPessoas: true }), {
    tipo: "erro", erro: "VALIDATION_ERROR", meio: { motivo: "meio_inactivo", meios: ["multicaixa_express"] },
  });
  assert.deepEqual(b.emitidos, []);
  assert.equal((await mudarMeio(comLimiar([MANUAL, EXPRESS], true, express).e, MEIOS_DE_PAGAMENTO, pedido, { duasPessoas: true })).tipo, "ok");
  assert.equal((await mudarMeio(comLimiar([MANUAL, EXPRESS], false, express).e, MEIOS_DE_PAGAMENTO, pedido)).tipo, "ok");
});

// --------------------------------------------------------------------- a API

function montar(operacoes: Partial<OperacoesDoCom>) {
  const registo: string[] = [];
  const log = new Logger("com", { destino: { write: (l: string) => (registo.push(l), true) } });
  const app = createApp(log, { log, operacoes: operacoes as OperacoesDoCom, credencial: CREDENCIAL });
  const pedir = async (rota: string, corpo: Record<string, unknown>): Promise<[number, any]> => {
    const r = await app.request(rota, {
      method: "POST",
      headers: { "content-type": "application/json", [CABECALHO_INTERNO]: CREDENCIAL, [CABECALHO_TENANT]: TENANT },
      body: JSON.stringify({ actor: { kind: "agente", id: "a" }, trace_id: "t", ...corpo }),
    });
    return [r.status, await r.json()];
  };
  return { pedir, registo };
}

const CARRINHO = {
  contact_id: CLIENTE, draft_id: "d", draft_version: 1, entrega_modo: "levantamento",
  linhas: [{ sku: "a", qty: 1 }], total_esperado_minor: "1", cart_id: "c",
};

test("a proposta leva os meios a quem os pede, e uma loja sem nenhum fica no registo", async () => {
  const { pedir, registo } = montar({
    async proposeCart(_ctx, _rascunho, _porLinha, _comPonto, comMeios) {
      return {
        tipo: "ok",
        valor: {
          cartId: "c", subtotalMinor: 1n, entrega: null, totalMinor: 1n, currency: "AOA", linhas: [], recusadas: [],
          exigeConfirmacaoDoDono: false, draftHash: Buffer.alloc(32), levantamento: null,
          ...(comMeios === true ? { meios: [] } : {}),
        },
      };
    },
  });
  const [, sem] = await pedir("/internal/propose-cart", CARRINHO);
  assert.equal("meios" in sem.valor, false);
  const [, com] = await pedir("/internal/propose-cart", { ...CARRINHO, com_meios: true });
  assert.deepEqual(com.valor.meios, []);
  assert.match(registo.join(""), /meio_por_escolher.*loja_sem_meios/);
});

test("a proposta leva os prazos so a quem os pede (KAM-398)", async () => {
  const pedidos: unknown[] = [];
  const { pedir } = montar({
    async proposeCart(...args) {
      pedidos.push(args[5]);
      return {
        tipo: "ok",
        valor: {
          cartId: "c", subtotalMinor: 1n, entrega: null, totalMinor: 1n, currency: "AOA", linhas: [], recusadas: [],
          exigeConfirmacaoDoDono: false, draftHash: Buffer.alloc(32), levantamento: null,
          ...(args[5] === true ? { prazos: [{ meio: "transferencia", minutos: 90 }] } : {}),
        },
      };
    },
  });
  assert.equal("prazos" in (await pedir("/internal/propose-cart", CARRINHO))[1].valor, false);
  const [, com] = await pedir("/internal/propose-cart", { ...CARRINHO, com_prazos: true });
  assert.deepEqual(com.valor.prazos, [{ meio: "transferencia", minutos: 90 }]);
  assert.deepEqual(pedidos, [false, true]);
});

test("KAM-682: a proposta leva o valor maximo so a quem o pede, e fica no registo", async () => {
  const pedidos: unknown[] = [];
  const { pedir, registo } = montar({
    async proposeCart(...args) {
      pedidos.push(args[7]);
      return {
        tipo: "ok",
        valor: {
          cartId: "c", subtotalMinor: 3n, entrega: null, totalMinor: 3n, currency: "AOA", linhas: [], recusadas: [],
          exigeConfirmacaoDoDono: false, draftHash: Buffer.alloc(32), levantamento: null,
          ...(args[7] === true ? { maximoMinor: 2n } : {}),
        },
      };
    },
  });
  assert.equal("maximo_minor" in (await pedir("/internal/propose-cart", CARRINHO))[1].valor, false);
  assert.equal(registo.join("").includes("carrinho_acima_do_maximo"), false);
  const [, com] = await pedir("/internal/propose-cart", { ...CARRINHO, com_maximo: true });
  assert.equal(com.valor.maximo_minor, "2");
  assert.deepEqual(pedidos, [false, true]);
  assert.match(registo.join(""), /carrinho_acima_do_maximo/);
});

test("a criacao leva o meio, um meio que nao existe e 400, e a recusa sai com os activos", async () => {
  const pedidos: unknown[] = [];
  const { pedir } = montar({
    async createOrder(_ctx, pedido) {
      pedidos.push(pedido.meioPagamento);
      return { tipo: "erro", erro: "VALIDATION_ERROR", meio: { motivo: "meio_inactivo", meios: ["transferencia"] } };
    },
  });
  assert.deepEqual(await pedir("/internal/create-order", { ...CARRINHO, meio_pagamento: "multicaixa_express" }), [
    400, { tipo: "erro", erro: "VALIDATION_ERROR", motivo: "meio_inactivo", meios: ["transferencia"] },
  ]);
  const [estado, corpo] = await pedir("/internal/create-order", { ...CARRINHO, meio_pagamento: "cheque" });
  assert.deepEqual([estado, "motivo" in corpo], [400, false]);
  await pedir("/internal/create-order", CARRINHO);
  assert.deepEqual(pedidos, ["multicaixa_express", undefined]);
});

test("KAM-681: a rota dos meios da loja pede o cliente, e devolve so a lista", async () => {
  const pedidos: unknown[] = [];
  const { pedir } = montar({
    async meiosDaLoja(_ctx, contactId) {
      pedidos.push(contactId);
      return { tipo: "ok", valor: ["transferencia"] };
    },
  });
  assert.deepEqual(await pedir("/internal/payment-methods", { contact_id: CLIENTE }), [
    200, { tipo: "ok", valor: { meios: ["transferencia"] } },
  ]);
  for (const mau of [{}, { contact_id: "x" }]) assert.equal((await pedir("/internal/payment-methods", mau))[0], 400);
  assert.deepEqual(pedidos, [CLIENTE]);
});

test("a rota da mudanca passa o pedido e devolve o meio de agora", async () => {
  const pedidos: unknown[] = [];
  const { pedir } = montar({
    async mudarMeio(_ctx, pedido) {
      pedidos.push(pedido);
      return { tipo: "ok", valor: { orderId: ORDEM, numeroPublico: "K0001", meio: "numerario_loja", meios: ["numerario_loja"], mudou: true } };
    },
  });
  const corpo = { order_id: ORDEM, contact_id: CLIENTE };
  assert.deepEqual(await pedir("/internal/change-payment-method", { ...corpo, meio: "numerario_loja" }), [
    200,
    { tipo: "ok", valor: { order_id: ORDEM, numero_publico: "K0001", meio: "numerario_loja", meios: ["numerario_loja"], mudou: true } },
  ]);
  for (const mau of [{ order_id: ORDEM }, { ...corpo, meio: "x" }]) {
    assert.equal((await pedir("/internal/change-payment-method", mau))[0], 400);
  }
  assert.deepEqual(pedidos, [{ orderId: ORDEM, contactId: CLIENTE, meio: "numerario_loja" }]);
});
