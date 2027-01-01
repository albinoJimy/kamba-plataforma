/**
 * O «Falar com a loja» do `ConsentGate` abre uma passagem no HND (KAM-333,
 * critério 8), e recai na porta antiga quando o HND não abre.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import {
  MSG_LOJA_RESPONDE_QUANDO_PUDER,
  RESUMO_DO_COLEGA,
  RESUMO_DA_LOJA,
  RESUMO_SEM_ESCOLHA,
  TEXTO_JA_COM_A_LOJA,
  modoPeloHnd,
  respostaAoBotaoMudo,
} from "../src/entrada.ts";
import { MSG_DEGRADADO } from "../src/hnd_servidor.ts";
import { TEXTOS_POR_CONFIGURAR } from "../src/por_configurar.ts";
import { MOTIVOS_SEM_GRAFO, TENTATIVAS_DA_PASSAGEM } from "@kamba/core-ts/hnd";

const T = "11111111-1111-4111-8111-111111111111";
const V = "33333333-3333-4333-8333-333333333333";
const ABERTA = JSON.stringify({ external_id: "cw-1", estado: "waiting" });
const ORIGEM = { contactId: "22222222-2222-4222-8222-222222222222", wamid: "wamid.X" };

function montar(resposta: () => Promise<Response>) {
  const pedidos: { url: string; init: RequestInit }[] = [];
  const porta: unknown[] = [];
  const modo = modoPeloHnd({
    hnd: "http://hnd.invalid",
    credencial: async () => "certa",
    porta: async (...a) => {
      porta.push(a.slice(0, 3));
    },
    buscar: (async (url: string, init: RequestInit) => {
      pedidos.push({ url, init });
      return resposta();
    }) as typeof fetch,
  });
  return { modo, pedidos, porta };
}

test("com o HND a abrir, a porta antiga nao corre", async () => {
  const { modo, pedidos, porta } = montar(async () => new Response(ABERTA, { status: 200 }));
  await modo(T, V, "humano", ORIGEM);
  assert.deepEqual(porta, []);
  assert.equal(pedidos.length, 1);
  assert.equal(pedidos[0]!.url, "http://hnd.invalid/internal/handoff");
  assert.equal((pedidos[0]!.init.headers as Record<string, string>)["x-kamba-interno"], "certa");
  const corpo = JSON.parse(pedidos[0]!.init.body as string) as Record<string, string>;
  assert.equal(corpo.contact_id, ORIGEM.contactId);
  assert.equal(corpo.conversation_id, V);
  assert.match(corpo.handoff_id!, /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-8[0-9a-f]{3}-[0-9a-f]{12}$/);
});

test("a mesma mensagem da a mesma passagem, outra mensagem outra", async () => {
  const { modo, pedidos } = montar(async () => new Response(ABERTA, { status: 200 }));
  await modo(T, V, "humano", ORIGEM);
  await modo(T, V, "humano", ORIGEM);
  await modo(T, V, "humano", { ...ORIGEM, wamid: "wamid.Y" });
  const ids = pedidos.map((p) => (JSON.parse(p.init.body as string) as { handoff_id: string }).handoff_id);
  assert.equal(ids[0], ids[1]);
  assert.notEqual(ids[0], ids[2]);
});

for (const [nome, resposta] of [
  ["degradada", async () => new Response("{}", { status: 503 })],
  // Uma repeticao cuja primeira tentativa nunca abriu no Chatwoot: 200, sem conversa.
  ["repetida sem conversa", async () => new Response(JSON.stringify({ external_id: "", estado: "waiting" }), { status: 200 })],
  ["recusada", async () => new Response("{}", { status: 401 })],
  ["sem resposta", async () => Promise.reject(new TypeError("rede"))],
] as const) {
  test(`com o HND ${nome}, recai na porta antiga`, async () => {
    const { modo, porta } = montar(resposta);
    await modo(T, V, "humano", ORIGEM);
    assert.deepEqual(porta, [[T, V, "humano"]]);
  });
}

test("a pausa nao passa pelo HND", async () => {
  const { modo, pedidos, porta } = montar(async () => new Response(ABERTA, { status: 200 }));
  await modo(T, V, "pausada", ORIGEM);
  assert.equal(pedidos.length, 0);
  assert.deepEqual(porta, [[T, V, "pausada"]]);
});

// ------------------------------------------------------------------ KAM-343, critério 10

/** Com o aviso ao cliente e a fila do corte 3, como o `principal` monta. */
function montarComAviso(resposta: () => Promise<Response>) {
  const avisos: { chave: string; texto: string; botoes: number }[] = [];
  const jobs: { id: string; carga: Record<string, unknown>; opcoes?: { tentativas?: number } }[] = [];
  const porta: unknown[] = [];
  const modo = modoPeloHnd({
    hnd: "http://hnd.invalid",
    credencial: async () => "certa",
    porta: async (...a) => {
      porta.push(a.slice(0, 3));
    },
    buscar: (async () => resposta()) as typeof fetch,
    avisar: async (destino, corpo) => {
      avisos.push({ chave: destino.idempotencyKey, texto: corpo.texto, botoes: corpo.botoes.length });
      return "wamid.saiu";
    },
    fila: {
      enfileirar: async (id, carga, opcoes) => {
        jobs.push({ id, carga: { ...carga }, ...(opcoes ? { opcoes } : {}) });
        return true;
      },
    },
  });
  return { modo, avisos, jobs, porta };
}

