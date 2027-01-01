/**
 * A causa de não chegar a outro serviço fica no registo (KAM-628), e só ela: nem telefones, nem NIF, nem segredos.
 * O logger corre em modo estrito: um código que ele recusasse fazia cair o ensaio.
 */

import assert from "node:assert/strict";
import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { Logger } from "@kamba/core-ts/logger";

import { causaDaFalha, comCausa, type ServicoChamado } from "../src/causa.ts";
import { ComercioPorHttp } from "../src/painel/comercio.ts";
import { fotografiaPeloAgr } from "../src/painel/fotografia.ts";
import { pagamentoPeloAgr } from "../src/painel/pagamento.ts";
import { socialPeloAgr } from "../src/painel/social.ts";

const TENANT = "11111111-1111-4111-8111-111111111111";
const ACTOR = { id: "22222222-2222-4222-8222-222222222222", traceId: "33333333-3333-4333-8333-333333333333" };
const TELEFONE = "+999123000628";
const NIF = "005417893LA042";
const SEGREDO = "nao-pode-aparecer-AbC123dEf456";

function ouvir(servico: ServicoChamado, pedir?: typeof fetch) {
  const linhas: string[] = [];
  const log = new Logger("onboarding", { estrito: true, destino: { write: (l: string) => linhas.push(l) } });
  const causas = (): string[] =>
    linhas.map((l) => {
      const j = JSON.parse(l) as Record<string, unknown>;
      assert.equal(j["level"], "warn");
      assert.equal(j["outcome"], "servico_sem_resposta");
      assert.deepEqual(Object.keys(j).sort(), ["error_code", "level", "outcome", "svc", "ts"]);
      return String(j["error_code"]);
    });
  return { ...comCausa(servico, log, pedir), linhas, causas };
}

const responder = (estado: number, corpo: string): typeof fetch => async () => new Response(corpo, { status: estado });

async function servidor(tratar: Parameters<typeof createServer>[1]): Promise<{ base: string; s: Server }> {
  const s = createServer(tratar as never);
  await new Promise<void>((ok) => s.listen(0, "127.0.0.1", ok));
  return { base: `http://127.0.0.1:${(s.address() as AddressInfo).port}`, s };
}

const fechar = (s: Server): Promise<void> => new Promise((ok) => { s.closeAllConnections(); s.close(() => ok()); });

test("o COM em baixo: o dono continua a ler indisponível, e o registo diz que a ligação foi recusada", async () => {
  const { base, s } = await servidor(() => {});
  await fechar(s);
  const o = ouvir("com");
  const r = await new ComercioPorHttp(base, SEGREDO, o.buscar).listarOfertas(TENANT, ACTOR);
  assert.deepEqual(r, { tipo: "erro", erro: "UPSTREAM_DOWN" });
  assert.deepEqual(o.causas(), ["com.ECONNREFUSED"]);
});

test("a porta que o fetch recusa tem nome, porque o erro dela não traz código", async () => {
  const o = ouvir("com");
  await new ComercioPorHttp("http://127.0.0.1:10080", SEGREDO, o.buscar).listarOfertas(TENANT, ACTOR);
  assert.deepEqual(o.causas(), ["com.porta_recusada"]);
});

test("o tempo que passa, antes da resposta e a meio do corpo, e a ligação que cai", async () => {
  const { base, s } = await servidor((pedido, resposta) => {
    if (pedido.url === "/corpo") { resposta.writeHead(200); resposta.write("{"); }
    if (pedido.url === "/cai") pedido.socket.destroy();
  });
  try {
    const o = ouvir("agr");
    const sinal = (): RequestInit => ({ signal: AbortSignal.timeout(150) });
    await assert.rejects(o.buscar(`${base}/nada`, sinal()), { name: "TimeoutError" });
    const r = await o.buscar(`${base}/corpo`, sinal());
    await assert.rejects(r.json(), { name: "TimeoutError" });
    await assert.rejects(o.buscar(`${base}/cai`));
    assert.deepEqual(o.causas().slice(0, 2), ["agr.TimeoutError", "agr.corpo.TimeoutError"]);
    assert.match(o.causas()[2] ?? "", /^agr\.(UND_ERR_SOCKET|ECONNRESET)$/);
  } finally {
    await fechar(s);
  }
});

