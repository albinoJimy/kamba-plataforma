/**
 * A régua da mensalidade (KAM-058, KAM-534): o que se mede sem PostgreSQL, que é o calendário, as flags e o agendamento.
 *
 * O resto (assinaturas, passos, paragem, retoma, quem não pára) mede-se contra a base, com os papéis verdadeiros, em
 * `tests_bd/regua.bd.test.ts`: uma base falsa repetia aqui o que o SQL devia fazer, e não o que faz.
 */

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import type { ClienteSql } from "../src/eventos/publicador.ts";
import {
  DIAS_DE_TESTE,
  INTERVALO_DA_ABERTURA_MS,
  INTERVALO_DA_REGUA_MS,
  MetricasDaRegua,
  PASSOS_DA_REGUA,
  REGUA,
  SQL_BILLING_CONTA,
  SQL_BILLING_VOLTA,
  VoltaDaCobranca,
  agendar,
  diaDaParagem,
  mensalidadeLigada,
  paragemLigada,
  passoSeguinte,
  somarDias,
} from "../src/pagamentos/index.ts";

describe("régua: o calendário", () => {
  it("30 dias de teste e 10 dias até parar, que são decisões do fundador", () => {
    assert.equal(DIAS_DE_TESTE, 30);
    assert.equal(REGUA.dias.paragem - REGUA.dias.pedido, 10);
    const dias = PASSOS_DA_REGUA.map((p) => REGUA.dias[p]);
    assert.deepEqual(dias, [...dias].sort((a, b) => a - b), "os passos vão pela ordem dos dias");
  });

  it("cada passo conta do dia em que o anterior chegou, e a data prometida é a mesma nos dois avisos", () => {
    assert.deepEqual(passoSeguinte(null, "2026-11-01"), { passo: "pedido", desde: "2026-11-01" });
    assert.deepEqual(passoSeguinte({ passo: "pedido", entregue: "2026-11-01" }, "x"), { passo: "lembrete", desde: "2026-11-04" });
    assert.deepEqual(passoSeguinte({ passo: "lembrete", entregue: "2026-11-04" }, "x"), { passo: "aviso", desde: "2026-11-08" });
    assert.deepEqual(passoSeguinte({ passo: "aviso", entregue: "2026-11-08" }, "x"), { passo: "paragem", desde: "2026-11-11" });
    assert.equal(passoSeguinte({ passo: "paragem", entregue: "2026-11-11" }, "x"), null);
    assert.equal(diaDaParagem("lembrete", "2026-11-04"), "2026-11-11");
    assert.equal(diaDaParagem("aviso", "2026-11-08"), "2026-11-11");
  });

  it("um aviso que chega tarde empurra a paragem, e nunca a encurta", () => {
    assert.equal(passoSeguinte({ passo: "aviso", entregue: "2026-11-20" }, "x")?.desde, "2026-11-23");
  });

  it("os dias somam-se por cima do fim do mês e do ano", () => {
    assert.equal(somarDias("2026-12-30", 3), "2027-01-02");
    assert.equal(somarDias("2027-02-27", 2), "2027-03-01");
  });
});

describe("régua: as flags", () => {
  it("só «ligada» liga, e uma não liga a outra", () => {
    for (const valor of [undefined, "", "sim", "true", "1", "LIGADA", "desligada"]) {
      assert.equal(mensalidadeLigada({ KAMBA_MENSALIDADE: valor }), false);
      assert.equal(paragemLigada({ KAMBA_MENSALIDADE: "ligada", KAMBA_PARAGEM_DO_ASSISTENTE: valor }), false);
    }
    assert.equal(mensalidadeLigada({ KAMBA_MENSALIDADE: "ligada" }), true);
    assert.equal(paragemLigada({ KAMBA_MENSALIDADE: "ligada" }), false);
    assert.equal(paragemLigada({ KAMBA_PARAGEM_DO_ASSISTENTE: "ligada" }), false, "sem cobranca ninguem retomava a loja");
    assert.equal(paragemLigada({ KAMBA_MENSALIDADE: "ligada", KAMBA_PARAGEM_DO_ASSISTENTE: " ligada " }), true);
  });
});

describe("régua: as métricas", () => {
  it("saem a zero antes do primeiro passo, e sem a loja", () => {
    const m = new MetricasDaRegua();
    for (const p of PASSOS_DA_REGUA) assert.match(m.exposicao(), new RegExp(`^dunning_step_total\\{passo="${p}"\\} 0$`, "m"));
    m.passo("paragem");
    m.adiadas(2);
    assert.match(m.exposicao(), /^dunning_step_total\{passo="paragem"\} 1$/m);
    assert.match(m.exposicao(), /^mensalidade_paragens_adiadas 2$/m);
    assert.doesNotMatch(m.exposicao(), /tenant/);
  });
});

describe("processo: a volta do pay e o agendamento", () => {
  it("as aprovações correm em cada volta, a abertura de dez em dez minutos, e sem conta a abertura não correu bem", async () => {
    const chamadas: { sql: string; p: readonly unknown[] }[] = [];
    const bd = {
      query: async (sql: string, p: readonly unknown[] = []) => {
        chamadas.push({ sql, p });
        return { rows: [], rowCount: 0 };
      },
    } as unknown as ClienteSql;
    const volta = new VoltaDaCobranca();
    const t0 = Date.parse("2026-11-13T10:00:00Z");
    for (const ms of [0, INTERVALO_DA_REGUA_MS, INTERVALO_DA_ABERTURA_MS - 1, INTERVALO_DA_ABERTURA_MS]) {
      const r = await volta.correr(bd, { agora: new Date(t0 + ms), gerarId: () => "x" });
      assert.equal(r.abertura !== null, ms === 0 || ms === INTERVALO_DA_ABERTURA_MS, String(ms));
    }
    assert.equal(chamadas.filter((c) => c.sql === SQL_BILLING_CONTA).length, 2);
    const batimentos = chamadas.filter((c) => c.sql === SQL_BILLING_VOLTA).map((c) => [c.p[0], c.p[2]]);
    assert.equal(batimentos.filter(([tarefa]) => tarefa === "aprovacoes").length, 4);
    assert.deepEqual(batimentos.filter(([tarefa]) => tarefa === "abertura"), [["abertura", false], ["abertura", false]]);
  });

  it("corre logo, não sobrepõe voltas, diz a falha, e parar espera pela volta a meio", async () => {
    let aCorrer = 0;
    let voltas = 0;
    const falhas: string[] = [];
    let terceira = (): void => {};
    const chegou = new Promise<void>((r) => { terceira = r; });
    const parar = agendar(async () => {
      aCorrer += 1;
      assert.equal(aCorrer, 1, "uma volta de cada vez");
      voltas += 1;
      if (voltas === 3) terceira();
      await new Promise((r) => setTimeout(r, 5));
      aCorrer -= 1;
      if (voltas === 1) throw new Error("a primeira cai");
    }, 1, (e) => falhas.push((e as Error).message));
    await chegou;
    await parar();
    assert.equal(aCorrer, 0);
    assert.deepEqual(falhas, ["a primeira cai"]);
    const depois = voltas;
    await new Promise((r) => setTimeout(r, 20));
    assert.equal(voltas, depois);
  });
});
