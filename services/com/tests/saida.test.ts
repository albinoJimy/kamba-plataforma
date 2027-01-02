/**
 * A saída e a entrega de uma encomenda (KAM-408): o que se decide sem base.
 *
 * Os passos, as trancas, os eventos e o pagamento à porta correm no processo real, contra a base,
 * em `db/tests_entrada/test_entrega.py`.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import { SQL_LER_DEFINICOES } from "@kamba/core-ts/definicoes";

import { CORPO_INVALIDO, type DependenciasDaApi } from "../src/api/comum.ts";
import { confirmarRecepcao, listarEncomendas, reagendarEntrega, referenciaDaEncomenda, transitar } from "../src/api/encomendas.ts";
import { quemCancela } from "../src/cancelamento/index.ts";
import { SQL_PONTOS_ACTIVOS } from "../src/levantamento/index.ts";
import { opcoesDaLoja, operacoesDaSaida, perguntaLigada, saidaLigada } from "../src/saida/index.ts";

const UUID = "7c1d5e3a-2b4f-4a6c-8d0e-1f2a3b4c5d6e";
const ctx = (kind: string) => ({ tenantId: UUID, actor: { kind, id: UUID }, traceId: "t" }) as never;
const DESLIGADA = { tipo: "erro", erro: "NOT_IMPLEMENTED" };
/** Sexta-feira, 25 de Dezembro de 2026. Às 23:30 UTC já é sábado em Luanda. */
const SEXTA = new Date("2026-12-25T10:00:00Z");

function montar() {
  const chamadas: unknown[][] = [];
  const duplo = new Proxy({}, {
    get: (_, nome) => async (_ctx: unknown, ...resto: unknown[]) => {
      chamadas.push([nome, ...resto]);
      return { tipo: "ok", valor: null };
    },
  });
  return { chamadas, deps: { saida: duplo, preparacao: duplo, operacoes: { porta: duplo } } as unknown as DependenciasDaApi };
}

test("a flag liga-se so com 1, e pede a da preparacao", () => {
  assert.equal(saidaLigada({ COM_SAIDA_E_ENTREGA: "1", COM_PREPARACAO: "1" }), true);
  assert.equal(saidaLigada({ COM_SAIDA_E_ENTREGA: "1" }), false);
  for (const valor of [undefined, "", "0", "true"]) {
    assert.equal(saidaLigada({ COM_SAIDA_E_ENTREGA: valor, COM_PREPARACAO: "1" }), false, String(valor));
  }
});

test("KAM-675: a pergunta liga-se so com 1, e pede a da saida", () => {
  const saida = { COM_SAIDA_E_ENTREGA: "1", COM_PREPARACAO: "1" };
  assert.equal(perguntaLigada({ ...saida, COM_PERGUNTA_SE_RECEBEU: "1" }), true);
  assert.equal(perguntaLigada({ COM_PREPARACAO: "1", COM_PERGUNTA_SE_RECEBEU: "1" }), false);
  for (const valor of [undefined, "", "0", "true"]) {
    assert.equal(perguntaLigada({ ...saida, COM_PERGUNTA_SE_RECEBEU: valor }), false, String(valor));
  }
});

test("KAM-675: a resposta do cliente pede a encomenda, o cliente e um sim ou nao", async () => {
  const { chamadas, deps } = montar();
  const corpo = { order_id: UUID, contact_id: UUID, recebeu: false };
  await confirmarRecepcao(ctx("agente"), corpo, deps);
  assert.deepEqual(chamadas, [["responderSeRecebeu", UUID, UUID, false]]);
  for (const mau of [{ order_id: 1 }, { contact_id: undefined }, { recebeu: "sim" }, { recebeu: null }]) {
    assert.deepEqual(await confirmarRecepcao(ctx("agente"), { ...corpo, ...mau }, deps), CORPO_INVALIDO, JSON.stringify(mau));
  }
  // Sem a flag a operação não existe, e a rota di-lo.
  const semBase = () => assert.fail("abriu uma transaccao");
  const sem = { saida: operacoesDaSaida(semBase) } as unknown as DependenciasDaApi;
  assert.deepEqual(await confirmarRecepcao(ctx("agente"), corpo, sem), DESLIGADA);
  // A loja não responde pelo cliente.
  const com = { saida: operacoesDaSaida(semBase, [], undefined, true) } as unknown as DependenciasDaApi;
  for (const kind of ["dono", "ops", "sistema"]) {
    assert.deepEqual(await confirmarRecepcao(ctx(kind), corpo, com), { tipo: "erro", erro: "VALIDATION_ERROR" }, kind);
  }
});