test("o outro lado que responde mal fica com o estado, uma vez só, e um corpo que não é JSON também", async () => {
  for (const [estado, corpo, causa] of [
    [503, '{"error":"unavailable"}', "com.http_503"],
    [500, `<html>${TELEFONE}`, "com.http_500"],
    [401, '{"error":"unauthorized"}', "com.http_401"],
    [200, `${NIF} ${TELEFONE}`, "com.corpo.SyntaxError"],
  ] as const) {
    const o = ouvir("com", responder(estado, corpo));
    const r = await new ComercioPorHttp("http://com", SEGREDO, o.buscar).listarOfertas(TENANT, ACTOR);
    assert.deepEqual(r, { tipo: "erro", erro: "UPSTREAM_DOWN" });
    assert.deepEqual(o.causas(), [causa]);
  }
});

test("uma recusa do pedido não é uma falha do serviço, e não enche o registo", async () => {
  for (const estado of [400, 403, 404, 409, 429]) {
    const o = ouvir("com", responder(estado, "{}"));
    await o.buscar("http://com/x");
    assert.deepEqual(o.linhas, [], String(estado));
  }
  const agr = ouvir("agr", responder(400, "{}"));
  await agr.buscar("http://agr/x");
  assert.deepEqual(agr.causas(), ["agr.http_400"], "fora do COM, um 400 é defeito nosso");
});

test("a fotografia, o pagamento e a página Social dizem a causa e respondem o mesmo de antes", async () => {
  const cair = (async () => { throw new TypeError("fetch failed", { cause: Object.assign(new Error("x"), { code: "ECONNRESET" }) }); }) as typeof fetch;
  const o = ouvir("agr", cair);
  const opcoes = { agr: "http://agr", buscar: o.buscar, credencial: o.credencial(async () => SEGREDO) };
  assert.deepEqual(await fotografiaPeloAgr(opcoes).guardar(TENANT, "SKU", new Uint8Array(1), "e"), { tipo: "sem_resposta" });
  assert.deepEqual(
    await pagamentoPeloAgr(opcoes).confirmar({ tenantId: TENANT, numeroPublico: "1", valor: "1", chave: "c" } as never),
    { tipo: "indisponivel" },
  );
  assert.deepEqual(await socialPeloAgr(opcoes).itens(TENANT), { tipo: "indisponivel" });
  assert.deepEqual(o.causas(), ["agr.ECONNRESET", "agr.ECONNRESET", "agr.ECONNRESET"]);
});

test("nenhum texto de um erro chega ao registo: nem telefone, nem NIF, nem segredo", async () => {
  const comTexto = (campos: object): Error => Object.assign(new Error(`${TELEFONE} ${NIF} ${SEGREDO}`), campos);
  const maus: unknown[] = [
    comTexto({ code: SEGREDO, name: NIF }),
    comTexto({ code: "EJOAOMANUEL", name: "JoaoManuel" }),
    new TypeError(TELEFONE, { cause: comTexto({ code: TELEFONE }) }),
    new (class X123000628 extends Error {})(NIF),
    TELEFONE, { code: NIF, name: SEGREDO }, null, undefined,
  ];
  for (const mau of maus) {
    const o = ouvir("lote", (async () => { throw mau; }) as typeof fetch);
    await assert.rejects(async () => o.buscar(`http://lote/${TELEFONE}`, { headers: { a: SEGREDO }, body: NIF, method: "POST" }));
    await assert.rejects(o.credencial(async () => { throw mau; }));
    assert.equal(o.causas().length, 2);
    for (const c of o.causas()) assert.match(c, /^lote\.(credencial\.)?(Error|Object|desconhecido)$/);
  }
  assert.equal(causaDaFalha(comTexto({})), "Error");
});

