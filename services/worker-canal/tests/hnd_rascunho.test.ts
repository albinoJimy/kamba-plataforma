/**
 * O `postDraft` no anfitrião do HND e a decisão do operador (KAM-377).
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import { ATRIBUTO_DA_CONVERSA, RESPOSTAS_AO_OPERADOR } from "@kamba/core-ts/hnd";

import { CABECALHO_INTERNO, criarAppDoHnd, type PedidoDeRascunho } from "../src/hnd.ts";
import { SQL_CONTACTO_DA_CONVERSA, SQL_RASCUNHOS_PENDENTES, decidirRascunho } from "../src/hnd_servidor.ts";

const T = "11111111-1111-4111-8111-111111111111";
const C = "22222222-2222-4222-8222-222222222222";
const V = "33333333-3333-4333-8333-333333333333";
const DRAFT = "b".repeat(64);
const CORPO = { tenant_id: T, contact_id: C, conversation_id: V, draft_id: DRAFT, texto: "Custa 1500 Kz.", pergunta: "Quanto custa?" };

function app(opcoes: { semRascunho?: boolean; falhar?: boolean; aceite?: boolean } = {}) {
  const publicados: PedidoDeRascunho[] = [];
  const decididos: unknown[] = [];
  const hono = criarAppDoHnd({
    credencial: () => "certa",
    segredoDoBot: () => "s",
    maquina: { disparar: async () => ({}) as never },
    passagem: {
      abrir: async () => ({}) as never,
      receber: async () => (opcoes.aceite === false ? { aceite: false, motivo: "secret_errado", estado: 401 } : { aceite: true }),
    },
    ...(opcoes.semRascunho
      ? {}
      : {
          rascunho: {
            async publicar(p) {
              publicados.push(p);
              if (opcoes.falhar) throw new Error("chatwoot em baixo");
              return "cw-5";
            },
            async decidir(tenantId, nota) {
              decididos.push([tenantId, nota]);
            },
          },
        }),
  });
  const post = (rota: string, corpo: unknown, cab: Record<string, string> = { [CABECALHO_INTERNO]: "certa" }) =>
    hono.request(rota, { method: "POST", headers: { "content-type": "application/json", ...cab }, body: JSON.stringify(corpo) });
  return { post, publicados, decididos };
}

test("o rascunho publica-se e devolve o external_id", async () => {
  const a = app();
  const r = await a.post("/internal/rascunho", CORPO);
  assert.equal(r.status, 200);
  assert.deepEqual(await r.json(), { external_id: "cw-5" });
  assert.deepEqual(a.publicados, [
    { tenantId: T, contactId: C, conversationId: V, draftId: DRAFT, texto: "Custa 1500 Kz.", pergunta: "Quanto custa?" },
  ]);
});

test("sem a credencial do AGR, 401; corpo mal formado, 400; nada se publica", async () => {
  const a = app();
  assert.equal((await a.post("/internal/rascunho", CORPO, {})).status, 401);
  assert.equal((await a.post("/internal/rascunho", CORPO, { [CABECALHO_INTERNO]: "errada" })).status, 401);
  for (const mau of [
    { ...CORPO, texto: "" },
    { ...CORPO, texto: "x".repeat(4_097) },
    { ...CORPO, draft_id: "nao-e-hex" },
    { ...CORPO, contact_id: "+244..." },
    { ...CORPO, pergunta: 3 },
  ]) {
    assert.equal((await a.post("/internal/rascunho", mau)).status, 400);
  }
  assert.equal(a.publicados.length, 0);
});

test("sem a pergunta, publica-se na mesma", async () => {
  const a = app();
  const { pergunta: _sem, ...corpo } = CORPO;
  assert.equal((await a.post("/internal/rascunho", corpo)).status, 200);
  assert.equal(a.publicados[0]?.pergunta, "");
});

test("o provedor em baixo, ou o concierge por ligar, dao 503 e o AGR degrada", async () => {
  assert.equal((await app({ falhar: true }).post("/internal/rascunho", CORPO)).status, 503);
  assert.equal((await app({ semRascunho: true }).post("/internal/rascunho", CORPO)).status, 503);
});

const NOTA = {
  event: "message_created",
  private: true,
  message_type: "outgoing",
  content: "/aprovar",
  id: 120,
  sender: { id: 3, type: "user" },
  conversation: { id: 5, custom_attributes: { [ATRIBUTO_DA_CONVERSA]: V } },
};

test("a nota do operador vai ao decidir so depois de o callback ser aceite", async () => {
  const a = app();
  assert.equal((await a.post(`/hnd/callback/${T}`, NOTA, {})).status, 200);
  assert.deepEqual(a.decididos, [[T, { externalId: "5", conversationId: V, conteudo: "/aprovar", mensagemId: 120 }]]);
  const recusado = app({ aceite: false });
  assert.equal((await recusado.post(`/hnd/callback/${T}`, NOTA, {})).status, 401);
  assert.equal(recusado.decididos.length, 0);
});

// ------------------------------------------------------------ decidirRascunho

/** `pendentes` do mais recente; `vistas` sao as mensagens da conversa 5 no provedor. */
function mundo(linhas: { contacto?: string; pendente?: string; pendentes?: string[]; vistas?: { id: number; content: string }[]; bdEmBaixo?: boolean }) {
  const notas: string[] = [];
  const consultas: [string, unknown[]][] = [];
  const pendentes = linhas.pendentes ?? (linhas.pendente ? [linhas.pendente] : []);
  const vistas = linhas.vistas ?? pendentes.map((d, i) => ({ id: 100 - i, content: `nota [rascunho ${d}]` }));
  const m = {
    bd: {
      async query(sql: string, valores: unknown[]) {
        consultas.push([sql, valores]);
        if (linhas.bdEmBaixo) throw new Error("base em baixo");
        if (sql === SQL_CONTACTO_DA_CONVERSA) return { rows: linhas.contacto ? [{ contact_id: linhas.contacto }] : [] };
        if (sql === SQL_RASCUNHOS_PENDENTES) return { rows: pendentes.map((draft_id) => ({ draft_id })) };
        return { rows: [] };
      },
    },
    handoff: { ensureAccount: async () => ({ accountId: 1, inboxId: 2, botId: 3, providerUserId: 4 }) },
    chatwoot: {
      async nota(_conta: unknown, conversa: string, texto: string) {
        notas.push(`${conversa}:${texto}`);
      },
      async mensagens(_conta: unknown, conversa: string) {
        return conversa === "5" ? vistas : [];
      },
    },
  };
  const com = (async (_t: string, f: (x: never) => Promise<unknown>) => f(m as never)) as never;
  return { notas, consultas, com };
}

