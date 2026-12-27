/**
 * A leitura e a regra dos avisos da Meta sobre o número da loja (KAM-441). O que muda na base mede-se em
 * `tests_bd/avisos_meta.bd.test.ts`. Os corpos são os exemplos da documentação da Meta, lida a 2026-12-27.
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it, test } from "node:test";

import {
  AVISOS_DO_NUMERO,
  type Avisos,
  type ConteudoDeGestao,
  METRICA_CANAIS_COM_AVISO,
  MetricasDosAvisosDaMeta,
  avisoDoNumero,
  avisosDaBase,
  emVigor,
  estadoParaEnvio,
  instanteDaMeta,
  juntar,
  lerGestao,
  lerQualidadeDoNumero,
  mudancasDe,
  semAsCaducadas,
} from "../src/avisos_meta/index.ts";
import { avisoDaCarga } from "../src/avisos_meta/fila_bullmq.ts";
import { explodir } from "../src/entrada/explosao.ts";

const T0 = new Date("2026-12-27T12:00:00.000Z");
const depois = (h: number): Date => new Date(T0.getTime() + h * 3_600_000);
const HORA = Math.floor(T0.getTime() / 1000);
const conta = (valor: unknown): ConteudoDeGestao => lerGestao("account_update", "W1", HORA, valor).conteudo;

/** Aplica uma sequência de `account_update`, cada um com a sua hora. */
function sequencia(...passos: readonly (readonly [Date, unknown])[]): Avisos {
  return passos.reduce<Avisos>((a, [em, v]) => juntar(a, mudancasDe(conta(v)), em).depois, {});
}
const restricao = (tipo: string, ate: Date | null) => ({
  event: "ACCOUNT_RESTRICTION",
  restriction_info: [{ restriction_type: tipo, ...(ate === null ? {} : { expiration: Math.floor(ate.getTime() / 1000) }) }],
});

test("a conta lê-se da waba_info, a hora do entry.time, e o motivo do disconnection_info", () => {
  const g = lerGestao("account_update", "OUTRA", HORA, {
    event: "PARTNER_REMOVED",
    waba_info: { waba_id: "W9" },
    disconnection_info: { reason: "CHANGE_NUMBER", initiated_by: "USER" },
  });
  assert.deepEqual(g, {
    wabaId: "W9",
    ocorridoEm: T0.toISOString(),
    conteudo: { de: "conta", evento: "PARTNER_REMOVED", motivo: "CHANGE_NUMBER", banimento: null, restricoes: [] },
  });
  assert.equal(lerGestao("account_update", "W1", undefined, { event: "ACCOUNT_DELETED" }).ocorridoEm, null);
});

test("um carimbo em segundos, em milissegundos ou em texto dá o mesmo; o que não é um não dá nada", () => {
  for (const v of [HORA, HORA * 1000, String(HORA)]) assert.equal(instanteDaMeta(v), T0.toISOString());
  for (const v of [0, -1, "ontem", null, {}, Number.NaN, 1e300]) assert.equal(instanteDaMeta(v), null);
});

test("os outros seis tipos lêem-se com os nomes da documentação", () => {
  const ler = (kind: Parameters<typeof lerGestao>[0], v: unknown) => lerGestao(kind, "W1", HORA, v).conteudo;
  assert.deepEqual(ler("phone_number_quality_update", { event: "ONBOARDING", current_limit: "TIER_2K", max_daily_conversations_per_business: "TIER_10K" }), {
    de: "limites", escalao: "TIER_10K", maxNumeros: null,
  });
  assert.deepEqual(ler("business_capability_update", { max_phone_numbers_per_business: 20 }), { de: "limites", escalao: null, maxNumeros: 20 });
  assert.deepEqual(
    ler("account_alerts", { entity_type: "PHONE_NUMBER", entity_id: "P1", alert_info: { alert_severity: "CRITICAL", alert_status: "ACTIVE", alert_type: "X", alert_description: "d" } }),
    { de: "alerta", phoneNumberId: "P1", texto: "CRITICAL ACTIVE X: d" },
  );
  const t = { message_template_name: "aviso", message_template_language: "pt-PT" };
  const mudanca = (kind: Parameters<typeof lerGestao>[0], v: object) => {
    const c = ler(kind, { ...t, ...v });
    assert.ok(c.de === "template" && c.nome === "aviso" && c.idioma === "pt_PT");
    return c.mudanca;
  };
  assert.deepEqual(mudanca("message_template_status_update", { event: "PAUSED" }), { que: "estado", valor: "PAUSED", motivo: null });
  assert.deepEqual(mudanca("message_template_quality_update", { new_quality_score: "RED" }), { que: "qualidade", valor: "RED" });
  assert.deepEqual(mudanca("template_category_update", { previous_category: "UTILITY", new_category: "MARKETING" }), { que: "categoria", valor: "MARKETING", feita: true });
  // O aviso prévio traz a categoria de agora na `new_category`, e a que aí vem na `correct_category`.
  assert.deepEqual(mudanca("template_category_update", { new_category: "UTILITY", correct_category: "MARKETING" }), { que: "categoria", valor: "MARKETING", feita: false });
});

