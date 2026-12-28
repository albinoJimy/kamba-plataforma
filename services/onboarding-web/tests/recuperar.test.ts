/**
 * A página e a rota do dono que perdeu o telemóvel (KAM-556): o que se recusa antes de chegar à regra, e o que sai.
 * A regra mede-se em `packages/core-ts/tests/dono.test.ts`, e o percurso com a base em `db/tests_integracao`.
 */

import assert from "node:assert/strict";
import { describe, it } from "node:test";
import vm from "node:vm";

import type { PassoDaRecuperacao } from "@kamba/core-ts/dono";
import { ContadoresEmMemoria, type Telefone } from "@kamba/core-ts/inscricao";

import { rotasDaRecuperacao } from "../src/recuperar/rotas.ts";

const PEPPER = Buffer.alloc(32, 0x5a);
const METADES = { metade_1: "ABCD-EFGH-JKLM", metade_2: "NPQR-STUV-WXYZ" };
const NUMERO = "+244 999 000 601";
const PRAZO = new Date("2027-01-05T10:00:00.000Z");

function montar(passo: PassoDaRecuperacao = { estado: "codigo" }) {
  const visto: unknown[][] = [];
  const linhas: unknown[] = [];
  const app = rotasDaRecuperacao({
    recuperacao: {
      avancar: async (a, b, t: Telefone) => (visto.push(["avancar", a, b, t.revelar()]), passo),
      confirmar: async (a, b, t: Telefone, codigo) => (visto.push(["confirmar", a, b, t.revelar(), codigo]), passo),
    },
    anelDoPepper: [PEPPER, null],
    contadores: new ContadoresEmMemoria(),
    proxiesDeConfianca: 1,
    log: { info: (l: unknown) => linhas.push(l), warn: (l: unknown) => linhas.push(l) } as never,
  });
  const mandar = (corpo: unknown, cabecalhos: Record<string, string> = {}) =>
    app.request("/api/recuperar", {
      method: "POST", headers: { "content-type": "application/json", "x-forwarded-for": "198.51.100.7", ...cabecalhos },
      body: typeof corpo === "string" ? corpo : JSON.stringify(corpo),
    });
  return { app, mandar, visto, linhas };
}

describe("KAM-556: a página e a rota do dono que perdeu o telemóvel", () => {
  it("a página é a mesma para todos, não se guarda, e nenhum campo vai no endereço", async () => {
    const { app, visto } = montar();
    const r = await app.request("/entrar/recuperar?metade_1=ABCD-EFGH-JKLM");
    const corpo = await r.text();
    assert.equal(r.status, 200);
    assert.equal(r.headers.get("cache-control"), "no-store");
    assert.match(r.headers.get("content-security-policy") ?? "", /default-src 'none'/u);
    assert.equal(corpo.includes("ABCD-EFGH"), false);
    assert.equal(corpo.match(/<form /gu)?.length, 2);
    assert.equal(corpo.match(/<form [^>]*method="post"/gu)?.length, 2);
    const guiao = /<script nonce="[0-9a-f]+">([\s\S]*?)<\/script>/u.exec(corpo)?.[1] ?? "";
    assert.doesNotThrow(() => new vm.Script(guiao));
    assert.deepEqual(visto, []);
  });

  it("sem o código do SMS avança, e com ele confirma", async () => {
    const { mandar, visto } = montar();
    assert.deepEqual(await (await mandar({ ...METADES, telefone: NUMERO, tenant_id: "outra" })).json(), { estado: "codigo" });
    await mandar({ ...METADES, telefone: NUMERO, codigo: "123456" });
    const comum = [METADES.metade_1, METADES.metade_2, "+244999000601"];
    assert.deepEqual(visto, [["avancar", ...comum], ["confirmar", ...comum, "123456"]]);
  });

  it("cada passo tem a sua resposta, e nenhuma leva número, loja ou código", async () => {
    for (const [passo, estado, esperado] of [
      [{ estado: "pendente", prazo: PRAZO }, 200, { estado: "pendente", prazo: PRAZO.toISOString() }],
      [{ estado: "pendente", prazo: null }, 200, { estado: "pendente", prazo: null }],
      [{ estado: "feita" }, 200, { estado: "feita" }],
      [{ estado: "recusada", motivo: "metades" }, 401, { erro: "metades" }],
      [{ estado: "recusada", motivo: "codigo" }, 401, { erro: "codigo" }],
      [{ estado: "recusada", motivo: "cancelada" }, 409, { erro: "cancelada" }],
      [{ estado: "recusada", motivo: "novo" }, 409, { erro: "novo" }],
      [{ estado: "recusada", motivo: "limite" }, 429, { erro: "limite" }],
    ] as const) {
      const { mandar, linhas } = montar(passo);
      const r = await mandar({ ...METADES, telefone: NUMERO });
      assert.deepEqual([r.status, await r.json(), r.headers.get("cache-control")], [estado, esperado, "no-store"]);
      assert.equal(/999|ABCD|NPQR/u.test(JSON.stringify(linhas)), false);
      assert.equal(linhas.length, 1);
    }
  });

  it("o que vem mal não chega à regra", async () => {
    const { mandar, visto } = montar();
    assert.equal((await mandar({ ...METADES, telefone: "123" })).status, 400);
    assert.equal((await mandar({ ...METADES })).status, 400);
    assert.equal((await mandar("{")).status, 400);
    assert.equal((await mandar({ ...METADES, telefone: NUMERO }, { "content-type": "text/plain" })).status, 400);
    assert.equal((await mandar({ ...METADES, telefone: NUMERO, x: "y".repeat(2_000) })).status, 413);
    assert.deepEqual(visto, []);
  });

  it("dez pedidos por hora de cada código e rede, e o lixo dos outros não fecha a página ao dono", async () => {
    const { mandar, visto } = montar({ estado: "recusada", motivo: "metades" });
    const estados = [];
    for (let i = 0; i < 11; i++) estados.push((await mandar({ ...METADES, telefone: NUMERO })).status);
    assert.deepEqual(estados, [...Array<number>(10).fill(401), 429]);
    assert.equal(visto.length, 10);
    assert.equal((await mandar({ ...METADES, telefone: NUMERO }, { "x-forwarded-for": "203.0.113.9" })).status, 401);
    const outras = { metade_1: "2345-6789-ABCD", metade_2: "EFGH-JKMN-PQRS", telefone: NUMERO };
    for (let i = 0; i < 188; i++) assert.equal((await mandar({ metade_1: "x", metade_2: "y", telefone: NUMERO })).status, 401);
    assert.equal((await mandar(outras)).status, 401, "o dono, com outro codigo, na mesma rede");
    assert.equal((await mandar(outras)).status, 429, "o tecto da rede, que so protege a base");
  });
});
