/**
 * A rota dos canais com as dependências reais do arranque, contra um PostgreSQL (KAM-443).
 *
 * O `montarCanaisInternos` é o que o `server.ts` chama. Só três coisas são falsas, e
 * nenhuma se pode ter aqui: a Graph (o `GraphFalso`, por HTTP), o projecto do Doppler (em
 * memória, pelos dois transportes) e os valores dos segredos. O `pg`, o papel, a transacção
 * e o SQL são os do processo.
 *
 * Quem o corre é o `db/tests_integracao/test_gwy_canais.py`, que levanta a base e cria os
 * tenants. O processo a sério, com o `server.ts`, está nesse mesmo ficheiro.
 */

import assert from "node:assert/strict";
import { randomInt } from "node:crypto";
import { after, before, describe, it } from "node:test";

import { Logger } from "@kamba/core-ts/logger";
import { REF_DA_KEK, SESSION_INFO_VERSION, anelDaKek, decifrarToken } from "@kamba/core-ts/onboarding";
import { EnvSecretProvider } from "@kamba/core-ts/secrets";
import { Gerador, GraphFalso } from "@kamba/meta-sim";
import pg from "pg";

import { criarAppDeMetricas } from "../src/app.ts";
import { CABECALHO_DOS_CANAIS, CAMINHO_DOS_CANAIS } from "../src/canais.ts";
import { type CanaisInternos, montarCanaisInternos } from "../src/canais_internos.ts";

function exigir(nome: string): string {
  const valor = process.env[nome] ?? "";
  if (valor === "") throw new Error(`falta ${nome}`);
  return valor;
}

const URL_DA_BASE = exigir("KAMBA_GWY_CANAIS_DB_URL");
const [TENANT, OUTRO] = [exigir("ENSAIO_TENANT_A"), exigir("ENSAIO_TENANT_B")];
const CREDENCIAL = "ensaio-dos-canais";

const digitos = (n: number): string => Array.from({ length: n }, () => String(randomInt(1, 10))).join("");

/** Um projecto Doppler em memória, pelos dois transportes. */
const segredos: Record<string, string> = {};
const portasDoDoppler = {
  transporte: async () => ({ status: 200, corpo: JSON.stringify(segredos) }),
  transporteDeEscrita: async (p: { metodo?: string; url: string; corpo: string }) => {
    if (p.metodo === "DELETE") delete segredos[new URL(p.url).searchParams.get("name") ?? ""];
    else Object.assign(segredos, (JSON.parse(p.corpo) as { secrets: Record<string, string> }).secrets);
    return { status: 200, corpo: "{}" };
  },
};

const graph = new GraphFalso(new Gerador("kam-443"));
const provider = new EnvSecretProvider({
  ambiente: "staging",
  env: {
    KAMBA_SECRET_GWY_CANAIS_TOKEN: CREDENCIAL,
    KAMBA_SECRET_DOPPLER_META_TOKENS_ESCRITA: "ensaio-escrita",
    KAMBA_SECRET_KEK_TOKEN_CLIENTE: `k-ensaio:${Buffer.alloc(32, 9).toString("base64")}`,
  },
});

let servidor: { base: string; fechar: () => Promise<void> };
let internos: CanaisInternos;
let base: pg.Client;

async function arrancar(url: string): Promise<CanaisInternos> {
  return montarCanaisInternos({
    env: { KAMBA_GWY_CANAIS_DB_URL: url, KAMBA_META_APP_ID: "123456" },
    provider,
    appSecret: "ensaio-app",
    log: new Logger("gwy", { destino: { write: () => true } }),
    portas: {
      ...portasDoDoppler,
      // O pedido vai à Graph falsa pelo `fetch` a sério: só a origem muda.
      buscar: (alvo, o) => fetch(alvo.replace("https://graph.facebook.com", servidor.base), o),
    },
  });
}

function ligar(de: CanaisInternos, corpo: Record<string, unknown>): Promise<Response> {
  return Promise.resolve(
    criarAppDeMetricas(undefined, de.canais).request(CAMINHO_DOS_CANAIS, {
      method: "POST",
      headers: { "content-type": "application/json", [CABECALHO_DOS_CANAIS]: CREDENCIAL },
      body: JSON.stringify(corpo),
    }),
  );
}

const corpoDe = (tenant: string, numero: string) => ({
  tenant_id: tenant,
  code: `ensaio-code-${digitos(16)}`,
  waba_id: `109${digitos(12)}`,
  phone_number_id: numero,
  session_info: { sessionInfoVersion: SESSION_INFO_VERSION, extras: { featureType: "whatsapp_business_app_onboarding" } },
});

before(async () => {
  servidor = await graph.ouvir();
  internos = await arrancar(URL_DA_BASE);
  base = new pg.Client({ connectionString: URL_DA_BASE });
  await base.connect();
});

after(async () => {
  await base.end();
  await internos.fechar();
  await servidor.fechar();
});

describe("a rota com o que o arranque monta (KAM-443)", () => {
  const numero = `123${digitos(12)}`;
  const corpo = corpoDe(TENANT, numero);

  it("monta tudo", () => assert.equal(internos.desfecho, "canais_internos_montados"));

  it("201: o canal fica na base, e o token cifrado no projecto", async () => {
    const resposta = await ligar(internos, corpo);
    assert.equal(resposta.status, 201);
    const { rows } = await base.query<{ tenant_id: string; token_ref: string; vertical: string }>(
      "SELECT tenant_id, token_ref, vertical FROM platform.tenant_channels WHERE phone_number_id = $1",
      [numero],
    );
    assert.equal(rows.length, 1);
    assert.equal(rows[0]?.tenant_id, TENANT);
    assert.equal(rows[0]?.vertical, "vendedor");
    const nome = `KAMBA_SECRET_${(rows[0]?.token_ref ?? "").replace("/", "__").toUpperCase()}`;
    const cifrado = segredos[nome] ?? "";
    assert.notEqual(cifrado, "");
    const anel = anelDaKek(await provider.getRing(REF_DA_KEK), await provider.versions(REF_DA_KEK)); // kamba:secrets-inventory dinamico a constante REF_DA_KEK e a dona do nome; alcanca kek_token_cliente
    assert.ok(decifrarToken(anel, TENANT, cifrado).length > 0);
  });

  it("200 na repetição, sem segundo token", async () => {
    const antes = Object.keys(segredos).length;
    assert.equal((await ligar(internos, corpo)).status, 200);
    assert.equal(Object.keys(segredos).length, antes);
  });

  it("409 para outro tenant com o mesmo número: nada escrito, a recusa auditada e o token dele revogado", async () => {
    const antes = Object.keys(segredos).length;
    assert.equal((await ligar(internos, corpoDe(OUTRO, numero))).status, 409);
    assert.equal(Object.keys(segredos).length, antes);
    const { rows } = await base.query<{ fase: string; channel_id: string | null }>(
      "SELECT fase, channel_id FROM platform.channel_onboarding WHERE tenant_id = $1",
      [OUTRO],
    );
    assert.deepEqual(rows, [{ fase: "falhado", channel_id: null }]);
  });

  it("com a ligação do kamba_app, recusa e não escreve", async () => {
    const errado = await arrancar(exigir("ENSAIO_URL_APP"));
    try {
      const outroNumero = `123${digitos(12)}`;
      assert.equal((await ligar(errado, corpoDe(TENANT, outroNumero))).status, 502);
      const { rows } = await base.query("SELECT 1 FROM platform.tenant_channels WHERE phone_number_id = $1", [outroNumero]);
      assert.equal(rows.length, 0);
    } finally {
      await errado.fechar();
    }
  });
});