test("um corpo sem a forma documentada fica ilegível, e nunca levanta", () => {
  for (const v of [null, 3, [], {}, { event: 7 }, { event: "x".repeat(65) }, { event: "a\u0000b" }]) assert.deepEqual(conta(v), { de: "ilegivel" });
  assert.deepEqual(mudancasDe({ de: "ilegivel" }), {});
  const c = conta({ event: "ACCOUNT_RESTRICTION", restriction_info: "sim" });
  assert.deepEqual(mudancasDe(c), {});
});

test("cada evento mexe no seu assunto, e os que não são do número não mexem em nada", () => {
  const casos: readonly (readonly [unknown, Record<string, boolean>])[] = [
    [{ event: "PARTNER_REMOVED" }, { parceria: true }],
    [{ event: "PARTNER_APP_UNINSTALLED" }, { parceria: true }],
    [{ event: "ACCOUNT_OFFBOARDED" }, { ligacao: true }],
    [{ event: "ACCOUNT_RECONNECTED" }, { ligacao: false }],
    [{ event: "ACCOUNT_DELETED" }, { conta: true }],
    [{ event: "DISABLED_UPDATE", ban_info: { waba_ban_state: "DISABLE" } }, { conta: true, conta_em_risco: false }],
    [{ event: "DISABLED_UPDATE", ban_info: { waba_ban_state: "REINSTATE" } }, { conta: false, conta_em_risco: false }],
    [{ event: "DISABLED_UPDATE", ban_info: { waba_ban_state: "SCHEDULE_FOR_DISABLE" } }, { conta_em_risco: true }],
    [{ event: "DISABLED_UPDATE", ban_info: { waba_ban_state: "NOVO" } }, {}],
    [{ event: "ACCOUNT_VIOLATION", violation_info: { violation_type: "SCAM" } }, { conta_em_risco: true }],
    [restricao("RESTRICTED_BIZ_INITIATED_MESSAGING", null), { iniciar_conversas: true }],
    [restricao("RESTRICTED_CUSTOMER_INITIATED_MESSAGING", null), { responder: true }],
    [restricao("RESTRICTED_ADD_PHONE_NUMBER_ACTION", null), {}],
    [{ event: "PARTNER_ADDED" }, {}],
    [{ event: "MM_LITE_TERMS_SIGNED" }, {}],
    [{ event: "ALGO_NOVO" }, {}],
  ];
  for (const [v, esperado] of casos) {
    const m = mudancasDe(conta(v));
    assert.deepEqual(Object.fromEntries(Object.entries(m).map(([k, x]) => [k, x?.activo])), esperado, JSON.stringify(v));
  }
});

test("duas restrições do mesmo tipo: vale a mais longa, e a sem prazo dura mais do que todas", () => {
  const info = (...ates: (Date | null)[]) => ({
    event: "ACCOUNT_RESTRICTION",
    restriction_info: ates.flatMap((a) => restricao("RESTRICTED_BIZ_INITIATED_MESSAGING", a).restriction_info),
  });
  assert.equal(mudancasDe(conta(info(depois(5), depois(2)))).iniciar_conversas?.ate, depois(5).toISOString());
  assert.equal(mudancasDe(conta(info(null, depois(2)))).iniciar_conversas?.ate, null);
  assert.equal(mudancasDe(conta(info(depois(2), null))).iniciar_conversas?.ate, null);
});