test("uma recusa que não vem de quem decide conta: o corpo não se lê, ou o COM nem percebeu o pedido", async () => {
  for (const [estado, corpo, causas] of [
    [404, "404 Not Found", ["com.http_404"]],
    [400, '{"error":"ctx"}', ["com.http_400"]],
    [400, '{"tipo":"erro","erro":"VALIDATION_ERROR"}', []],
    [403, '{"tipo":"erro","erro":"TENANT_MISMATCH"}', []],
    [409, '{"tipo":"conflito","valor":{}}', []],
  ] as const) {
    const o = ouvir("com", responder(estado, corpo));
    await new ComercioPorHttp("http://com", SEGREDO, o.buscar).listarOfertas(TENANT, ACTOR);
    assert.deepEqual(o.causas(), causas, `${estado} ${corpo}`);
  }
});

test("um ficheiro em stream segue inteiro, e diz a causa se cair a meio", async () => {
  const grande = Buffer.alloc(300_000, 7);
  const { base, s } = await servidor((pedido, resposta) => {
    if (pedido.url === "/inteiro") { resposta.end(grande); return; }
    if (pedido.url === "/desvio") { resposta.writeHead(302, { location: "/inteiro" }); resposta.end(); return; }
    resposta.writeHead(200, { "content-length": "999" });
    resposta.write("x", () => setTimeout(() => pedido.socket.destroy(), 30));
  });
  try {
    const o = ouvir("lote");
    const inteiro = await o.buscar(`${base}/inteiro`);
    assert.deepEqual(Buffer.from(await new Response(inteiro.body).arrayBuffer()), grande);
    const olhado = await o.buscar(`${base}/inteiro`);
    assert.ok(olhado.body !== null, "olhar para o corpo não o gasta");
    assert.equal((await olhado.arrayBuffer()).byteLength, grande.length);
    await (await o.buscar(`${base}/inteiro`)).body?.cancel();
    assert.deepEqual(o.linhas, []);
    const cortado = await o.buscar(`${base}/cortado`);
    await assert.rejects(new Response(cortado.body).arrayBuffer());
    await assert.rejects(o.buscar(`${base}/desvio`, { redirect: "error" }));
    assert.match(o.causas()[0] ?? "", /^lote\.corpo\.(UND_ERR_SOCKET|ECONNRESET)$/);
    assert.deepEqual(o.causas().slice(1), ["lote.redireccao_recusada"]);
  } finally {
    await fechar(s);
  }
});

test("o arranque passa por aqui em todas as chamadas a outro serviço, cada uma com o nome certo", () => {
  const fonte = readFileSync(new URL("../src/server.ts", import.meta.url), "utf8");
  for (const [nome, servico] of [["aoCom", "com"], ["aoAgr", "agr"], ["aoLote", "lote"], ["aoGwy", "gwy"]]) {
    assert.ok(fonte.includes(`const ${nome} = comCausa("${servico}", log);`), nome);
  }
  for (const [cliente, ao] of [
    ["ComercioPorHttp", "aoCom"], ["LigadorPorHttp", "aoGwy"], ["ClienteDoLote", "aoLote"], ["ClienteDosDocumentos", "aoLote"],
    ["invocadorPorHttp", "aoAgr"], ["pagamentoPeloAgr", "aoAgr"], ["fotografiaPeloAgr", "aoAgr"], ["socialPeloAgr", "aoAgr"],
  ] as const) {
    const montagens = [...fonte.matchAll(new RegExp(`(?:new )?\\b${cliente}\\(`, "g"))];
    assert.ok(montagens.length > 0, cliente);
    for (const m of montagens) {
      const nomes = [...fonte.slice(m.index, m.index + 420).matchAll(/\b(ao[A-Z]\w+)\.(buscar|credencial)\b/g)];
      // A credencial do COM lê-se no arranque, que falha sem ela.
      const exigidos = ao === "aoCom" ? ["buscar"] : ["buscar", "credencial"];
      for (const e of exigidos) assert.equal(nomes.find((n) => n[2] === e)?.[1], ao, `${cliente}.${e}`);
    }
  }
});
