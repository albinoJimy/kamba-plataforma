/**
 * A sonda do onboarding-web responde o que o contrato diz (`packages/contracts`).
 *
 * Usa o executor de testes do Node (`node --test`): zero dependências a fixar e
 * a bloquear, o que para um esqueleto é a escolha certa (ver
 * `docs/adr/ADR-L001-toolchain.md`).
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import type { HealthzResponseV1 } from "@kamba/contracts";
import { SmsError } from "@kamba/core-ts/sms";
import { Logger } from "@kamba/core-ts/logger";

import { createApp } from "../src/app.ts";
import { SERVICE } from "../src/meta.ts";
import { paginaDeRegisto } from "../src/pagina.ts";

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
  // O `/metrics` saiu desta lista com o KAM-190, que o pôs a servir as séries do
  // painel: o ensaio dele está no `painel.test.ts`. Os vizinhos continuam
  // recusados, para uma rota a mais não nascer por engano ao lado dele.
  for (const path of ["/", "/healthz/", "/metrics/", "/metrics/x", "/admin"]) {
    const response = await sonda(path);
    assert.notEqual(response.status, 200, `${path} devia recusar`);
  }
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

test("um fornecedor de SMS que recusa é um 503, e não um defeito nosso", async () => {
  const ditos: unknown[] = [];
  const app = createApp({ info: (c: object) => void ditos.push(c) } as never);
  app.post("/rebenta", () => {
    throw new SmsError("RATE_LIMITED", "sms_sem_saldo");
  });
  const response = await app.request("/rebenta", { method: "POST" });
  assert.equal(response.status, 503);
  assert.deepEqual(await response.json(), { erro: "indisponivel" });
  assert.deepEqual(ditos, [{ outcome: "sms_indisponivel", error_code: "rate_limited" }]);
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

test("a base ocupada responde 503 `indisponivel`, e não um defeito (KAM-539)", async () => {
  let escrito = "";
  const app = createApp(new Logger(SERVICE, { destino: { write: (p: string) => (escrito += p) }, estrito: true }));
  app.get("/presa", () => {
    throw new Error("timeout exceeded when trying to connect");
  });
  const resposta = await app.request("/presa");
  assert.equal(resposta.status, 503);
  assert.deepEqual(await resposta.json(), { erro: "indisponivel" });
  assert.match(escrito, /"error_code":"base_ocupada:/);
});

test("com a base ocupada a página do registo não diz que o código está errado (KAM-539)", async () => {
  const html = paginaDeRegisto({ desafio: "x.1.1.y", dificuldade: 1, nonce: "0".repeat(24), chave: "0".repeat(24), token: "" });
  const guiao = /<script[^>]*>([\s\S]*)<\/script>/.exec(html)?.[1] ?? "";
  const ouvintes: Record<string, (ev: object) => Promise<void>> = {};
  const elementos: Record<string, { textContent: string }> = {};
  const document = {
    getElementById: (id: string) =>
      (elementos[id] ??= { textContent: "", addEventListener: (_: string, f: never) => void (ouvintes[id] = f), dataset: {} } as never),
  };
  for (const [estado, corpo, dito] of [
    [503, { erro: "indisponivel" }, /ocupado/],
    [200, { veredicto: "errado" }, /O código não está certo, ou já passou o prazo/],
  ] as const) {
    const fetch = () => Promise.resolve(Response.json(corpo, { status: estado }));
    new Function("document", "fetch", "FormData", "navigator", "screen", guiao)(document, fetch, class { get() { return "1"; } }, {}, {});
    await ouvintes["otp"]?.({ preventDefault: () => undefined });
    assert.match(elementos["estado"]?.textContent ?? "", dito);
  }
});

test("a página do registo pede outro código pelo bilhete que tem, e diz o que aconteceu (KAM-511)", async () => {
  const html = paginaDeRegisto({ desafio: "x.1.1.y", dificuldade: 1, nonce: "0".repeat(24), chave: "0".repeat(24), token: "" });
  const guiao = /<script[^>]*>([\s\S]*)<\/script>/.exec(html)?.[1] ?? "";
  assert.match(html, /id="outro-codigo"/);
  for (const [estado, corpo, dito] of [
    [200, { validade_segundos: 300 }, /outro código por SMS/],
    [429, { erro: "limite" }, /Ainda não podemos enviar outro código/],
    [503, { erro: "sem_codigos" }, /não conseguimos enviar códigos/],
    [503, { erro: "indisponivel" }, /ocupado/],
    [403, { erro: "token" }, /Recarregue a página/],
  ] as const) {
    const ouvintes: Record<string, (ev: object) => Promise<void>> = {};
    const elementos: Record<string, { textContent: string }> = {};
    const document = {
      getElementById: (id: string) =>
        (elementos[id] ??= { textContent: "", addEventListener: (_: string, f: never) => void (ouvintes[id] = f), dataset: {} } as never),
    };
    const pedidos: string[] = [];
    const fetch = (rota: string) => (pedidos.push(rota), Promise.resolve(Response.json(corpo, { status: estado })));
    new Function("document", "fetch", "FormData", "navigator", "screen", guiao)(document, fetch, class {}, {}, {});
    await ouvintes["outro-codigo"]?.({});
    assert.deepEqual(pedidos, ["/api/otp/reenviar"]);
    assert.match(elementos["estado"]?.textContent ?? "", dito);
  }
});
