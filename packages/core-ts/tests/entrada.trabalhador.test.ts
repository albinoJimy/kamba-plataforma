/**
 * A mensagem que esgota a escada à espera da base (KAM-466), sem BullMQ.
 *
 * O GWY já respondeu 200 à Meta: um *job* que morre em `failed` é uma mensagem que ninguém volta a ler.
 */

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { DelayedError, UnrecoverableError } from "bullmq";

import { PRAZO_DO_CORPO_S } from "../src/entrada/contrato.ts";
import { ESPERA_PELA_BASE_MS, tratarOTrabalho } from "../src/entrada/index.ts";

const AGORA = Date.parse("2026-12-27T12:00:00Z");
const TRANCADA = Object.assign(new Error("canceling statement due to lock timeout"), { code: "55P03" });
const DEMORADA = Object.assign(new Error("canceling statement due to statement timeout"), { code: "57014" });
const OUTRO = Object.assign(new Error("duplicate key"), { code: "23505" });

function job(attemptsMade: number, recebidoEm = AGORA - 60_000, attemptsStarted = attemptsMade + 1) {
  const adiado: (readonly [number, string | undefined])[] = [];
  return {
    adiado,
    data: { corpo: "e30=", recebidoEm },
    timestamp: AGORA - 60_000,
    attemptsMade,
    attemptsStarted,
    opts: { attempts: 6 },
    moveToDelayed: async (quando: number, token?: string) => void adiado.push([quando, token]),
  };
}

function correr(j: ReturnType<typeof job>, erro: Error | null, falhas: number[] = []): Promise<void> {
  return tratarOTrabalho(
    {
      tratar: async () => {
        if (erro !== null) throw erro;
      },
      aoFalhar: (_erro, tentativa) => falhas.push(tentativa),
    },
    j,
    "ficha",
    () => AGORA,
  );
}

describe("a última tentativa de uma mensagem", () => {
  for (const erro of [TRANCADA, DEMORADA]) {
    it(`com a base à espera (${erro.code}) volta à fila com hora, e deixa rasto`, async () => {
      const j = job(5);
      const falhas: number[] = [];
      await assert.rejects(correr(j, erro, falhas), DelayedError);
      assert.deepEqual(j.adiado, [[AGORA + ESPERA_PELA_BASE_MS, "ficha"]]);
      assert.deepEqual(falhas, [6]);
    });
  }

  it("as anteriores seguem a escada, sem contar duas vezes a falha", async () => {
    const j = job(4);
    const falhas: number[] = [];
    await assert.rejects(correr(j, TRANCADA, falhas), TRANCADA);
    assert.deepEqual([j.adiado, falhas], [[], []]);
  });

  it("por outro erro morre como antes: não há espera que o resolva", async () => {
    const j = job(5);
    await assert.rejects(correr(j, OUTRO), OUTRO);
    assert.deepEqual(j.adiado, []);
  });

  it("depois de um adiamento, uma falha passageira também volta: já não há escada que a repita", async () => {
    const adiada = job(5, undefined, 7);
    await assert.rejects(correr(adiada, OUTRO), DelayedError);
    assert.equal(adiada.adiado.length, 1);
  });

  it("com 24 h acaba, contadas de quando o GWY a recebeu ou, sem isso, de quando entrou na fila", async () => {
    const limite = AGORA - PRAZO_DO_CORPO_S * 1_000 + ESPERA_PELA_BASE_MS;
    const velha = job(5, limite);
    await assert.rejects(correr(velha, TRANCADA), TRANCADA);
    assert.deepEqual(velha.adiado, []);
    await assert.rejects(correr(job(5, limite + 1), TRANCADA), DelayedError);
    await assert.rejects(correr(job(5, 0), TRANCADA), DelayedError);
  });
});

it("um job sem corpo não se repete", async () => {
  await assert.rejects(tratarOTrabalho({ tratar: async () => {} }, { ...job(0), data: {} }), UnrecoverableError);
});
