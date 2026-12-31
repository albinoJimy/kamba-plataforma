/**
 * O *token* de cada WABA pelo projecto Doppler dele (KAM-332, critério 4).
 *
 * Os duplos **lêem o texto do pedido** — URL, método, cabeçalhos e corpo —, como o
 * bloco do KAM-332 manda: o leitor que escreve e o gravador que lê têm de se
 * encontrar no mesmo nome, e o que o mede é o nome que vai no fio.
 *
 * **Canário:** «uma familia fora do projecto le-se do cofre do processo».
 */

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  CofreInacessivelError,
  CofrePorFamilia,
  DopplerGravador,
  DopplerSecretProvider,
  EnvSecretProvider,
  EscritorPeloGravador,
  FAMILIAS_DOS_TOKENS_DO_WABA,
  FamiliaNaoGravavelError,
  SecretAusenteError,
  cofreDeEscritaDosTokensDoWaba,
  cofreDosTokensDoWaba,
  type PedidoHttp,
  type PedidoHttpDeEscrita,
} from "../src/secrets/index.ts";

const CRIPTOGRAMA = "criptograma-de-ensaio";

/** Um projecto Doppler em memória: o gravador escreve, o leitor descarrega. */
function projecto() {
  const segredos: Record<string, string> = {};
  const leituras: PedidoHttp[] = [];
  const escritas: PedidoHttpDeEscrita[] = [];
  const ler = async (p: PedidoHttp) => {
    leituras.push(p);
    return { status: 200, corpo: JSON.stringify(segredos) };
  };
  const escrever = async (p: PedidoHttpDeEscrita) => {
    escritas.push(p);
    if (p.metodo === "DELETE") {
      const nome = new URL(p.url).searchParams.get("name") ?? "";
      if (!(nome in segredos)) return { status: 404, corpo: "{}" };
      delete segredos[nome];
      // Sem corpo, como a referência da API diz (KAM-514).
      return { status: 204, corpo: "" };
    }
    Object.assign(segredos, (JSON.parse(p.corpo) as { secrets: Record<string, string> }).secrets);
    return { status: 200, corpo: "{}" };
  };
  return { segredos, leituras, escritas, ler, escrever };
}

function leitor(ler: (p: PedidoHttp) => Promise<{ status: number; corpo: string }>, agora = () => 0) {
  return new DopplerSecretProvider({
    ambiente: "prod",
    projecto: "kamba-meta-tokens",
    config: "prod",
    tokenServico: "dp.st.leitura",
    transporte: ler,
    agora,
  });
}

function gravador(escrever: (p: PedidoHttpDeEscrita) => Promise<{ status: number; corpo: string }>) {
  return new DopplerGravador({
    ambiente: "prod",
    projecto: "kamba-meta-tokens",
    config: "prod",
    tokenServico: "dp.st.escrita",
    transporte: escrever,
    familias: FAMILIAS_DOS_TOKENS_DO_WABA,
  });
}

function cofre(p: ReturnType<typeof projecto>, env: Record<string, string> = {}) {
  return new CofrePorFamilia({
    base: new EnvSecretProvider({ ambiente: "prod", env }),
    projecto: leitor(p.ler),
    familias: FAMILIAS_DOS_TOKENS_DO_WABA,
  });
}