test("fora de ordem, vale a data do evento, nos dois sentidos", () => {
  const desactivada = { event: "DISABLED_UPDATE", ban_info: { waba_ban_state: "DISABLE" } };
  const reposta = { event: "DISABLED_UPDATE", ban_info: { waba_ban_state: "REINSTATE" } };
  assert.equal(emVigor(sequencia([depois(1), reposta], [T0, desactivada]), "conta", depois(2)), false);
  assert.equal(emVigor(sequencia([depois(1), desactivada], [T0, reposta]), "conta", depois(2)), true);
  // No mesmo segundo vale a que chegou por último: a data não as distingue.
  assert.equal(emVigor(sequencia([T0, desactivada], [T0, reposta]), "conta", depois(2)), false);
  const { mudou } = juntar(sequencia([depois(1), reposta]), mudancasDe(conta(desactivada)), T0);
  assert.deepEqual(mudou, []);
});

test("um assunto não desfaz outro: a conta reposta não religa um número que o dono desligou", () => {
  const a = sequencia([T0, { event: "PARTNER_REMOVED" }], [depois(1), { event: "DISABLED_UPDATE", ban_info: { waba_ban_state: "REINSTATE" } }], [depois(2), { event: "ACCOUNT_RECONNECTED" }]);
  assert.equal(estadoParaEnvio("ativo", null, a, depois(3)).estadoCanal, "desligado");
});

test("o que o envio lê: o proibido fica proibido, e só até à hora que a Meta disse", () => {
  const inicio = sequencia([T0, restricao("RESTRICTED_BIZ_INITIATED_MESSAGING", depois(24))]);
  const resposta = sequencia([T0, restricao("RESTRICTED_CUSTOMER_INITIATED_MESSAGING", depois(24))]);
  const canal = (estado: string, motivo: string | null, a: Avisos, em: Date) => estadoParaEnvio(estado, motivo, a, em).estadoCanal;
  assert.equal(canal("restrito", "policy", inicio, depois(23)), "restrito");
  assert.equal(canal("restrito", "policy", inicio, depois(24)), "ativo");
  assert.equal(canal("restrito", "policy", resposta, depois(23)), "desligado");
  assert.equal(canal("restrito", "policy", resposta, depois(24)), "ativo");
  // As restrições dos outros tickets continuam a sê-lo.
  assert.equal(canal("restrito", "quality", {}, T0), "restrito");
  assert.equal(canal("restrito", "payment_method", inicio, depois(24)), "restrito");
  assert.equal(canal("desligado", null, {}, T0), "desligado");
  assert.equal(canal("ativo", null, {}, T0), "ativo");
});

test("a restrição caducada apaga-se com a data do aviso, para o seguinte se comparar com ele", () => {
  const a = sequencia([T0, restricao("RESTRICTED_BIZ_INITIATED_MESSAGING", depois(1))]);
  assert.equal(semAsCaducadas(a, depois(0.5)), null);
  const limpa = semAsCaducadas(a, depois(2));
  assert.equal(limpa?.iniciar_conversas?.activo, false);
  assert.equal(limpa?.iniciar_conversas?.em, T0.toISOString());
  assert.equal(semAsCaducadas(limpa ?? {}, depois(3)), null);
});

test("um valor estragado na base não pára o envio da loja", () => {
  assert.deepEqual(avisosDaBase(null), {});
  assert.deepEqual(avisosDaBase({ conta: { activo: "sim", em: "x" }, outra: 1, parceria: null }), {});
  assert.deepEqual(avisosDaBase({ conta: { activo: true, em: T0.toISOString(), ate: "nunca", motivo: "m", antes: "pendente" } }), {
    conta: { activo: true, em: T0.toISOString(), ate: null, motivo: "m", antes: "pendente" },
  });
});

const corpo = (time: number, field: string, value: unknown) => ({ object: "whatsapp_business_account", entry: [{ id: "W1", time, changes: [{ field, value }] }] });