test("KAM-675: numa encomenda cancelada ou a devolver o dinheiro ja nao se pergunta se recebeu", async () => {
  for (const [estado, pergunta] of [["entregue", true], ["aguarda_pagamento", true], ["reembolso_pendente", false], ["reembolsada", false], ["cancelada", false]] as const) {
    const linha = { estado: "entregue", estado_da_encomenda: estado, version: 2, falhas: 0, entrega_modo: "entrega", recebeu: null };
    const comBase = async (_: string, usar: (c: unknown) => unknown) => await usar({ query: async () => ({ rows: [linha] }) });
    const r = await operacoesDaSaida(comBase as never, [], undefined, true).aoCliente(ctx("agente"), UUID);
    assert.equal(r.tipo === "ok" && r.valor !== null && "recebeu" in r.valor, pergunta, estado);
  }
});

test("KAM-675: a lista so diz que falta a resposta do cliente com a pergunta ligada", async () => {
  const itens = [{ orderId: UUID, recepcaoPorConfirmar: true }];
  const operacoes = { porta: { listOrders: async () => ({ tipo: "ok", valor: { itens, proximo: null } }) } };
  for (const [pergunta, esperado] of [[true, true], [false, undefined]] as const) {
    const saida = operacoesDaSaida(() => assert.fail("abriu uma transaccao"), [], undefined, pergunta);
    const r = (await listarEncomendas(ctx("agente"), {}, { operacoes, saida } as unknown as DependenciasDaApi)) as {
      valor: { itens: { recepcaoPorConfirmar?: true }[] };
    };
    assert.equal(r.valor.itens[0]?.recepcaoPorConfirmar, esperado);
  }
});

test("/internal/transition com entrega leva o que o passo pede, e nada fora do sitio", async () => {
  const { chamadas, deps } = montar();
  const base = { order_id: UUID, expected_version: 1 };
  for (const passo of [
    { entrega: "em_transito" },
    { entrega: "falhada", motivo: "cliente_ausente" },
    { entrega: "entregue", recebido_por: "outra_pessoa" },
  ]) {
    await transitar(ctx("dono"), { ...base, ...passo }, deps);
  }
  assert.deepEqual(chamadas, [
    ["marcar", UUID, { entrega: "em_transito" }, 1],
    ["marcar", UUID, { entrega: "falhada", motivo: "cliente_ausente" }, 1],
    ["marcar", UUID, { entrega: "entregue", recebidoPor: "outra_pessoa" }, 1],
  ]);
  for (const mau of [
    { entrega: "em_entrega" },
    { entrega: "falhada" },
    { entrega: "falhada", motivo: "chuva" },
    { entrega: "falhada", motivo: "outro", recebido_por: "cliente" },
    { entrega: "entregue" },
    { entrega: "entregue", recebido_por: "Ana" },
    { entrega: "entregue", recebido_por: "cliente", motivo: "outro" },
    { entrega: "em_transito", motivo: "outro" },
    { entrega: "em_transito", recebido_por: "cliente" },
    { entrega: "em_transito", para: "em_entrega" },
    { entrega: "em_transito", preparacao: "pronta" },
    { entrega: "em_transito", expected_version: "1" },
  ]) {
    assert.deepEqual(await transitar(ctx("dono"), { ...base, ...mau }, deps), CORPO_INVALIDO, JSON.stringify(mau));
  }
  assert.equal(chamadas.length, 3);
});

