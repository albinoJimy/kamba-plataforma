/** A chave de LLM de uma loja nova, criada e procurada no proxy (KAM-530). */

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { ChaveDoLlmPeloProxy, PAGINA_DO_KEY_LIST } from "../src/offboarding/litellm.ts";
import { aliasDoTenant, resumoDaChave } from "../src/provisioning/index.ts";
import { EnvSecretProvider, FamiliaNaoGravavelError, cofreDeEscritaDasChavesDoLlm, type PedidoHttp } from "../src/secrets/index.ts";
import { ProjectoFalso } from "./atendimento.apoio.ts";
import { LiteLlmFalso } from "./litellm.apoio.ts";

const A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const VALOR = "sk-ensaio";
const pedido = { alias: aliasDoTenant(A), orcamento: 7.35 };
const por = (buscar: typeof fetch) => new ChaveDoLlmPeloProxy({ base: "http://litellm:4000", chaveMestra: "mestra", buscar });

describe("KAM-530 — a chave de LLM pelo proxy", () => {
  it("cria com o valor nosso, o tecto, os modelos e a etiqueta, e acha-a pelo alias", async () => {
    const p = new LiteLlmFalso();
    const llm = por(p.buscar);
    assert.equal(await llm.procurar(pedido), null);
    assert.deepEqual(await llm.criar({ ...pedido, valor: VALOR }), { id: resumoDaChave(VALOR), nosso: true });
    assert.deepEqual(p.chaves, [{
      key_alias: `tenant-${A}`, models: ["kamba-router", "kamba-chat", "kamba-chat-fallback2", "kamba-vision", "kamba-guarda"], max_budget: 7.35,
      budget_duration: "30d", metadata: { tenant_id: A, origem: "kamba_provisioning" }, token: resumoDaChave(VALOR),
    }]);
    assert.deepEqual(await llm.procurar(pedido), { id: resumoDaChave(VALOR), nosso: true });
  });

  it("uma chave feita à mão acha-se, e diz-se que não é da saga", async () => {
    const p = new LiteLlmFalso();
    p.chaves.push({ key_alias: `tenant-${A}`, token: "do-comando", metadata: null });
    assert.deepEqual(await por(p.buscar).procurar(pedido), { id: "do-comando", nosso: false });
  });

  it("procura em todas as páginas, e recusa uma lista incompleta em vez de criar outra", async () => {
    const chaves = Array.from({ length: PAGINA_DO_KEY_LIST + 1 }, (_, i) => ({ key_alias: `outra-${i}`, token: `t${i}` }));
    chaves[PAGINA_DO_KEY_LIST] = { key_alias: `tenant-${A}`, token: "na-segunda" };
    const paginas = (total: number) => (async (url: string) => {
      const n = Number(new URL(url).searchParams.get("page"));
      return Response.json({ keys: chaves.slice((n - 1) * PAGINA_DO_KEY_LIST, n * PAGINA_DO_KEY_LIST), total_count: total });
    }) as unknown as typeof fetch;
    assert.equal((await por(paginas(chaves.length)).procurar(pedido))?.id, "na-segunda");
    await assert.rejects(por(paginas(chaves.length + 5)).procurar(pedido), /incompleto/);
  });

  it("diz de que loja é cada chave, sem a da triagem, e um alias desconhecido fica sem loja (KAM-537)", async () => {
    const p = new LiteLlmFalso();
    for (const key_alias of [`tenant-${A}`, "plataforma-screening", "feita-a-mao", null]) p.chaves.push({ key_alias, token: "x" });
    assert.deepEqual(await por(p.buscar).lojasDasChaves(), [A, null, null]);
  });

  it("uma recusa não cita a resposta, que pode ecoar a chave", async () => {
    const p = new LiteLlmFalso();
    p.falhaEm = "/key/generate";
    await assert.rejects(por(p.buscar).criar({ ...pedido, valor: VALOR }), (e: Error) => !e.message.includes(VALOR) && /400/.test(e.message));
  });
});

describe("KAM-530 — o cofre de escrita das chaves", () => {
  const base = (env: Record<string, string>) => new EnvSecretProvider({ ambiente: "prod", env });
  const COM = { KAMBA_SECRET_DOPPLER_LLM_CHAVES_ESCRITA: "chave-de-ensaio" };

  it("sem o token não há cofre", async () => {
    assert.equal(await cofreDeEscritaDasChavesDoLlm({ base: base({}), env: {} }), null);
  });

  it("grava, lê e apaga a chave de uma loja no projecto das chaves, e recusa qualquer outra família", async () => {
    const p = new ProjectoFalso();
    const urls: string[] = [];
    const cofre = await cofreDeEscritaDasChavesDoLlm({
      base: base(COM), env: {}, transporteDeEscrita: p.escrever,
      transporte: (x: PedidoHttp) => (urls.push(x.url), p.ler(x)),
    });
    const ref = `litellm_virtual_key/${A}`;
    await cofre!.gravar(ref, VALOR);
    assert.deepEqual([...(await cofre!.ler([ref]))], [[ref, VALOR]]);
    assert.match(urls[0]!, /project=kamba-llm-chaves&config=prd/);
    for (const outra of ["litellm_screening_key", `chatwoot_bot_token/${A}`]) {
      await assert.rejects(cofre!.gravar(outra, "x"), FamiliaNaoGravavelError);
    }
    await cofre!.apagar(ref);
    assert.deepEqual(p.nomes(), []);
  });
});