const COM_CANAL = { ...ORIGEM, channelId: "canal-1", phoneNumberId: "pn-1" };

test("o texto ao cliente e o do HND degradado", () => {
  assert.equal(MSG_LOJA_RESPONDE_QUANDO_PUDER, MSG_DEGRADADO);
});

test("**com o HND a abrir, o cliente nao recebe o aviso da loja nem nada se enfileira** (criterio 10)", async () => {
  const { modo, avisos, jobs } = montarComAviso(async () => new Response(ABERTA, { status: 200 }));
  await modo(T, V, "humano", COM_CANAL);
  assert.deepEqual(avisos, []);
  assert.deepEqual(jobs, []);
});

for (const [nome, resposta, enfileira] of [
  // A degradada ja esta na fila do corte 3, pelo `abertura:` que o HND enfileirou.
  ["degradada", async () => new Response("{}", { status: 503 }), false],
  ["repetida sem conversa", async () => new Response(JSON.stringify({ external_id: "" }), { status: 200 }), false],
  ["recusada", async () => new Response("{}", { status: 401 }), true],
  ["com erro", async () => new Response("{}", { status: 500 }), true],
  ["inalcancavel", async () => Promise.reject(new TypeError("rede")), true],
] as const) {
  test(`**com o HND ${nome}, o cliente sabe que a loja responde quando puder** (criterio 10)`, async () => {
    const { modo, avisos, jobs, porta } = montarComAviso(resposta);
    await modo(T, V, "humano", COM_CANAL);
    assert.deepEqual(porta, [[T, V, "humano"]]);
    assert.deepEqual(avisos, [{ chave: "hnd:loja_quando_puder:wamid.X", texto: MSG_LOJA_RESPONDE_QUANDO_PUDER, botoes: 0 }]);
    if (!enfileira) {
      assert.deepEqual(jobs, []);
      return;
    }
    assert.equal(jobs.length, 1);
    assert.match(jobs[0]!.id, /^passagem:[0-9a-f-]{36}$/);
    assert.equal(jobs[0]!.carga.tenant_id, T);
    assert.equal(jobs[0]!.carga.conversation_id, V);
    assert.equal(jobs[0]!.carga.motivo, "falar_com_a_loja");
    assert.equal(jobs[0]!.carga.resumo, RESUMO_DA_LOJA);
    assert.equal(`passagem:${jobs[0]!.carga.handoff_id as string}`, jobs[0]!.id);
    // Mais tentativas do que o espelho (achado 2), e a hora do pedido, para o PARAR depois dele.
    assert.equal(jobs[0]!.opcoes?.tentativas, TENTATIVAS_DA_PASSAGEM);
    assert.ok(!Number.isNaN(Date.parse(jobs[0]!.carga.pedido_em as string)));
  });
}

test("um aviso da loja que nao sai nao desfaz o modo, e uma fila em baixo tambem nao", async () => {
  const porta: unknown[] = [];
  const modo = modoPeloHnd({
    hnd: "http://hnd.invalid",
    credencial: async () => "certa",
    porta: async (...a) => {
      porta.push(a.slice(0, 3));
    },
    buscar: (async () => Promise.reject(new TypeError("rede"))) as typeof fetch,
    avisar: async () => Promise.reject(new Error("meta")),
    fila: { enfileirar: async () => Promise.reject(new Error("redis")) },
  });
  await modo(T, V, "humano", COM_CANAL);
  assert.deepEqual(porta, [[T, V, "humano"]]);
});