test("o novo dia pede a encomenda, o cliente, o dia e o periodo", async () => {
  const { chamadas, deps } = montar();
  const corpo = { order_id: UUID, contact_id: UUID, dia: "2026-12-26", periodo: "tarde" };
  await reagendarEntrega(ctx("agente"), corpo, deps);
  assert.deepEqual(chamadas, [["reagendar", UUID, UUID, { dia: "2026-12-26", periodo: "tarde" }]]);
  for (const mau of [{ order_id: 1 }, { contact_id: undefined }, { dia: 26 }, { periodo: "madrugada" }]) {
    assert.deepEqual(await reagendarEntrega(ctx("agente"), { ...corpo, ...mau }, deps), CORPO_INVALIDO, JSON.stringify(mau));
  }
});

test("sem a flag as duas rotas dizem-no", async () => {
  const deps = { operacoes: { porta: {} } } as unknown as DependenciasDaApi;
  assert.deepEqual(await transitar(ctx("dono"), { order_id: UUID, entrega: "em_transito", expected_version: 0 }, deps), DESLIGADA);
  assert.deepEqual(await reagendarEntrega(ctx("agente"), {}, deps), DESLIGADA);
});

test("so o dono marca, e so o agente reagenda, sem tocar na base", async () => {
  const operacoes = operacoesDaSaida(() => assert.fail("abriu uma transaccao"));
  const recusa = { tipo: "erro", erro: "VALIDATION_ERROR" };
  for (const kind of ["agente", "ops", "sistema"]) {
    assert.deepEqual(await operacoes.marcar(ctx(kind), UUID, { entrega: "em_transito" }, 0), recusa, kind);
  }
  for (const [id, version] of [["x", 0], [UUID, -1], [UUID, 1.5]] as const) {
    assert.deepEqual(await operacoes.marcar(ctx("dono"), id, { entrega: "em_transito" }, version), recusa);
  }
  assert.deepEqual(await operacoes.reagendar(ctx("dono"), UUID, UUID, { dia: "2026-12-26", periodo: "manha" }), recusa);
  for (const dia of ["2026-02-30", "amanha", ""]) {
    assert.deepEqual(await operacoes.reagendar(ctx("agente"), UUID, UUID, { dia, periodo: "manha" }), recusa, dia);
  }
  assert.deepEqual(await operacoes.aoCliente(ctx("dono"), UUID), { tipo: "erro", erro: "NOT_FOUND" });
});

test("a leitura da conversa leva a entrega so quando ha uma", async () => {
  const ler = async (saida: unknown) => {
    const deps = {
      operacoes: { referenciaDaEncomenda: async () => ({ tipo: "ok", valor: { estado: "paga" } }) },
      preparacao: { aoCliente: async () => ({ tipo: "ok", valor: { estado: "pronta" } }) },
      ...(saida === undefined ? {} : { saida: { aoCliente: async () => saida } }),
    } as unknown as DependenciasDaApi;
    return await referenciaDaEncomenda(ctx("agente"), { order_id: UUID }, deps);
  };
  const sem = { tipo: "ok", valor: { estado: "paga", preparacao: { estado: "pronta" } } };
  assert.deepEqual(await ler(undefined), sem);
  assert.deepEqual(await ler({ tipo: "ok", valor: null }), sem);
  assert.deepEqual(await ler({ tipo: "ok", valor: { estado: "entregue" } }), {
    tipo: "ok", valor: { ...sem.valor, saida: { estado: "entregue" } },
  });
  assert.deepEqual(await ler({ tipo: "erro", erro: "NOT_FOUND" }), { tipo: "erro", erro: "NOT_FOUND" });
});

