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
import {
  type Cofre,
  type Graph,
  Onboarding,
  REF_DA_KEK,
  SESSION_INFO_VERSION,
  anelDaKek,
  decifrarToken,
} from "@kamba/core-ts/onboarding";
import { EnvSecretProvider } from "@kamba/core-ts/secrets";
import { Gerador, GraphFalso } from "@kamba/meta-sim";
import pg from "pg";

import { CABECALHO_DOS_CANAIS, CAMINHO_DOS_CANAIS, criarAppDosCanais } from "../src/canais.ts";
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
/** O que a Graph deixa de responder: os pedidos cujo método e caminho isto apanha. */
let caida: ((metodo: string, alvo: string) => boolean) | null = null;

async function arrancar(url: string): Promise<CanaisInternos> {
  return montarCanaisInternos({
    env: { KAMBA_GWY_CANAIS_DB_URL: url, KAMBA_META_APP_ID: "123456" },
    provider,
    appSecret: "ensaio-app",
    log: new Logger("gwy", { destino: { write: () => true } }),
    portas: {
      ...portasDoDoppler,
      // O pedido vai à Graph falsa pelo `fetch` a sério: só a origem muda.
      buscar: (alvo, o) => {
        if (caida?.(o?.method ?? "GET", alvo) === true) throw new Error("a Graph nao respondeu");
        return fetch(alvo.replace("https://graph.facebook.com", servidor.base), o);
      },
    },
  });
}

function ligar(de: CanaisInternos, corpo: Record<string, unknown>): Promise<Response> {
  return Promise.resolve(
    criarAppDosCanais(de.canais!).request(CAMINHO_DOS_CANAIS, {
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

  it("depois da recusa, com o número livre e um code novo, a mesma conta liga: 201 com canal, e não 200 sem ele", async () => {
    const recusado = corpoDe(OUTRO, `123${digitos(12)}`);
    // O número é de TENANT; a tentativa de OUTRO fica recusada, e depois o TENANT larga-o.
    const primeiro = await ligar(internos, { ...corpoDe(TENANT, recusado.phone_number_id) });
    assert.equal(primeiro.status, 201);
    assert.equal((await ligar(internos, recusado)).status, 409);
    const { onboarding_id: doDono } = (await primeiro.json()) as { onboarding_id: string };
    await base.query("DELETE FROM platform.channel_onboarding WHERE id = $1", [doDono]);
    await base.query("DELETE FROM platform.tenant_channels WHERE phone_number_id = $1", [recusado.phone_number_id]);
    // O mesmo code não reabre: já se gastou.
    assert.equal((await ligar(internos, recusado)).status, 400);
    const resposta = await ligar(internos, { ...recusado, code: `ensaio-code-${digitos(16)}` });
    assert.equal(resposta.status, 201);
    assert.notEqual(((await resposta.json()) as { channel_id: string | null }).channel_id, null);
  });

  it("a Graph cai a meio e a compensação também falha: 502, sem canal, e o que ficou lá fora fica escrito e desfaz-se na vez seguinte", async () => {
    const novo = corpoDe(TENANT, `123${digitos(12)}`);
    const contar = async (): Promise<number> =>
      Number((await base.query<{ n: string }>("SELECT count(*) AS n FROM platform.channel_onboarding")).rows[0]?.n);
    const linha = async () =>
      (
        await base.query<{ fase: string; channel_id: string | null; recursos_criados: { recurso: string }[] }>(
          "SELECT fase, channel_id, recursos_criados FROM platform.channel_onboarding WHERE waba_id = $1",
          [novo.waba_id],
        )
      ).rows[0];
    const [antes, segredosAntes] = [await contar(), Object.keys(segredos).length];
    caida = (metodo, alvo) => alvo.includes("subscribed_apps") && metodo !== "POST";
    try {
      assert.equal((await ligar(internos, novo)).status, 502);
    } finally {
      caida = null;
    }
    // A janela dos sete dias conta-a, e o token que ficou tem quem o nomeie.
    assert.equal(await contar(), antes + 1);
    const falhada = await linha();
    assert.deepEqual([falhada?.fase, falhada?.channel_id], ["falhado", null]);
    assert.deepEqual(falhada?.recursos_criados.map((r) => r.recurso), ["token", "subscricao"]);
    assert.equal(Object.keys(segredos).length, segredosAntes + 1);
    const { rows } = await base.query("SELECT 1 FROM platform.tenant_channels WHERE waba_id = $1", [novo.waba_id]);
    assert.equal(rows.length, 0);

    assert.equal((await ligar(internos, { ...novo, code: `ensaio-code-${digitos(16)}` })).status, 201);
    const ligada = await linha();
    assert.equal(ligada?.fase, "subscrito");
    // O token da vez que falhou foi revogado: fica um só, o desta.
    assert.equal(Object.keys(segredos).length, segredosAntes + 1);
  });

  it("uma tentativa que ligou o canal não se estraga com uma falha posterior", async () => {
    const boa = corpoDe(TENANT, `123${digitos(12)}`);
    assert.equal((await ligar(internos, boa)).status, 201);
    const sql = "SELECT fase, channel_id, recursos_criados, motivo FROM platform.channel_onboarding WHERE waba_id = $1";
    const antes = (await base.query(sql, [boa.waba_id])).rows;
    const servico = new Onboarding({ sql: base, graph: {} as Graph, cofre: {} as Cofre, vertical: "vendedor" });
    await servico.registarFalha(boa, new Error("x"), [{ recurso: "token", ref: "meta_client_token/x" }]);
    assert.deepEqual((await base.query(sql, [boa.waba_id])).rows, antes);
  });

  it("KAM-548: o arranque dá com que registar um número novo, e o PIN dele é o do cofre", async () => {
    const novo = {
      ...corpoDe(TENANT, `123${digitos(12)}`),
      session_info: { sessionInfoVersion: SESSION_INFO_VERSION, extras: { featureType: "whatsapp_business_onboarding" } },
    };
    assert.equal((await ligar(internos, novo)).status, 201);
    const { rows } = await base.query<{ id: string }>(
      `INSERT INTO platform.onboarding_case (tenant_id, fase, origem, nome_negocio, categoria_declarada, nif_enc, nif_hmac, phone_enc, phone_hmac)
       VALUES ($1, 'aguarda_es', 'convite', 'Loja de ensaio', 'mercearia', '\\x01', sha256($2), '\\x01', sha256($2)) RETURNING id`,
      [TENANT, Buffer.from(novo.waba_id)],
    );
    await base.query(
      `INSERT INTO platform.onboarding_guia (onboarding_id, tenant_id, estado, phone_number_id, waba_id, numero_confirmado, numero_ligado_at)
       VALUES ($1, $2, 'verificado', $3, $4, true, now())`,
      [rows[0]?.id, TENANT, novo.phone_number_id, novo.waba_id],
    );
    assert.deepEqual(await internos.registar?.(), { registados: 1, motivos: [] });
    const pin = graph.pinDoNumero(novo.phone_number_id);
    assert.match(String(pin), /^\d{6}$/);
    assert.ok(Object.entries(segredos).some(([nome, valor]) => nome.startsWith("KAMBA_SECRET_META_PIN_2FA__") && valor === pin));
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
