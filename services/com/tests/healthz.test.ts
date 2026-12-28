/**
 * A sonda do com responde o que o contrato diz (`packages/contracts`).
 *
 * Usa o executor de testes do Node (`node --test`): zero dependências a fixar e
 * a bloquear, o que para um esqueleto é a escolha certa (ver
 * `docs/adr/ADR-L001-toolchain.md`).
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import type { HealthzResponseV1 } from "@kamba/contracts";
import { Logger } from "@kamba/core-ts/logger";

import { createApp } from "../src/app.ts";
import { SERVICE } from "../src/meta.ts";
import { LigacaoIndisponivelError } from "../src/port/index.ts";

/**
 * `Response.json()` devolve `unknown`, e é isso que se quer: a resposta vem de
 * fora do tipo. Afirma-se o tipo do contrato **depois** de verificar o estado,
 * e os testes abaixo confirmam campo a campo que a afirmação se sustenta.
 */
async function sonda(path = "/healthz") {
  const response = await createApp().request(path);
  return response;
}

test("GET /healthz responde 200 com serviço, versão e commit", async () => {
  const response = await sonda();
  assert.equal(response.status, 200);

  const body = (await response.json()) as HealthzResponseV1;
  assert.equal(body.status, "ok");
  assert.equal(body.service, SERVICE);
  assert.match(body.version, /^[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?$/);
  assert.match(body.commit, /^(?:[0-9a-f]{40}|[0-9a-f]{7,12}|unknown)$/);
  assert.deepEqual(Object.keys(body).sort(), [
    "commit",
    "service",
    "status",
    "version",
  ]);
});

test("o SHA do commit vem do ambiente quando o CI o injecta", async () => {
  const previous = process.env.KAMBA_COMMIT_SHA;
  process.env.KAMBA_COMMIT_SHA = "0123456789abcdef0123456789abcdef01234567";
  try {
    const body = (await (await sonda()).json()) as HealthzResponseV1;
    assert.equal(body.commit, "0123456789abcdef0123456789abcdef01234567");
  } finally {
    if (previous === undefined) delete process.env.KAMBA_COMMIT_SHA;
    else process.env.KAMBA_COMMIT_SHA = previous;
  }
});

test("uma rota desconhecida não responde 200", async () => {
  // **O `/metrics` saiu desta lista pelo KAM-178**, e não por conveniencia: ele
  // passou a ser uma rota deste serviço, com o formato de exposição do
  // Prometheus e sem credencial (critério 8, dicionário §3.39). Deixá-lo aqui
  // era um caso a afirmar que uma superfície que existe não existe.
  for (const path of ["/", "/healthz/", "/admin", "/internal", "/metricas"]) {
    const response = await sonda(path);
    assert.notEqual(response.status, 200, `${path} devia recusar`);
  }
});

test("o /metrics responde 200 e as rotas internas respondem 503 sem API montada", async () => {
  // O `createApp()` sem dependências é a forma do esqueleto do KAM-001: serve a
  // sonda e as métricas, e **não** serve a API interna. O 503 e não 404 é
  // deliberado — ver a nota do `app.ts`.
  const metricas = await sonda("/metrics");
  assert.equal(metricas.status, 200);
  assert.match(
    metricas.headers.get("content-type") ?? "",
    /^text\/plain; version=0\.0\.4/,
  );
  const interna = await sonda("/internal/get-order");
  assert.equal(interna.status, 503);
});

// --- KAM-068: o erro de um tratador não sai pela consola ---------------------
//
// O tratador de erro por omissão do Hono faz `console.error(err)`: a mensagem e
// a pilha de qualquer erro de um tratador iam em claro para o `stderr`, ao lado
// do *logger* e sem passar por ele (revisão adversarial do KAM-068, A1).

test("um erro num tratador sai pelo logger, sem mensagem nem pilha", async (t) => {
  const canario = "payload invalido de +244 923 456 789: queria duas pizzas";
  const consola: unknown[][] = [];
  for (const metodo of ["error", "log", "warn", "info"] as const) {
    t.mock.method(console, metodo, (...argumentos: unknown[]) => {
      consola.push(argumentos);
    });
  }
  let escrito = "";
  const log = new Logger(SERVICE, {
    destino: { write: (pedaco: string) => (escrito += pedaco) },
    relogio: () => new Date("2026-01-01T00:00:00.000Z"),
    estrito: true,
  });
  const app = createApp(log);
  app.get("/rebenta", () => {
    throw new RangeError(canario);
  });

  const response = await app.request("/rebenta");
  const corpo = await response.text();
  t.mock.restoreAll();

  assert.equal(response.status, 500);
  assert.deepEqual(JSON.parse(corpo), { error: "internal" });
  assert.deepEqual(consola, []);
  assert.equal(
    escrito,
    `{"ts":"2026-01-01T00:00:00.000Z","level":"error","svc":"${SERVICE}","error_code":"tratador_falhou:RangeError"}\n`,
  );
  for (const texto of [escrito, corpo]) {
    assert.ok(!texto.includes("923"));
    assert.ok(!texto.includes("pizzas"));
  }
});

test("sem logger, o erro de um tratador continua a não ir para a consola", async (t) => {
  const consola: unknown[][] = [];
  t.mock.method(console, "error", (...argumentos: unknown[]) => {
    consola.push(argumentos);
  });
  const app = createApp();
  app.get("/rebenta", () => {
    throw new Error("923456789");
  });
  const response = await app.request("/rebenta");
  t.mock.restoreAll();
  assert.equal(response.status, 500);
  assert.deepEqual(consola, []);
});

test("sem ligação à base dentro do prazo responde 503 e UPSTREAM_DOWN, sem segunda linha no registo (KAM-452)", async () => {
  let escrito = "";
  const log = new Logger(SERVICE, { destino: { write: (pedaco: string) => (escrito += pedaco) }, estrito: true });
  const app = createApp(log);
  app.get("/ocupado", () => {
    throw new LigacaoIndisponivelError();
  });
  const response = await app.request("/ocupado");
  assert.equal(response.status, 503);
  assert.deepEqual(await response.json(), { erro: "UPSTREAM_DOWN" });
  assert.equal(escrito, "");
});

test("uma tranca que não se soltou a tempo responde 503 e UPSTREAM_DOWN, e fica no registo (KAM-539)", async () => {
  let escrito = "";
  const app = createApp(new Logger(SERVICE, { destino: { write: (p: string) => (escrito += p) }, estrito: true }));
  app.get("/presa", () => {
    throw Object.assign(new Error("canceling statement due to lock timeout"), { code: "55P03" });
  });
  const resposta = await app.request("/presa");
  assert.equal(resposta.status, 503);
  assert.deepEqual(await resposta.json(), { erro: "UPSTREAM_DOWN" });
  assert.match(escrito, /"error_code":"base_ocupada:/);
});
