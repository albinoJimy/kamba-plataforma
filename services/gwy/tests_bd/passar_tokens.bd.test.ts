/**
 * O comando que passa os *tokens* de WhatsApp para a chave nova, contra um PostgreSQL e um Doppler em memória que falha
 * em cada pedido, à vez (KAM-619). Corre-o o `db/tests_integracao/test_gwy_canais.py`.
 */

import assert from "node:assert/strict";
import { randomBytes, randomInt } from "node:crypto";
import { after, before, beforeEach, describe, it } from "node:test";

import { cifrarToken, decifrarToken, kidDoCriptograma } from "@kamba/core-ts/onboarding";
import { cunharRef } from "@kamba/core-ts/secrets";
import pg from "pg";

import { type PortasDaPassagem, FaltaError, dizer, passarTokens } from "../src/passar_tokens.ts";

const URL_DA_BASE = process.env["KAMBA_GWY_CANAIS_DB_URL"]!;
const TENANT = process.env["ENSAIO_TENANT_B"]!;
const chave = () => randomBytes(32).toString("base64");
const [K1, K2] = [chave(), chave()];
const nomeDe = (ref: string) => `KAMBA_SECRET_${ref.replace("/", "__").toUpperCase()}`;

let segredos: Record<string, string>;
let pedidos: number;
/** O pedido que falha, contado desde 1; `depois`, se o cofre o cumpriu e só a resposta se perdeu. */
let falha: { em: number; depois: boolean } | null;
let registo: Record<string, unknown>[];
let base: pg.Client;
const refs: string[] = [];

async function pedir<T>(fazer: () => T): Promise<T> {
  pedidos += 1;
  if (falha?.em !== pedidos) return fazer();
  if (falha.depois) fazer();
  throw new Error("a rede caiu");
}

const portas = (extra: Partial<PortasDaPassagem> = {}, chaves: Record<string, string> = {}): PortasDaPassagem => ({
  env: {
    KAMBA_AMBIENTE: "staging",
    KAMBA_SECRET_DOPPLER_META_TOKENS_ESCRITA: "ensaio-escrita",
    KAMBA_SECRET_KEK_TOKEN_CLIENTE: `k2:${K2}`,
    KAMBA_SECRET_KEK_TOKEN_CLIENTE_ANTERIOR: `k1:${K1}`,
    ...chaves,
  },
  sql: base as never,
  log: Object.fromEntries(["info", "warn", "error"].map((n) => [n, (l: Record<string, unknown>) => void registo.push(l)])) as never,
  soContar: false,
  noServidor: [],
  transporte: () => pedir(() => ({ status: 200, corpo: JSON.stringify(segredos) })),
  transporteDeEscrita: (p) =>
    pedir(() => {
      Object.assign(segredos, (JSON.parse(p.corpo) as { secrets: Record<string, string> }).secrets);
      return { status: 200, corpo: "{}" };
    }),
  esperar: async () => {},
  ...extra,
});

before(async () => {
  base = new pg.Client({ connectionString: URL_DA_BASE });
  await base.connect();
  await base.query("BEGIN");
  // Só os três destes ensaios contam: os canais dos outros ficheiros não estão neste cofre. Desfaz-se tudo no fim.
  await base.query("UPDATE platform.tenant_channels SET estado = 'desligado'");
  for (let i = 0; i < 3; i += 1) {
    const ref = cunharRef("meta_client_token");
    refs.push(ref);
    await base.query(
      `INSERT INTO platform.tenant_channels (tenant_id, waba_id, phone_number_id, channel_mode, vertical, token_ref)
       VALUES ($1, $2, $3, 'cloud_only', 'vendedor', $4)`,
      [TENANT, `109${randomInt(1e9, 1e10)}`, `123${randomInt(1e9, 1e10)}`, ref],
    );
  }
});

after(async () => {
  await base.query("ROLLBACK");
  await base.end();
});

beforeEach(() => {
  segredos = Object.fromEntries(refs.map((ref, i) => [nomeDe(ref), cifrarToken(K1, "k1", TENANT, `ensaio-token-${i}`)]));
  pedidos = 0;
  falha = null;
  registo = [];
});

/** Cada loja abre com o anel que se der, no token que tinha. */
function todasAbrem(anel: Record<string, string>): void {
  refs.forEach((ref, i) => assert.equal(decifrarToken(anel, TENANT, segredos[nomeDe(ref)]!), `ensaio-token-${i}`));
}

