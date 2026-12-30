/**
 * As três rotas do anfitrião do HND (KAM-329): a credencial, a validação do
 * pedido e o estado que o AGR lê. A máquina e a base estão na bateria
 * `core-ts/tests_bd/modos.bd.test.ts`.
 */

import assert from "node:assert/strict";
import { createHmac } from "node:crypto";
import { test } from "node:test";

import { ConversaDesconhecidaError } from "@kamba/core-ts/modos";

import { CABECALHO_INTERNO, TECTO_DA_MENSAGEM, criarAppDoHnd } from "../src/hnd.ts";

const T = "11111111-1111-4111-8111-111111111111";
const C = "22222222-2222-4222-8222-222222222222";
const V = "33333333-3333-4333-8333-333333333333";
/** Uma conversa cuja transicao falha na base (KAM-333, 3A). */
const FALHA = "44444444-4444-4444-8444-444444444444";
const PEDIDO = { tenant_id: T, contact_id: C, conversation_id: V, handoff_id: "h1", motivo: "m", resumo: "r" };

function app(estado: "waiting" | "degraded" | "resumed", aceite = true, mudou = true, porConfigurar = false) {
  const avisos: Record<string, unknown>[] = [];
  const avisados: unknown[] = [];
  const abertos: unknown[] = [];
  const recebidos: unknown[] = [];
  const disparados: unknown[] = [];
  const hono = criarAppDoHnd({
    log: { warn: (c: Record<string, unknown>) => avisos.push(c) } as never,
    credencial: () => "certa",
    credencialDaEntrada: () => "da-entrada",
    segredoDoBot: () => "segredo-do-bot",
    maquina: {
      async disparar(alvo, gatilho) {
        disparados.push([alvo.tenantId, alvo.conversationId, gatilho]);
        if (alvo.conversationId === FALHA) throw new Error("base em baixo");
        if (alvo.conversationId !== V) throw new ConversaDesconhecidaError();
        return { resposta: { tipo: "transita", para: "pausada" }, modo: "pausada", mudou, ganhou: true, eventoId: null };
      },
    },
    avisarPausa: async (alvo) => {
      avisados.push([alvo.tenantId, alvo.conversationId, alvo.motivo]);
    },
    passagem: {
      async abrir(p) {
        abertos.push(p);
        return { aberto: { externalId: estado === "waiting" ? "cw-1" : "", repetido: false, estado, porConfigurar }, modo: null };
      },
      async receber(tenantId, segredo) {
        recebidos.push([tenantId, segredo]);
        return aceite ? { aceite: true } : { aceite: false, motivo: "secret_errado", estado: 401 };
      },
    },
  });
  return { hono, abertos, recebidos, disparados, avisados, avisos };
}

function post(hono: ReturnType<typeof app>["hono"], rota: string, corpo: unknown, cabecalhos: Record<string, string>) {
  return hono.request(rota, {
    method: "POST",
    headers: { "content-type": "application/json", ...cabecalhos },
    body: JSON.stringify(corpo),
  });
}

test("sem a credencial interna, 401 e o HND nao e chamado", async () => {
  const a = app("waiting");
  for (const cab of [{}, { [CABECALHO_INTERNO]: "errada" }, { [CABECALHO_INTERNO]: "" }]) {
    assert.equal((await post(a.hono, "/internal/handoff", PEDIDO, cab)).status, 401);
  }
  assert.equal(a.abertos.length, 0);
});

test("a credencial da entrada abre a passagem, e nao pausa conversas (decisao 3A, KAM-333)", async () => {
  const a = app("waiting");
  const cab = { [CABECALHO_INTERNO]: "da-entrada" };
  assert.equal((await post(a.hono, "/internal/handoff", PEDIDO, cab)).status, 200);
  assert.equal(a.abertos.length, 1);
  const pausa = { tenant_id: T, conversation_id: V, motivo: "handoff_degradado" };
  assert.equal((await post(a.hono, "/internal/modos/pausa", pausa, cab)).status, 401);
  assert.equal(a.disparados.length, 0);
});