test("uma encomenda a caminho ou entregue ja nao se cancela, mesmo por pagar", () => {
  for (const estado of ["aguarda_pagamento", "paga"]) {
    assert.equal(quemCancela({ estado, entregaEstado: "em_transito" }), null, estado);
    assert.equal(quemCancela({ estado, entregaEstado: "entregue" }), null, estado);
    assert.notEqual(quemCancela({ estado, entregaEstado: "falhada" }), null, estado);
  }
});

const SEMPRE = Array<string>(7).fill("08:00-18:00");
/** De segunda a sábado. */
const SEM_DOMINGO = [...SEMPRE.slice(1), ""];

/** A loja, com os períodos que declarou e os pontos que tem. */
function loja(periodos: readonly string[], pontos: readonly { horario: string[]; dias?: string[] }[]) {
  return {
    query: async (sql: string) => {
      if (sql === SQL_LER_DEFINICOES) {
        return { rows: periodos.map((p) => ({ chave: `entregas.periodo_${p}`, valor: true, version: 1 })), rowCount: periodos.length };
      }
      assert.equal(sql, SQL_PONTOS_ACTIVOS);
      return {
        rows: pontos.map((p, i) => ({
          id: `p${i}`, version: 1, nome: `p${i}`, endereco: "e", referencia: null, horario: p.horario,
          dias_marcados: p.dias ?? [], preparacao_min: 0, activo: true,
        })),
        rowCount: pontos.length,
      };
    },
  };
}

const dias = (opcoes: readonly { dia: string }[]) => [...new Set(opcoes.map((o) => o.dia.slice(8)))];

test("oferecem-se tres dias abertos a partir de amanha, com os periodos da loja", async () => {
  assert.deepEqual(await opcoesDaLoja(loja([], [{ horario: SEMPRE }]), UUID, SEXTA), []);
  assert.deepEqual(await opcoesDaLoja(loja(["manha", "noite"], []), UUID, SEXTA), [
    { dia: "2026-12-26", periodo: "manha" }, { dia: "2026-12-26", periodo: "noite" },
    { dia: "2026-12-27", periodo: "manha" }, { dia: "2026-12-27", periodo: "noite" },
    { dia: "2026-12-28", periodo: "manha" }, { dia: "2026-12-28", periodo: "noite" },
  ]);
  // Três partes por três dias, mais «Outra altura»: cabem nas dez linhas do WhatsApp.
  assert.equal((await opcoesDaLoja(loja(["manha", "tarde", "noite"], []), UUID, SEXTA)).length, 9);
  // Amanhã é o de Luanda, e não o de UTC.
  assert.deepEqual(dias(await opcoesDaLoja(loja(["manha"], []), UUID, new Date("2026-12-25T23:30:00Z"))), ["27", "28", "29"]);
});

test("um dia so se salta se todos os pontos estiverem fechados", async () => {
  const oferecidos = async (...pontos: { horario: string[]; dias?: string[] }[]) =>
    dias(await opcoesDaLoja(loja(["manha"], pontos), UUID, SEXTA));
  assert.deepEqual(await oferecidos({ horario: SEM_DOMINGO }), ["26", "28", "29"]);
  assert.deepEqual(await oferecidos({ horario: SEM_DOMINGO }, { horario: SEMPRE }), ["26", "27", "28"]);
  const fechado = { horario: SEMPRE, dias: ["2026-12-26/2026-12-28="] };
  assert.deepEqual(await oferecidos(fechado), ["29", "30", "31"]);
  assert.deepEqual(await oferecidos(fechado, { horario: SEMPRE }), ["26", "27", "28"]);
  // Um dia marcado com horas abre um domingo.
  assert.deepEqual(await oferecidos({ horario: SEM_DOMINGO, dias: ["2026-12-27/2026-12-27=08:00-12:00"] }), ["26", "27", "28"]);
  // Fechada muito tempo: não há dia para dar, e fala um colega.
  assert.deepEqual(await oferecidos({ horario: SEMPRE, dias: ["2026-12-26/2027-01-20="] }), []);
});