const p = { agr: "http://agr", cofre: { get: async () => "x" }, log: undefined } as never;

test("o comando chega ao AGR com o rascunho pendente do thread, e o operador ve o desfecho", async () => {
  const w = mundo({ contacto: C, pendente: DRAFT });
  const pedidos: unknown[] = [];
  await decidirRascunho(T, { externalId: "5", conversationId: V, conteudo: "/editar tom Novo texto", mensagemId: 120 }, w.com, p, async (pedido) => {
    pedidos.push(pedido);
    return { desfecho: "decidido", numeroLivre: true };
  });
  assert.deepEqual(pedidos, [{ threadId: `${T}:${C}`, draftId: DRAFT, comando: { decisao: "editado", motivo: "tom", texto: "Novo texto" } }]);
  assert.deepEqual(w.notas, [`5:${RESPOSTAS_AO_OPERADOR.editado}\n${RESPOSTAS_AO_OPERADOR.numero_livre}`]);
});

test("uma nota que nao e comando nao faz nada; um comando por perceber responde-se", async () => {
  const w = mundo({ contacto: C, pendente: DRAFT });
  const nunca = async () => assert.fail("nao devia chamar o AGR");
  await decidirRascunho(T, { externalId: "5", conversationId: V, conteudo: "vou ver isto", mensagemId: 120 }, w.com, p, nunca);
  assert.equal(w.notas.length, 0);
  await decidirRascunho(T, { externalId: "5", conversationId: V, conteudo: "/rejeitar", mensagemId: 120 }, w.com, p, nunca);
  assert.deepEqual(w.notas, [`5:${RESPOSTAS_AO_OPERADOR.invalido}`]);
});

