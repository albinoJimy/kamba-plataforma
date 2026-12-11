/**
 * As três rotas do anfitrião do HND (KAM-329): a credencial, a validação do
 * pedido e o estado que o AGR lê. A máquina e a base estão na bateria
 * `core-ts/tests_bd/modos.bd.test.ts`.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import { ConversaDesconhecidaError } from "@kamba/core-ts/modos";

import { CABECALHO_INTERNO, TECTO_DA_MENSAGEM, criarAppDoHnd } from "../src/hnd.ts";

const T = "11111111-1111-4111-8111-111111111111";
const C = "22222222-2222-4222-8222-222222222222";
const V = "33333333-3333-4333-8333-333333333333";
const PEDIDO = { tenant_id: T, contact_id: C, conversation_id: V, handoff_id: "h1", motivo: "m", resumo: "r" };

function app(estado: "waiting" | "degraded", aceite = true) {
  const abertos: unknown[] = [];
  const recebidos: unknown[] = [];
  const disparados: unknown[] = [];
  const hono = criarAppDoHnd({
    credencial: () => "certa",
    credencialDaEntrada: () => "da-entrada",
    maquina: {
      async disparar(alvo, gatilho) {
        disparados.push([alvo.tenantId, alvo.conversationId, gatilho]);
        if (alvo.conversationId !== V) throw new ConversaDesconhecidaError();
        return { resposta: { tipo: "transita", para: "pausada" }, modo: "pausada", mudou: true, ganhou: true, eventoId: null };
      },
    },
    passagem: {
      async abrir(p) {
        abertos.push(p);
        return { aberto: { externalId: estado === "waiting" ? "cw-1" : "", repetido: false, estado }, modo: null };
      },
      async receber(tenantId, segredo) {
        recebidos.push([tenantId, segredo]);
        return aceite ? { aceite: true } : { aceite: false, motivo: "secret_errado", estado: 401 };
      },
    },
  });
  return { hono, abertos, recebidos, disparados };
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
  assert.equal((await post(app("degraded").hono, "/internal/handoff", PEDIDO, cab)).status, 503);
});

test("o callback leva o tenant e o secret do bot ao HND, e devolve a recusa dele", async () => {
  const a = app("waiting", false);
  const r = await post(a.hono, `/hnd/callback/${T}`, {}, { "x-kamba-hnd-bot": "s" });
  assert.equal(r.status, 401);
  assert.deepEqual(a.recebidos, [[T, "s"]]);
  assert.equal((await post(a.hono, "/hnd/callback/nao-uuid", {}, {})).status, 401);
  assert.equal((await post(app("waiting").hono, `/hnd/callback/${T}`, {}, {})).status, 200);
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