test("a explosão junta a gestão, e a hora distingue dois avisos iguais em dias diferentes", () => {
  const de = (time: number) => explodir(corpo(time, "account_update", { event: "ACCOUNT_OFFBOARDED" }), "a".repeat(64)).eventos[0];
  const um = de(HORA);
  assert.equal(um?.gestao?.conteudo.de, "conta");
  assert.equal(um?.phoneNumberId, null);
  assert.equal(de(HORA)?.eventKey, um?.eventKey);
  assert.notEqual(de(HORA + 86_400)?.eventKey, um?.eventKey);
  // Os outros campos ficam como estavam: a chave deles não muda com a hora.
  const historico = (time: number) => explodir(corpo(time, "history", { x: 1 }), "a".repeat(64)).eventos[0];
  assert.equal(historico(HORA)?.gestao, undefined);
  assert.equal(historico(HORA)?.eventKey, historico(HORA + 1)?.eventKey);
});

test("a carga da fila passa por JSON sem perder nada, e uma estragada levanta", () => {
  const aviso = { kind: "account_update" as const, eventKey: "k", recebidoEm: T0.toISOString(), gestao: lerGestao("account_update", "W1", HORA, { event: "ACCOUNT_DELETED" }) };
  assert.deepEqual(avisoDaCarga(JSON.parse(JSON.stringify(aviso))), aviso);
  for (const m of [null, {}, { ...aviso, kind: "history" }, { ...aviso, eventKey: "" }, { ...aviso, recebidoEm: "x" }, { ...aviso, gestao: {} }]) {
    assert.throws(() => avisoDaCarga(m), TypeError);
  }
});

test("a qualidade pergunta-se à Graph, e um erro não leva o número", async () => {
  const pedidos: string[] = [];
  const responder = (estado: number, corpoDaMeta: unknown) =>
    (async (url: string | URL | Request) => {
      pedidos.push(String(url));
      return new Response(JSON.stringify(corpoDaMeta), { status: estado });
    }) as typeof fetch;
  const ler = (estado: number, c: unknown) => lerQualidadeDoNumero({ token: "t", phoneNumberId: "555", base: "http://meta", buscar: responder(estado, c) });
  assert.equal(await ler(200, { quality_rating: "RED", id: "555" }), "RED");
  assert.match(pedidos[0] ?? "", /^http:\/\/meta\/v[\d.]+\/555\?fields=quality_rating$/);
  assert.equal(await ler(200, { id: "555" }), null);
  await assert.rejects(ler(400, { error: {} }), (e: Error) => /400/.test(e.message) && !e.message.includes("555"));
});

test("as métricas aparecem a zero, e o gauge só com uma leitura boa", () => {
  const m = new MetricasDosAvisosDaMeta();
  assert.match(m.exposicao(), /meta_avisos_total\{evento="account_update",desfecho="sem_canal"\} 0/);
  assert.ok(!m.exposicao().includes(METRICA_CANAIS_COM_AVISO));
  m.observarEmVigor(new Map([["conta_desactivada", 2]]));
  assert.match(m.exposicao(), /canal_com_aviso_da_meta\{tipo="conta_desactivada"\} 2/);
  m.observarEmVigor(null);
  assert.ok(!m.exposicao().includes(METRICA_CANAIS_COM_AVISO));
});

describe("o que se diz ao dono", () => {
  // O mesmo ficheiro prova o `que_aviso` do AGR (`services/agr/tests/test_canal_ao_dono.py`): a página «Canal» e a
  // mensagem do WhatsApp não podem dizer coisas diferentes do mesmo número.
  const { agora, casos } = JSON.parse(readFileSync(new URL("./fixtures/avisos_do_numero.json", import.meta.url), "utf8")) as {
    agora: string;
    casos: { nome: string; estado: string; motivo: string | null; avisos: unknown; que: string | null; ate: string | null }[];
  };
  for (const c of casos) {
    it(c.nome, () => {
      const dito = avisoDoNumero(c.estado, c.motivo, avisosDaBase(c.avisos), new Date(agora));
      assert.deepEqual(dito, c.que === null ? null : { que: c.que, ate: c.ate });
    });
  }

  it("há um caso por aviso", () => {
    assert.deepEqual(new Set(casos.map((c) => c.que).filter((q) => q !== null)), new Set(AVISOS_DO_NUMERO));
  });
});