describe("os tokens guardados passam para a chave nova (KAM-619)", () => {
  it("conta sem escrever, passa todos, e no fim a antiga não faz falta", async () => {
    const antes = { ...segredos };
    assert.equal(dizer(portas().log, await passarTokens(portas({ soContar: true }))), 3);
    assert.deepEqual(segredos, antes);
    assert.deepEqual(registo.map((l) => l["outcome"]), ["vistas_3", "passadas_0", "ilegiveis_0", "por_passar_3"]);
    assert.equal(dizer(portas().log, await passarTokens(portas())), 0);
    todasAbrem({ k2: K2 });
    assert.equal(dizer(portas().log, await passarTokens(portas({ soContar: true }))), 0);
    // A segunda troca seguida.
    const K3 = chave();
    const outra = { KAMBA_SECRET_KEK_TOKEN_CLIENTE: `k3:${K3}`, KAMBA_SECRET_KEK_TOKEN_CLIENTE_ANTERIOR: `k2:${K2}` };
    assert.equal(dizer(portas().log, await passarTokens(portas({}, outra))), 0);
    todasAbrem({ k3: K3 });
  });

  it("com o cofre a falhar em cada pedido, à vez, nenhuma loja fica sem token e repetir acaba o trabalho", async () => {
    await passarTokens(portas());
    const total = pedidos;
    assert.ok(total >= 7, "uma leitura, e uma escrita e uma leitura por loja");
    for (const depois of [false, true]) {
      for (let em = 1; em <= total; em += 1) {
        segredos = Object.fromEntries(refs.map((ref, i) => [nomeDe(ref), cifrarToken(K1, "k1", TENANT, `ensaio-token-${i}`)]));
        [pedidos, falha] = [0, { em, depois }];
        // Sem esperar outra vez: é o processo a morrer ali.
        await assert.rejects(passarTokens(portas({ esperar: async (ms) => { if (ms >= 60_000) throw new Error("morreu"); } })), /morreu/);
        todasAbrem({ k1: K1, k2: K2 });
        falha = null;
        assert.equal(dizer(portas().log, await passarTokens(portas())), 0);
        todasAbrem({ k2: K2 });
      }
    }
  });

  it("uma recusa do cofre espera um minuto e continua, e ao fim de cinco desiste", async () => {
    const esperas: number[] = [];
    // Falha a leitura de volta da primeira escrita.
    const antes = JSON.stringify(segredos);
    let falhou = false;
    const transporte = async () => {
      if (!falhou && JSON.stringify(segredos) !== antes) {
        falhou = true;
        return { status: 429, corpo: "" };
      }
      return { status: 200, corpo: JSON.stringify(segredos) };
    };
    assert.equal((await passarTokens(portas({ transporte, esperar: async (ms) => void esperas.push(ms) }))).porPassar, 0);
    assert.equal(esperas.filter((ms) => ms === 60_000).length, 1);
    // Os canais dos outros ensaios, que este cofre não tem, também esperam: conta-se o que se escreveu.
    todasAbrem({ k2: K2 });
    assert.ok(esperas.filter((ms) => ms === 2_000).length >= 2);
    const recusa = async () => ({ status: 429, corpo: "" });
    esperas.length = 0;
    await assert.rejects(passarTokens(portas({ transporte: recusa, esperar: async (ms) => void esperas.push(ms) })), { name: "CofreInacessivelError" });
    assert.equal(esperas.filter((ms) => ms === 60_000).length, 4);
  });

  it("um token que não abre diz a loja, nunca o valor, e a antiga não sai", async () => {
    segredos[nomeDe(refs[0]!)] = cifrarToken(chave(), "k0", TENANT, "ensaio-perdido");
    assert.equal(dizer(portas().log, await passarTokens(portas())), 3);
    assert.deepEqual(registo[0], { outcome: "token_ilegivel", error_code: "token_ilegivel", tenant_id: TENANT });
    assert.deepEqual(registo.slice(1).map((l) => l["outcome"]), ["vistas_3", "passadas_2", "ilegiveis_1", "por_passar_1"]);
    assert.equal(kidDoCriptograma(segredos[nomeDe(refs[1]!)]!), "k2");
  });

  it("sem o acesso ao cofre recusa, em vez de dar zero", async () => {
    await assert.rejects(
      passarTokens(portas({ soContar: true }, { KAMBA_SECRET_DOPPLER_META_TOKENS_ESCRITA: "" })),
      (erro) => erro instanceof FaltaError && erro.code === "sem_token_de_escrita",
    );
  });
});