test("**o «Falar com um colega» em pausa leva o resumo proprio, e o da loja o dele** (decisao 3A)", async () => {
  const { modo, pedidos } = montar(async () => new Response(ABERTA, { status: 200 }));
  await modo(T, V, "humano", { ...ORIGEM, pedido: "colega" });
  await modo(T, V, "humano", { ...ORIGEM, wamid: "wamid.Z" });
  const resumos = pedidos.map((p) => (JSON.parse(p.init.body as string) as { resumo: string; motivo: string }));
  assert.equal(resumos[0]?.resumo, RESUMO_DO_COLEGA);
  assert.equal(resumos[1]?.resumo, RESUMO_DA_LOJA);
  // O mesmo motivo: as duas nascem na entrada, sem grafo do AGR (`MOTIVOS_SEM_GRAFO`).
  assert.equal(resumos[0]?.motivo, "falar_com_a_loja");
  assert.doesNotMatch(RESUMO_DO_COLEGA, /aviso/);
});

test("**quem nao pediu uma pessoa nao fica escrito como quem pediu** (KAM-635)", async () => {
  const { modo, pedidos } = montar(async () => new Response(ABERTA, { status: 200 }));
  await modo(T, V, "humano", { ...ORIGEM, pedido: "sem_escolha" });
  const corpo = JSON.parse(pedidos[0]!.init.body as string) as { resumo: string; motivo: string };
  assert.equal(corpo.resumo, RESUMO_SEM_ESCOLHA);
  assert.match(corpo.resumo, /não pediu uma pessoa/);
  assert.equal(corpo.motivo, "sem_escolha_no_aviso");
  // Sem isto, o «resolved» pedia ao AGR uma retoma que ele recusa.
  assert.ok(MOTIVOS_SEM_GRAFO.includes(corpo.motivo));
});

test("**um botao mudo responde, uma vez por toque, e a falha nao sobe** (KAM-635)", async () => {
  const saidas: unknown[][] = [];
  const toque = { tenantId: T, contactId: ORIGEM.contactId, conversationId: V, channelId: "canal-1", phoneNumberId: "pn-1", wamid: "wamid.X" };
  const { wamid, ...destino } = toque;
  await respostaAoBotaoMudo(async (...a) => {
    saidas.push(a);
    return "wamid.S";
  })(toque);
  assert.deepEqual(saidas, [[{ ...destino, idempotencyKey: `chr:ja_com_a_loja:${wamid}` }, { texto: TEXTO_JA_COM_A_LOJA, botoes: [] }]]);
  await respostaAoBotaoMudo(async () => Promise.reject(new Error("rede")))(toque);
});

// ------------------------------------------------------------------ KAM-447

test("**numa loja sem o atendimento configurado a conversa espera em pausa, e o texto nao promete a loja** (KAM-447)", async () => {
  const avisos: { chave: string; texto: string; botoes: readonly string[] }[] = [];
  const jobs: string[] = [];
  const modos: string[] = [];
  const resposta = JSON.stringify({ estado: "degraded", por_configurar: true });
  const montada = (estado: number) =>
    modoPeloHnd({
      hnd: "http://hnd.invalid",
      credencial: async () => "certa",
      porta: async (_t, _v, modo) => void modos.push(modo),
      pausar: async (t, v) => void modos.push(`pausar:${t === T && v === V}`),
      buscar: (async () => new Response(resposta, { status: estado })) as typeof fetch,
      avisar: async (destino, corpo) => {
        avisos.push({ chave: destino.idempotencyKey, texto: corpo.texto, botoes: corpo.botoes });
        return "wamid.saiu";
      },
      fila: { enfileirar: async (id) => (jobs.push(id), true) },
    });
  await montada(503)(T, V, "humano", COM_CANAL);
  assert.deepEqual(modos, ["pausar:true"]);
  assert.deepEqual(avisos, [
    { chave: "hnd:loja_quando_puder:wamid.X", texto: TEXTOS_POR_CONFIGURAR.noConsentimento, botoes: ["continuar"] },
  ]);
  assert.deepEqual(jobs, [], "o HND ja a tem na fila");

  // So o 503 do HND o diz: um erro qualquer com o mesmo corpo e o HND em baixo.
  modos.length = 0;
  await montada(500)(T, V, "humano", COM_CANAL);
  assert.deepEqual(modos, ["humano"]);
  assert.equal(avisos[1]?.texto, MSG_LOJA_RESPONDE_QUANDO_PUDER);
});