test("um pedido sem um campo, ou com um id que nao e UUID, e 400", async () => {
  const a = app("waiting");
  const cab = { [CABECALHO_INTERNO]: "certa" };
  assert.equal((await post(a.hono, "/internal/handoff", { ...PEDIDO, resumo: "" }, cab)).status, 400);
  assert.equal((await post(a.hono, "/internal/handoff", { ...PEDIDO, contact_id: "+244..." }, cab)).status, 400);
  assert.equal(a.abertos.length, 0);
});

test("aceite: 200 com o external_id; degradado: 503, e o AGR degrada", async () => {
  const cab = { [CABECALHO_INTERNO]: "certa" };
  const ok = await post(app("waiting").hono, "/internal/handoff", PEDIDO, cab);
  assert.equal(ok.status, 200);
  assert.deepEqual(await ok.json(), { external_id: "cw-1", estado: "waiting" });
  const degradada = await post(app("degraded").hono, "/internal/handoff", PEDIDO, cab);
  assert.equal(degradada.status, 503);
  assert.deepEqual(await degradada.json(), { estado: "degraded" });
  // KAM-447: a entrada so diz outra coisa ao cliente porque isto vem no corpo.
  const semConta = await post(app("degraded", true, true, true).hono, "/internal/handoff", PEDIDO, cab);
  assert.equal(semConta.status, 503);
  assert.deepEqual(await semConta.json(), { estado: "degraded", por_configurar: true });
});

test("cada recusa da passagem deixa o motivo no log, sem o corpo (KAM-333)", async () => {
  const cab = { [CABECALHO_INTERNO]: "certa" };
  const a = app("resumed");
  assert.equal((await post(a.hono, "/internal/handoff", PEDIDO, {})).status, 401);
  assert.equal((await post(a.hono, "/internal/handoff", { ...PEDIDO, resumo: "" }, cab)).status, 400);
  // A passagem que ja existia e fechou: o `handoff_id` repetido do reteste de 2026-12-14.
  assert.equal((await post(a.hono, "/internal/handoff", PEDIDO, cab)).status, 503);
  assert.deepEqual(a.avisos, [
    { outcome: "passagem_recusada", error_code: "unauthorized" },
    { outcome: "passagem_recusada", error_code: "invalid" },
    { outcome: "passagem_recusada", error_code: "estado_resumed", tenant_id: T },
  ]);
  // O aceite nao avisa.
  const ok = app("waiting");
  assert.equal((await post(ok.hono, "/internal/handoff", PEDIDO, cab)).status, 200);
  assert.deepEqual(ok.avisos, []);
});

/** Os cabecalhos com que o Chatwoot 4.18 assina (`lib/webhooks/trigger.rb`). */
function assinado(corpo: unknown, segredo: string, momento = Math.floor(Date.now() / 1000)) {
  const texto = JSON.stringify(corpo);
  const hex = createHmac("sha256", segredo).update(`${momento}.${texto}`).digest("hex");
  return { "x-chatwoot-timestamp": String(momento), "x-chatwoot-signature": `sha256=${hex}` };
}

test("o callback assinado pelo Chatwoot leva o secret do bot ao HND, e devolve a recusa dele", async () => {
  const corpo = { event: "conversation_status_changed" };
  const a = app("waiting", false);
  assert.equal((await post(a.hono, `/hnd/callback/${T}`, corpo, assinado(corpo, "segredo-do-bot"))).status, 401);
  assert.deepEqual(a.recebidos, [[T, "segredo-do-bot"]]);
  assert.equal((await post(a.hono, "/hnd/callback/nao-uuid", {}, {})).status, 401);
  assert.equal((await post(app("waiting").hono, `/hnd/callback/${T}`, corpo, assinado(corpo, "segredo-do-bot"))).status, 200);
});