describe("KAM-332 — o token de cada WABA pelo projecto Doppler", () => {
  it("o que o escritor cunha, o leitor le, pelo nome em maiusculas", async () => {
    const p = projecto();
    const ref = await new EscritorPeloGravador(gravador(p.escrever)).cunhar("meta_client_token", CRIPTOGRAMA);
    assert.match(ref, /^meta_client_token\/[0-9a-f]{32}$/);
    const nome = Object.keys(p.segredos)[0] ?? "";
    assert.equal(nome, nome.toUpperCase(), "o gravador escreve em maiusculas");
    assert.match(nome, /^KAMBA_SECRET_META_CLIENT_TOKEN__[0-9A-F]{32}$/);
    assert.equal(await cofre(p).get(ref), CRIPTOGRAMA);
  });

  it("um token gravado depois da descarga le-se sem esperar o TTL dela", async () => {
    const p = projecto();
    const c = cofre(p);
    const escritor = new EscritorPeloGravador(gravador(p.escrever));
    const primeiro = await escritor.cunhar("meta_client_token", "um");
    assert.equal(await c.get(primeiro), "um");
    const segundo = await escritor.cunhar("meta_client_token", "dois");
    assert.equal(await c.get(segundo), "dois");
    assert.equal(p.leituras.length, 2, "a segunda leitura esqueceu a descarga, e so uma vez");
  });

  it("ausente a segunda vez, sobe, e nao se procura no cofre do processo", async () => {
    const p = projecto();
    const ref = "meta_client_token/0123456789abcdef0123456789abcdef";
    const env = { KAMBA_SECRET_META_CLIENT_TOKEN__0123456789abcdef0123456789abcdef: "velho-do-ambiente" };
    await assert.rejects(cofre(p, env).get(ref), SecretAusenteError);
    assert.equal(p.leituras.length, 2);
  });

  it("uma familia fora do projecto le-se do cofre do processo", async () => {
    const p = projecto();
    const env = { KAMBA_SECRET_KEK_TOKEN_CLIENTE: "kek-do-ambiente" };
    assert.equal(await cofre(p, env).get("kek_token_cliente"), "kek-do-ambiente");
    assert.equal(p.leituras.length, 0, "a KEK nao vem do projecto dos tokens");
  });

  it("revogar apaga pelo nome em maiusculas, e e idempotente", async () => {
    const p = projecto();
    const escritor = new EscritorPeloGravador(gravador(p.escrever));
    const ref = await escritor.cunhar("meta_client_token", CRIPTOGRAMA);
    await escritor.revogar(ref);
    await escritor.revogar(ref);
    const apagar = p.escritas.filter((e) => e.metodo === "DELETE");
    assert.equal(apagar.length, 2);
    const url = new URL(apagar[0]?.url ?? "");
    assert.equal(url.pathname, "/v3/configs/config/secret");
    assert.equal(url.searchParams.get("project"), "kamba-meta-tokens");
    assert.equal(url.searchParams.get("config"), "prod");
    assert.equal(url.searchParams.get("name"), `KAMBA_SECRET_${ref.replace("/", "__").toUpperCase()}`);
    assert.deepEqual(p.segredos, {});
  });

  it("o escritor recusa uma familia que nao e do projecto", async () => {
    const p = projecto();
    await assert.rejects(new EscritorPeloGravador(gravador(p.escrever)).cunhar("kek_token_cliente", "x"), FamiliaNaoGravavelError);
    assert.equal(p.escritas.length, 0);
  });

  it("apagar com a credencial recusada falha alto", async () => {
    const g = gravador(async () => ({ status: 403, corpo: "{}" }));
    await assert.rejects(g.apagar("meta_client_token/0123456789abcdef0123456789abcdef"), CofreInacessivelError);
  });

  it("dois cofres de ambientes diferentes nao se juntam", () => {
    const p = projecto();
    assert.throws(
      () =>
        new CofrePorFamilia({
          base: new EnvSecretProvider({ ambiente: "staging", env: {} }),
          projecto: leitor(p.ler),
          familias: FAMILIAS_DOS_TOKENS_DO_WABA,
        }),
      /ambientes diferentes/,
    );
  });

  it("o cofre do processo: sem o token de leitura, o do ambiente, e diz porque", async () => {
    const base = new EnvSecretProvider({ ambiente: "prod", env: {} });
    const r = await cofreDosTokensDoWaba({ base, env: {}, transporte: async () => assert.fail("sem token nao se vai ao Doppler") });
    assert.equal(r.cofre, base);
    assert.equal(r.semProjecto, "sem_token_de_leitura");
  });

  it("o cofre do processo: com o token de leitura, le o projecto nomeado com ele", async () => {
    const p = projecto();
    const ref = await new EscritorPeloGravador(gravador(p.escrever)).cunhar("meta_pin_2fa", "123456");
    const base = new EnvSecretProvider({ ambiente: "prod", env: { KAMBA_SECRET_DOPPLER_META_TOKENS_LEITURA: "dp.st.leitura" } });
    const r = await cofreDosTokensDoWaba({ base, env: { KAMBA_META_TOKENS_PROJECTO: "projecto-de-ensaio" }, transporte: p.ler });
    assert.equal(r.semProjecto, null);
    assert.equal(await r.cofre.get(ref), "123456");
    const url = new URL(p.leituras[0]?.url ?? "");
    assert.equal(url.searchParams.get("project"), "projecto-de-ensaio");
    // O slug da configuracao de `prod` no Doppler, e nao o nome do ambiente (KAM-332).
    assert.equal(url.searchParams.get("config"), "prd");
    assert.equal(p.leituras[0]?.cabecalhos.authorization, "Bearer dp.st.leitura");
  });

  it("o cofre de quem grava: um so token escreve, le de volta e apaga, e a KEK vem do ambiente (KAM-443)", async () => {
    const p = projecto();
    const env = { KAMBA_SECRET_KEK_TOKEN_CLIENTE: "kek-do-ambiente" };
    let estragar = false;
    const c = cofreDeEscritaDosTokensDoWaba({
      base: new EnvSecretProvider({ ambiente: "staging", env }),
      env: { KAMBA_META_TOKENS_PROJECTO: "projecto-de-ensaio" },
      tokenDeEscrita: "dp.st.escrita",
      transporte: p.ler,
      transporteDeEscrita: (o) => p.escrever(estragar ? { ...o, corpo: o.corpo.replace("mais-um", "mais") } : o),
    });
    const ref = await c.cunhar("meta_client_token", CRIPTOGRAMA);
    assert.equal(await c.get(ref), CRIPTOGRAMA);
    assert.equal(await c.get("kek_token_cliente"), "kek-do-ambiente");
    const escrita = JSON.parse(p.escritas[0]?.corpo ?? "{}") as Record<string, unknown>;
    assert.equal(escrita.project, "projecto-de-ensaio");
    assert.equal(escrita.config, "stg");
    assert.equal(p.leituras[0]?.cabecalhos.authorization, "Bearer dp.st.escrita");
    // KAM-619: o `get` de cima ficou na descarga guardada, e o `regravar` lê outra vez do cofre.
    await c.regravar(ref, "outro-criptograma");
    assert.equal(await c.get(ref), "outro-criptograma");
    estragar = true;
    await assert.rejects(c.regravar(ref, "mais-um"), CofreInacessivelError);
    await c.revogar(ref);
    assert.deepEqual(p.segredos, {});
    await assert.rejects(c.cunhar("kek_token_cliente", "x"), FamiliaNaoGravavelError);
  });
});

describe("os nomes do projecto, sem os valores (KAM-514)", () => {
  it("pede só os nomes, e devolve-os", async () => {
    const pedidos: PedidoHttp[] = [];
    const nomes = await leitor(async (p) => {
      pedidos.push(p);
      return { status: 200, corpo: JSON.stringify({ names: ["A", "B"] }) };
    }).nomes();
    assert.deepEqual(nomes, ["A", "B"]);
    assert.equal(new URL(pedidos[0]!.url).pathname, "/v3/configs/config/secrets/names");
  });

  it("uma resposta com outra forma levanta, e não se lê como um projecto vazio", async () => {
    for (const corpo of ["{}", "null", "não é json", '{"names":{}}', '{"names":["A",1]}']) {
      await assert.rejects(leitor(async () => ({ status: 200, corpo })).nomes(), CofreInacessivelError, corpo);
    }
    await assert.rejects(leitor(async () => ({ status: 500, corpo: '{"names":[]}' })).nomes(), CofreInacessivelError);
  });
});