test("sem rascunho pendente, repetido ou AGR em baixo, o operador sabe", async () => {
  const sem = mundo({ contacto: C });
  await decidirRascunho(T, { externalId: "5", conversationId: V, conteudo: "/aprovar", mensagemId: 120 }, sem.com, p, async () => assert.fail("nao"));
  assert.deepEqual(sem.notas, [`5:${RESPOSTAS_AO_OPERADOR.sem_pendente}`]);

  const rep = mundo({ contacto: C, pendente: DRAFT });
  await decidirRascunho(T, { externalId: "5", conversationId: V, conteudo: "/aprovar", mensagemId: 120 }, rep.com, p, async () => ({ desfecho: "repetido", numeroLivre: false }));
  assert.deepEqual(rep.notas, [`5:${RESPOSTAS_AO_OPERADOR.repetido}`]);

  const baixo = mundo({ contacto: C, pendente: DRAFT });
  await decidirRascunho(T, { externalId: "5", conversationId: V, conteudo: "/aprovar", mensagemId: 120 }, baixo.com, p, async () => {
    throw new Error("503");
  });
  assert.deepEqual(baixo.notas, [`5:${RESPOSTAS_AO_OPERADOR.falhou}`]);
});

// Revisao adversarial: o comando so decide um rascunho que o operador viu nesta conversa, antes dele.
const OUTRO = "c".repeat(64);
const APROVAR = { externalId: "5", conversationId: V, conteudo: "/aprovar", mensagemId: 120 };

test("um rascunho mais recente sem nota nesta conversa nao e o decidido: e o que o operador viu", async () => {
  const w = mundo({ contacto: C, pendentes: [OUTRO, DRAFT], vistas: [{ id: 90, content: `x [rascunho ${DRAFT}]` }] });
  const pedidos: { draftId: string }[] = [];
  await decidirRascunho(T, APROVAR, w.com, p, async (pedido) => {
    pedidos.push(pedido);
    return { desfecho: "decidido", numeroLivre: false };
  });
  assert.deepEqual(pedidos.map((x) => x.draftId), [DRAFT]);
});

test("uma nota publicada depois do comando (o reenvio do webhook) nao se decide com ele", async () => {
  const w = mundo({ contacto: C, pendentes: [OUTRO], vistas: [{ id: 130, content: `x [rascunho ${OUTRO}]` }] });
  await decidirRascunho(T, APROVAR, w.com, p, async () => assert.fail("nao devia chamar o AGR"));
  assert.deepEqual(w.notas, [`5:${RESPOSTAS_AO_OPERADOR.sem_pendente}`]);
});

test("a nota de outra conversa nao conta (o atributo vem de fora)", async () => {
  const w = mundo({ contacto: C, pendentes: [DRAFT] });
  await decidirRascunho(T, { ...APROVAR, externalId: "6" }, w.com, p, async () => assert.fail("nao devia chamar o AGR"));
  assert.deepEqual(w.notas, [`6:${RESPOSTAS_AO_OPERADOR.sem_pendente}`]);
});

test("a base em baixo responde falhou ao operador e nao rebenta o callback", async () => {
  const w = mundo({ contacto: C, pendente: DRAFT, bdEmBaixo: true });
  await decidirRascunho(T, APROVAR, w.com, p, async () => assert.fail("nao devia chamar o AGR"));
  assert.deepEqual(w.notas, [`5:${RESPOSTAS_AO_OPERADOR.falhou}`]);
});
