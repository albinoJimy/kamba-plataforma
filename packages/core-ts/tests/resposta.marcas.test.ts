/**
 * As marcas por gravar e os limites do consumidor (KAM-462), sem base.
 *
 * O que só uma base prova (a tranca, o ciclo, a mensagem única) está em
 * `tests_bd/resposta.bd.test.ts`, no grupo «o envio tem fim (KAM-462)».
 */

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  ESPERA_PELA_CONVERSA_MS,
  LIMITES_DA_IDENTIDADE,
  LIMITES_DO_CONSUMO,
  LIMITES_DO_ENVIO,
} from "../src/ligacoes_pg.ts";
import type { MarcaPorGravar } from "../src/outbound/adapter.ts";
import { ESPERA_MAXIMA_MS } from "../src/outbound/cliente.ts";
import { ESPERA_MAXIMA_DE_DEBITO_MS, REPETICOES } from "../src/outbound/limites.ts";
import { MAXIMO_DO_RETRY_AFTER_S } from "../src/resposta/envio.ts";
import { ESPERA_MAXIMA_DO_REENVIO_S, MarcasPorGravar, ReenvioAdiadoError } from "../src/resposta/index.ts";

const TENANT = "11111111-1111-4111-8111-111111111111";
const MARCA: MarcaPorGravar = { tenantId: TENANT, chave: "wamid.m:0", sql: "UPDATE marca", valores: [TENANT, "o-1", "w1"] };

/** Uma base que recusa a marca as primeiras `recusas` vezes. */
function montar(recusas: number, esperasMs: readonly number[]) {
  const devolvidas: string[] = [];
  const registo: string[] = [];
  let tentadas = 0;
  let guardadas = 0;
  const ligacao = {
    query: async (sql: string) => {
      if (sql === MARCA.sql) {
        tentadas += 1;
        if (tentadas <= recusas) throw new Error("canceling statement due to lock timeout");
      }
      return { rows: [] };
    },
  };
  const marcas = new MarcasPorGravar({
    tomar: async () => ligacao as never,
    devolver: (_l, erro) => {
      devolvidas.push(erro === undefined ? "limpa" : "estragada");
    },
    aoGuardar: () => {
      guardadas += 1;
    },
    esperasMs,
    log: { error: (l: { outcome: string }) => void registo.push(l.outcome) } as never,
  });
  return { registo, marcas, ligacao: ligacao as never, devolvidas, tentadas: () => tentadas, guardadas: () => guardadas };
}

const dormir = (ms: number) => new Promise((r) => setTimeout(r, ms));

describe("as marcas por gravar (KAM-462)", () => {
  it("uma chave sem marca não toca na base", async () => {
    const m = montar(0, []);
    await m.marcas.gravar(m.ligacao, TENANT, MARCA.chave);
    assert.equal(m.tentadas(), 0);
  });

  it("**a recusa sobe e a marca fica**; gravada, esquece-se", async () => {
    const m = montar(1, []);
    m.marcas.guardar(MARCA);
    assert.equal(m.guardadas(), 1);
    await assert.rejects(m.marcas.gravar(m.ligacao, TENANT, MARCA.chave), /lock timeout/);
    assert.equal(m.marcas.total, 1);
    await m.marcas.gravar(m.ligacao, TENANT, MARCA.chave);
    assert.equal(m.marcas.total, 0);
  });

  it("a chave é a do tenant: a mesma chave noutro não a encontra", async () => {
    const m = montar(0, []);
    m.marcas.guardar(MARCA);
    await m.marcas.gravar(m.ligacao, "22222222-2222-4222-8222-222222222222", MARCA.chave);
    assert.equal(m.tentadas(), 0);
    assert.equal(m.marcas.total, 1);
  });

  it("o relógio repete até gravar, e a ligação que falhou não volta ao conjunto", async () => {
    const m = montar(2, [1, 1, 1, 1]);
    m.marcas.guardar(MARCA);
    await dormir(80);
    assert.equal(m.tentadas(), 3);
    assert.equal(m.marcas.total, 0);
    assert.deepEqual(m.devolvidas, ["estragada", "estragada", "limpa"]);
  });

  it("**esgotadas as esperas não desiste**: repete a última até a base a aceitar, e diz-o no registo", async () => {
    const m = montar(5, [1, 1]);
    m.marcas.guardar(MARCA);
    await dormir(150);
    assert.equal(m.tentadas(), 6);
    assert.equal(m.marcas.total, 0);
    assert.deepEqual(m.registo, ["marca_presa", "marca_presa", "marca_presa", "marca_presa"]);
  });

  it("fechar duas vezes grava também a marca que chegou entre as duas", async () => {
    const m = montar(0, [1]);
    await m.marcas.fechar();
    m.marcas.guardar(MARCA);
    await dormir(20);
    assert.equal(m.tentadas(), 0, "fechada, não arma relógios");
    await m.marcas.fechar();
    assert.equal(m.marcas.total, 0);
  });

  it("fechar tenta uma última vez e pára o relógio", async () => {
    const m = montar(1, [30, 30]);
    m.marcas.guardar(MARCA);
    await m.marcas.fechar();
    await dormir(80);
    assert.equal(m.tentadas(), 1);
  });
});

describe("os limites do consumidor (KAM-462)", () => {
  it("todas as esperas têm fim, e a de uma tranca é a mais curta", () => {
    for (const limites of [LIMITES_DO_CONSUMO, LIMITES_DO_ENVIO, LIMITES_DA_IDENTIDADE]) {
      for (const [nome, valor] of Object.entries(limites)) assert.ok(valor > 0, nome);
      // Acima do `deadlock_timeout` do PostgreSQL (1 s), e abaixo do da instrução.
      assert.ok(limites.lock_timeout > 1_000 && limites.lock_timeout < limites.statement_timeout);
      // O do cliente só decide quando o do servidor não chega: nem na tranca da conversa.
      assert.ok(limites.query_timeout > ESPERA_PELA_CONVERSA_MS + 5_000);
    }
    assert.ok(LIMITES_DO_ENVIO.connectionTimeoutMillis > ESPERA_PELA_CONVERSA_MS);
  });

  it("**o envio mais lento que cabe nos prazos não é cortado pela transacção parada do consumo**", () => {
    // Por mensagem: a ligação do envio e a da identidade, as instruções (doze, com folga), a
    // tranca da conversa, a espera do débito, e a Meta com as repetições. A imagem carrega e envia (dois pedidos) e lê-se do STO (120 s, `s3.ts`).
    const porMensagem = (pedidosPorChamada: number) =>
      LIMITES_DO_ENVIO.connectionTimeoutMillis +
      LIMITES_DA_IDENTIDADE.connectionTimeoutMillis +
      12 * LIMITES_DO_ENVIO.statement_timeout +
      ESPERA_PELA_CONVERSA_MS +
      ESPERA_MAXIMA_DE_DEBITO_MS +
      (REPETICOES + 1) * pedidosPorChamada * ESPERA_MAXIMA_MS +
      REPETICOES * MAXIMO_DO_RETRY_AFTER_S * 1_000;
    const total = 120_000 + porMensagem(2) + porMensagem(1);
    assert.ok(total < LIMITES_DO_CONSUMO.idle_in_transaction_session_timeout, `${total} ms`);
  });

  it("o reenvio espera o que a Meta pediu, entre um minuto e uma hora", () => {
    const segundos = [undefined, 5, 600.2, 86_400].map((s) => new ReenvioAdiadoError("SEND_FAILED", s).segundos);
    assert.deepEqual(segundos, [60, 60, 601, ESPERA_MAXIMA_DO_REENVIO_S]);
  });
});
