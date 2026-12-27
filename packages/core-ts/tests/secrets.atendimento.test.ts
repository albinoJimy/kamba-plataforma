/** De onde se lêem e onde se escrevem os segredos do atendimento (KAM-448). */

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  CofreInacessivelError,
  EnvSecretProvider,
  FamiliaNaoGravavelError,
  SecretAusenteError,
  cofreDeConferenciaDoAtendimento,
  cofreDeEscritaDoAtendimento,
  cofreDoAtendimento,
  type PedidoHttp,
} from "../src/secrets/index.ts";
import { VALIDADE_MS } from "../src/secrets/espelho.ts";
import { ProjectoFalso } from "./atendimento.apoio.ts";

const TENANT = "11111111-1111-4111-8111-111111111111";
const OUTRA = "22222222-2222-4222-8222-222222222222";
const DO_AMBIENTE = "KAMBA_SECRET_CHATWOOT_BOT_TOKEN__11111111_1111_4111_8111_111111111111";
const REF = `chatwoot_bot_token/${TENANT}`;
const LEITURA = { KAMBA_SECRET_DOPPLER_ATENDIMENTO_LEITURA: "chave-de-leitura" };
const ambiente = (env: Record<string, string>) => new EnvSecretProvider({ ambiente: "prod", env });

describe("KAM-448 — o cofre de quem le", () => {
  it("sem o token de leitura e o cofre do processo, como antes", async () => {
    const base = ambiente({ [DO_AMBIENTE]: "do-ambiente" });
    const r = await cofreDoAtendimento({ base, env: {}, transporte: () => assert.fail("não se chama o Doppler") });
    assert.equal(r.semProjecto, "sem_token_de_leitura");
    assert.equal(await r.cofre.get(REF), "do-ambiente");
  });

  it("com ele, as tres familias vem do projecto e nunca do ambiente; as outras do ambiente", async () => {
    const p = new ProjectoFalso();
    const pedidos: PedidoHttp[] = [];
    const base = ambiente({ ...LEITURA, [DO_AMBIENTE]: "do-ambiente", KAMBA_SECRET_AGR_INTERNAL_TOKEN: "outro" });
    const { cofre, semProjecto, renovar } = await cofreDoAtendimento({
      base,
      env: { KAMBA_ATENDIMENTO_PROJECTO: "projecto-de-ensaio" },
      transporte: (pedido) => (pedidos.push(pedido), p.ler(pedido)),
    });
    assert.equal(semProjecto, null);
    await assert.rejects(cofre.get(REF), SecretAusenteError);
    // A loja ligada depois do arranque lê-se sem reiniciar ninguém.
    await (await p.cofre()).gravar(REF, "do-projecto");
    await renovar();
    assert.equal(await cofre.get(REF), "do-projecto");
    assert.equal(await cofre.get("agr_internal_token"), "outro");
    assert.match(pedidos[0]!.url, /project=projecto-de-ensaio&config=prd&/);
    assert.equal(pedidos[0]!.cabecalhos["authorization"], "Bearer chave-de-leitura");
  });

  it("o projecto em baixo nao impede o arranque, e so falham as familias dele", async () => {
    const p = new ProjectoFalso();
    p.emBaixo = true;
    const base = ambiente({ ...LEITURA, KAMBA_SECRET_AGR_INTERNAL_TOKEN: "outro" });
    const { cofre } = await cofreDoAtendimento({ base, env: {}, transporte: p.ler });
    await cofre.health();
    assert.equal(await cofre.get("agr_internal_token"), "outro");
    await assert.rejects(cofre.get(REF), CofreInacessivelError);
  });
});

describe("KAM-448 — ler um segredo nunca espera pela rede", () => {
  it("com o Doppler pendurado serve o que tem, um ausente nao descarrega, e passado o prazo levanta", async () => {
    const p = new ProjectoFalso();
    await (await p.cofre()).gravar(REF, "valor");
    let pedidos = 0;
    let pendurado = false;
    let agora = 0;
    const mudancas: (string | null)[] = [];
    const { cofre, renovar } = await cofreDoAtendimento({
      base: ambiente(LEITURA),
      env: {},
      transporte: (pedido) => ((pedidos += 1), pendurado ? new Promise(() => {}) : p.ler(pedido)),
      agora: () => agora,
      aoMudar: (c) => mudancas.push(c),
    });
    assert.equal(pedidos, 1);
    pendurado = true;
    void renovar();
    assert.equal(await cofre.get(REF), "valor");
    for (let i = 0; i < 5; i += 1) await assert.rejects(cofre.get(`chatwoot_bot_token/${OUTRA}`), SecretAusenteError);
    assert.equal(pedidos, 2, "só a renovação foi à rede");

    pendurado = false;
    p.emBaixo = true;
    agora = VALIDADE_MS;
    await renovar();
    await renovar();
    assert.equal(await cofre.get(REF), "valor");
    agora += 1;
    await assert.rejects(cofre.get(REF), CofreInacessivelError);
    p.emBaixo = false;
    await renovar();
    assert.equal(await cofre.get(REF), "valor");
    assert.deepEqual(mudancas, ["CofreInacessivelError", null]);
  });
});

describe("KAM-448 — o cofre do gate", () => {
  it("so existe com o token de leitura, e le por ele", async () => {
    const escrita = { KAMBA_SECRET_DOPPLER_ATENDIMENTO_ESCRITA: "chave-de-escrita" };
    assert.equal(await cofreDeConferenciaDoAtendimento({ base: ambiente(escrita), env: {} }), null);
    const p = new ProjectoFalso();
    const usados: (string | undefined)[] = [];
    const cofre = await cofreDeConferenciaDoAtendimento({
      base: ambiente({ ...escrita, ...LEITURA }),
      env: {},
      transporte: (pedido) => (usados.push(pedido.cabecalhos["authorization"]), p.ler(pedido)),
    });
    await cofre!.ler([REF]);
    assert.deepEqual(usados, ["Bearer chave-de-leitura"]);
  });
});

describe("KAM-448 — o cofre da ligacao", () => {
  it("sem o token de escrita nao ha cofre", async () => {
    assert.equal(await cofreDeEscritaDoAtendimento({ base: ambiente(LEITURA), env: {} }), null);
  });

  it("le sempre de novo, diz so o que existe, e nao grava outras familias", async () => {
    const p = new ProjectoFalso();
    const cofre = await p.cofre();
    assert.equal((await cofre.ler([REF])).size, 0);
    await cofre.gravar(REF, "um");
    assert.deepEqual([...(await cofre.ler([REF, `chatwoot_bot_secret/${TENANT}`]))], [[REF, "um"]]);
    await cofre.apagar(REF);
    await cofre.apagar(REF);
    assert.equal((await cofre.ler([REF])).size, 0);
    await assert.rejects(cofre.gravar("chatwoot_platform_token", "x"), FamiliaNaoGravavelError);
    p.emBaixo = true;
    await assert.rejects(cofre.ler([REF]), CofreInacessivelError);
  });
});