test("o callback sem assinatura, com outra chave, antigo ou com o corpo mudado nao leva o secret (KAM-333)", async () => {
  const corpo = { event: "conversation_status_changed" };
  const a = app("waiting");
  const velho = Math.floor(Date.now() / 1000) - 301;
  await post(a.hono, `/hnd/callback/${T}`, corpo, {});
  await post(a.hono, `/hnd/callback/${T}`, corpo, { "x-kamba-hnd-bot": "segredo-do-bot" });
  await post(a.hono, `/hnd/callback/${T}`, corpo, assinado(corpo, "outro"));
  await post(a.hono, `/hnd/callback/${T}`, corpo, assinado(corpo, "segredo-do-bot", velho));
  await post(a.hono, `/hnd/callback/${T}`, { event: "outro" }, assinado(corpo, "segredo-do-bot"));
  const segredos = (a.recebidos as [string, string | null][]).map(([, s]) => s);
  assert.equal(segredos.length, 5);
  assert.ok(segredos.every((s) => s !== "segredo-do-bot"));
  assert.equal(segredos[0], null);
});

test("a pausa do AGR: credencial, motivo da lista e UUID; dispara pausa_do_assistente", async () => {
  const a = app("waiting");
  const cab = { [CABECALHO_INTERNO]: "certa" };
  const corpo = { tenant_id: T, conversation_id: V, motivo: "handoff_degradado" };
  assert.equal((await post(a.hono, "/internal/modos/pausa", corpo, {})).status, 401);
  assert.equal((await post(a.hono, "/internal/modos/pausa", { ...corpo, motivo: "opt_out" }, cab)).status, 400);
  assert.equal((await post(a.hono, "/internal/modos/pausa", { ...corpo, conversation_id: "x" }, cab)).status, 400);
  assert.equal(a.disparados.length, 0);
  const ok = await post(a.hono, "/internal/modos/pausa", { ...corpo, motivo: "abuso" }, cab);
  assert.equal(ok.status, 200);
  assert.deepEqual(await ok.json(), { aceite: true });
  assert.deepEqual(a.disparados, [[T, V, "pausa_do_assistente"]]);
  // Outra conversa (de outro tenant, ou purgada): 200 sem efeito e sem 500 (KAM-333, critério 9:
  // a transição corre depois da resposta, e a recusa fica no log).
  assert.equal((await post(a.hono, "/internal/modos/pausa", { ...corpo, conversation_id: C }, cab)).status, 200);
});

// KAM-333, critério 9: a pausa responde sem esperar pela tranca que o turno do AGR segura.
test("a pausa responde sem esperar pela transição", async () => {
  let comecou = false;
  const a = criarAppDoHnd({
    credencial: () => "certa",
    segredoDoBot: () => assert.fail(),
    passagem: { abrir: async () => assert.fail(), receber: async () => assert.fail() } as never,
    maquina: {
      disparar: () => {
        comecou = true;
        return new Promise(() => {}); // o turno nunca larga a tranca, neste ensaio
      },
    } as never,
  });
  const r = await post(a, "/internal/modos/pausa", { tenant_id: T, conversation_id: V, motivo: "abuso" }, { [CABECALHO_INTERNO]: "certa" });
  assert.equal(r.status, 200);
  assert.ok(comecou);
});

test("a mensagem do AGR chega a passagem; acima do tecto fica de fora (KAM-333)", async () => {
  const cab = { [CABECALHO_INTERNO]: "certa" };
  const a = app("waiting");
  await post(a.hono, "/internal/handoff", { ...PEDIDO, mensagem: "Vou passar." }, cab);
  await post(a.hono, "/internal/handoff", { ...PEDIDO, mensagem: "x".repeat(TECTO_DA_MENSAGEM + 1) }, cab);
  assert.equal((a.abertos[0] as { mensagem?: string }).mensagem, "Vou passar.");
  assert.equal((a.abertos[1] as { mensagem?: string }).mensagem, undefined);
});

test("o evento que pediu a passagem chega com ela; o que nao e um UUID fica de fora (KAM-476)", async () => {
  const cab = { [CABECALHO_INTERNO]: "certa" };
  const a = app("waiting");
  await post(a.hono, "/internal/handoff", { ...PEDIDO, event_id: T }, cab);
  await post(a.hono, "/internal/handoff", { ...PEDIDO, event_id: null }, cab);
  await post(a.hono, "/internal/handoff", { ...PEDIDO, event_id: "h_1" }, cab);
  await post(a.hono, "/internal/handoff", PEDIDO, cab);
  assert.deepEqual(a.abertos.map((p) => (p as { eventId?: string | null }).eventId), [T, null, undefined, undefined]);
});

test("a pausa por handoff_degradado avisa o cliente, e so quando mudou o modo (KAM-333)", async () => {
  const cab = { [CABECALHO_INTERNO]: "certa" };
  const corpo = { tenant_id: T, conversation_id: V, motivo: "handoff_degradado" };
  const esperar = () => new Promise((r) => setImmediate(r));

  const a = app("waiting");
  assert.equal((await post(a.hono, "/internal/modos/pausa", corpo, cab)).status, 200);
  await esperar();
  assert.deepEqual(a.avisados, [[T, V, "handoff_degradado"]], "a degradacao avisa");

  // KAM-607: o motivo chega ao aviso, que e quem diz para onde ligar.
  const p = app("waiting");
  assert.equal((await post(p.hono, "/internal/modos/pausa", { ...corpo, motivo: "handoff_degradado_perigo" }, cab)).status, 200);
  await esperar();
  assert.deepEqual(p.avisados, [[T, V, "handoff_degradado_perigo"]]);

  // KAM-343, criterio 4: a pausa por abuso tambem avisa, com o motivo dela.
  const b = app("waiting");
  await post(b.hono, "/internal/modos/pausa", { ...corpo, motivo: "abuso" }, cab);
  await esperar();
  assert.deepEqual(b.avisados, [[T, V, "abuso"]]);

  // Controlo negativo: a repeticao do pedido (o modo ja era `pausada`) nao repete o aviso.
  const c = app("waiting", true, false);
  await post(c.hono, "/internal/modos/pausa", corpo, cab);
  await esperar();
  assert.deepEqual(c.avisados, []);

  // Controlo negativo: a conversa desconhecida nao avisa ninguem.
  const d = app("waiting");
  await post(d.hono, "/internal/modos/pausa", { ...corpo, conversation_id: C }, cab);
  await esperar();
  assert.deepEqual(d.avisados, []);
});

test("a pausa da degradacao que falha avisa na mesma; a do abuso nao (KAM-333, 3A)", async () => {
  // O AGR deixou de compor o aviso quando esta rota responde 200: sem isto, uma pausa
  // falhada deixava o cliente sem mensagem nenhuma.
  const cab = { [CABECALHO_INTERNO]: "certa" };
  const esperar = () => new Promise((r) => setImmediate(r));
  const a = app("waiting");
  await post(a.hono, "/internal/modos/pausa", { tenant_id: T, conversation_id: FALHA, motivo: "handoff_degradado" }, cab);
  await esperar();
  await esperar();
  assert.deepEqual(a.avisados, [[T, FALHA, "handoff_degradado"]]);
  assert.equal(a.avisos.at(-1)?.["outcome"], "pausa_falhou");
  const p = app("waiting");
  await post(p.hono, "/internal/modos/pausa", { tenant_id: T, conversation_id: FALHA, motivo: "handoff_degradado_perigo" }, cab);
  await esperar();
  await esperar();
  assert.deepEqual(p.avisados, [[T, FALHA, "handoff_degradado_perigo"]], "KAM-607");
  const b = app("waiting");
  await post(b.hono, "/internal/modos/pausa", { tenant_id: T, conversation_id: FALHA, motivo: "abuso" }, cab);
  await esperar();
  await esperar();
  assert.deepEqual(b.avisados, []);
});

test("um tratador que falha sem ligacao a base di-lo no registo (KAM-579)", async () => {
  for (const [mensagem, codigo] of [
    ["timeout exceeded when trying to connect", "sem_ligacao_a_base"],
    ["outra falha", "tratador_falhou"],
  ] as const) {
    const codigos: unknown[] = [];
    const hono = criarAppDoHnd({
      credencial: () => {
        throw new Error(mensagem);
      },
      log: { excepcao: (_erro: unknown, codigo: unknown) => codigos.push(codigo) },
    } as never);
    assert.equal((await post(hono, "/internal/handoff", PEDIDO, {})).status, 500);
    assert.deepEqual(codigos, [codigo]);
  }
});
