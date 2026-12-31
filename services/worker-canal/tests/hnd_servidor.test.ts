/**
 * O processo do anfitrião do HND (KAM-333, critério 9): uma ligação por
 * pedido, devolvida mesmo quando o pedido falha, e o tecto de uma abertura no
 * Chatwoot abaixo do `TIMEOUT_DO_HND_S` do AGR.
 *
 * O tecto do AGR lê-se do `servico.py` e não de uma constante daqui: o oráculo
 * fica fora do alvo. E mede-se pela ligação, não pela constante — um Chatwoot
 * que nunca responde tem de devolver a passagem `degraded` antes desse tecto.
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { afterEach, test } from "node:test";

import { MetricasDoHnd, TENTATIVAS_DA_PASSAGEM } from "@kamba/core-ts/hnd";
import { CanalSemCredencialError } from "@kamba/core-ts/resposta";
import { SecretAusenteError } from "@kamba/core-ts/secrets";
import type pg from "pg";

import {
  ESPERA_POR_CHAMADA_MS,
  ESPERA_POR_LIGACAO_MS,
  MSG_DEGRADADO,
  MSG_HUMANO_A_CAMINHO,
  LIGUE_PARA_O_111,
  MSG_PERIGO_SEM_COLEGA,
  avisoDaDegradacao,
  type Portas,
  METRICAS_DO_HND,
  mensagemDaPassagem,
  montagem,
} from "../src/hnd_servidor.ts";
import { TEXTOS_POR_CONFIGURAR } from "../src/por_configurar.ts";

const T = "11111111-1111-4111-8111-111111111111";
const V = "33333333-3333-4333-8333-333333333333";
const PEDIDO = {
  tenantId: T,
  contactId: "22222222-2222-4222-8222-222222222222",
  conversationId: V,
  handoffId: "44444444-4444-4444-8444-444444444444",
  motivo: "m",
  resumo: "r",
};

/** O `TIMEOUT_DO_HND_S` do AGR, lido do código dele. */
function tectoDoAgrMs(): number {
  const fonte = readFileSync(new URL("../../agr/src/kamba_agr/handoff/servico.py", import.meta.url), "utf8");
  const m = /^TIMEOUT_DO_HND_S: Final = ([\d.]+)$/m.exec(fonte);
  assert.ok(m, "TIMEOUT_DO_HND_S nao encontrado no servico.py do AGR");
  return Number(m[1]) * 1000;
}

/** Uma ligação que responde ao `openHandoff` com uma linha nova e uma conta. */
function ligacao(falhar = false) {
  const estado = { libertada: 0, sql: [] as string[] };
  const cliente = {
    async query(texto: string) {
      estado.sql.push(texto);
      if (falhar && !/^(BEGIN|ROLLBACK)$/.test(texto.trim())) throw new Error("base em baixo");
      if (texto.includes("INSERT INTO platform.handoffs")) return { rows: [{ handoff_id: PEDIDO.handoffId, status: "waiting" }] };
      if (texto.includes("FROM platform.handoff_accounts")) {
        return {
          rows: [
            {
              tenant_id: T,
              provedor: "chatwoot",
              account_id: "1",
              inbox_id: "2",
              bot_id: "3",
              provider_user_id: "4",
              token_ref: `chatwoot_bot_token/${T}`,
              user_token_ref: `chatwoot_user_token/${T}`,
            },
          ],
        };
      }
      return { rows: [] };
    },
    release() {
      estado.libertada += 1;
    },
  };
  return { cliente: cliente as unknown as pg.PoolClient, estado };
}

function portas() {
  const enfileirados: string[] = [];
  const p: Portas = {
    cofre: { get: async () => "valor-do-cofre" },
    chatwoot: "http://chatwoot.invalid",
    agr: "http://agr.invalid",
    saida: (t) => `http://hnd.invalid/hnd/callback/${t}`,
    fila: {
      enfileirar: async (id: string) => {
        enfileirados.push(id);
        return true;
      },
      pendentes: async () => enfileirados.length,
      fechar: async () => {},
    } as unknown as Portas["fila"],
    metricas: new MetricasDoHnd(),
  };
  return { p, enfileirados };
}

const fetchOriginal = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = fetchOriginal;
});

test("as tres chamadas de uma abertura cabem no tecto do AGR", () => {
  assert.ok(3 * ESPERA_POR_CHAMADA_MS + ESPERA_POR_LIGACAO_MS < tectoDoAgrMs());
});

test("um Chatwoot que nao responde degrada a passagem antes do tecto do AGR", async () => {
  // Um `fetch` que só termina quando o cliente o corta.
  globalThis.fetch = ((_url: unknown, init?: RequestInit) =>
    new Promise((_ok, falhar) => {
      init?.signal?.addEventListener("abort", () => falhar(new DOMException("cortado", "AbortError")));
    })) as typeof fetch;
  const { cliente, estado } = ligacao();
  const { p: base, enfileirados } = portas();
  // Numa passagem degradada a mensagem «humano a caminho» nao sai (criterio 5).
  const p: Portas = { ...base, enviar: async () => assert.fail("a passagem degradada nao envia") };
  const inicio = performance.now();
  const r = await montagem({ connect: async () => cliente }, p).passagem.abrir(PEDIDO);
  const decorrido = performance.now() - inicio;

  assert.equal(r.aberto.estado, "degraded");
  assert.equal(r.modo, null);
  assert.deepEqual(enfileirados, [`abertura:${PEDIDO.handoffId}`]);
  assert.ok(decorrido < tectoDoAgrMs(), `${decorrido} ms`);
  assert.ok(decorrido >= ESPERA_POR_CHAMADA_MS - 50, `${decorrido} ms: o tecto nao chegou ao cliente`);
  assert.equal(estado.libertada, 1);
});

// KAM-333, criterio 9: o turno do AGR segura o advisory lock da conversa enquanto espera por
// esta resposta, e o `handoff_pedido` toma o mesmo lock. A resposta nao pode esperar por ele
// (em staging, a 2026-12-11, esperava ate o AGR desistir aos 10 s e dar a passagem por degradada).
test("a passagem aceite responde sem esperar pela tranca da conversa", async () => {
  globalThis.fetch = (async () =>
    new Response(JSON.stringify({ id: 5, source_id: "s-5", contact_inboxes: [{ source_id: "s-5" }], payload: { contact: { id: 5, contact_inboxes: [{ source_id: "s-5" }] } } }), {
      status: 200,
      headers: { "content-type": "application/json" },
    })) as typeof fetch;
  const { cliente, estado } = ligacao();
  let pedidaATranca!: () => void;
  const tranca = new Promise<void>((r) => (pedidaATranca = r));
  const original = cliente.query.bind(cliente);
  (cliente as unknown as { query: (t: string) => Promise<unknown> }).query = (texto: string) => {
    if (texto.includes("SELECT contact_id::text")) return Promise.resolve({ rows: [{ contact_id: PEDIDO.contactId }] });
    if (texto.includes("pg_advisory_xact_lock")) {
      pedidaATranca();
      return new Promise(() => {}); // o turno do AGR nunca a larga, neste ensaio
    }
    return original(texto);
  };
  const { p: base } = portas();
  const p: Portas = { ...base, enviar: async () => assert.fail("a mensagem sai depois da transicao") };
  const pool = { connect: async () => cliente };
  const r = await montagem(pool, p).passagem.abrir(PEDIDO);

  assert.equal(r.aberto.estado, "waiting");
  assert.equal(r.modo, null);
  await tranca; // e a transicao ficou a espera da tranca, depois da resposta
});

test("cada pedido tira a sua ligacao e devolve-a, mesmo a falhar", async () => {
  const ligacoes = [ligacao(true), ligacao(true)];
  let tiradas = 0;
  const pool = { connect: async () => ligacoes[tiradas++]!.cliente };
  const { p } = portas();
  // Com a fila tambem em baixo, a passagem falha como o resto.
  const m = montagem(pool, { ...p, fila: { ...p.fila, enfileirar: async () => { throw new Error("fila em baixo"); } } });
  const alvo = { tenantId: T, conversationId: V };
  const r = await Promise.allSettled([m.maquina.disparar(alvo, "handoff_pedido"), m.passagem.abrir(PEDIDO)]);

  assert.deepEqual(
    r.map((x) => x.status),
    ["rejected", "rejected"],
  );
  assert.equal(tiradas, 2);
  assert.deepEqual(
    ligacoes.map((l) => l.estado.libertada),
    [1, 1],
  );
});

// KAM-333, criterio 5 (decisao de 2026-12-10, opcao A): a mensagem sai do HND, fora do guarda.
// KAM-579, visto em staging a 2026-12-29: um segundo sem ligacao livre, e o pedido do cliente desaparecia.
test("**sem ligacao livre, o pedido de uma pessoa fica na fila com a hora dele** (KAM-579)", async () => {
  const jobs: { id: string; carga: Record<string, unknown>; opcoes: unknown }[] = [];
  const registo: unknown[] = [];
  const { p: base } = portas();
  const p = {
    ...base,
    fila: { ...base.fila, enfileirar: async (id: string, carga: Record<string, unknown>, opcoes: unknown) => jobs.push({ id, carga, opcoes }) > 0 },
    log: { warn: (c: unknown) => registo.push(c), error: (c: unknown) => registo.push(c) },
  } as unknown as Portas;
  const pool = {
    connect: async (): Promise<never> => {
      throw new Error("timeout exceeded when trying to connect");
    },
  };
  const antes = Date.now();
  const r = await montagem(pool, p).passagem.abrir({ ...PEDIDO, mensagem: "o texto ao cliente", eventId: "e-1" });

  assert.deepEqual(r, { aberto: { externalId: "", repetido: false, estado: "degraded" }, modo: null });
  assert.equal(jobs.length, 1);
  const { id, carga, opcoes } = jobs[0]!;
  const { pedido_em, ...resto } = carga;
  assert.equal(id, `por_registar:${PEDIDO.handoffId}`);
  assert.ok(Date.parse(String(pedido_em)) >= antes && Date.parse(String(pedido_em)) <= Date.now());
  // Sem o texto ao cliente, que nunca vai na carga da fila (KAM-476).
  assert.deepEqual(resto, {
    tenant_id: T,
    contact_id: PEDIDO.contactId,
    conversation_id: V,
    handoff_id: PEDIDO.handoffId,
    motivo: "m",
    resumo: "r",
  });
  assert.deepEqual(opcoes, { tentativas: TENTATIVAS_DA_PASSAGEM });
  assert.deepEqual(registo, [{ outcome: "passagem_por_registar", tenant_id: T, error_code: "sem_ligacao_a_base" }]);
});

test("**com a base e a fila em baixo o erro sobe, e o registo diz que se perdeu** (KAM-579)", async () => {
  const erros: unknown[] = [];
  const { p: base } = portas();
  const sobe = async (): Promise<never> => {
    throw new Error("fila em baixo");
  };
  const p = {
    ...base,
    fila: { ...base.fila, enfileirar: sobe },
    log: { warn: () => {}, error: (c: unknown) => erros.push(c) },
  } as unknown as Portas;
  const pool = {
    connect: async (): Promise<never> => {
      throw new Error("timeout exceeded when trying to connect");
    },
  };
  await assert.rejects(montagem(pool, p).passagem.abrir(PEDIDO), /timeout exceeded/);
  assert.deepEqual(erros, [{ outcome: "passagem_perdida", tenant_id: T }]);
});

test("a mensagem da passagem sai sem doBot, com a chave da passagem e o canal da conversa", async () => {
  const pedidos: Record<string, unknown>[] = [];
  const bd = {
    query: async <R,>(_t: string, v?: readonly unknown[]) => {
      assert.deepEqual(v, [T, V]);
      return { rows: [{ channel_id: "c-1", phone_number_id: "p-1" }] as unknown as readonly R[] };
    },
  };
  const saiu = await mensagemDaPassagem(PEDIDO, bd, async (pedido) => {
    pedidos.push(pedido as unknown as Record<string, unknown>);
    return { ok: true, id: "o-1", wamid: "w-1", repetido: false } as never;
  });
  assert.equal(saiu, true);
  assert.equal(pedidos.length, 1);
  assert.equal(pedidos[0]?.doBot, false);
  assert.equal(pedidos[0]?.idempotencyKey, `hnd:${PEDIDO.handoffId}:msg`);
  assert.equal(pedidos[0]?.channelId, "c-1");
  assert.equal(pedidos[0]?.phoneNumberId, "p-1");
  assert.deepEqual(pedidos[0]?.corpo, { tipo: "texto", texto: MSG_HUMANO_A_CAMINHO });
});

test("sem conversa, a mensagem da passagem nao se envia", async () => {
  const bd = { query: async <R,>() => ({ rows: [] as readonly R[] }) };
  const saiu = await mensagemDaPassagem(PEDIDO, bd, async () => assert.fail("nao devia enviar"));
  assert.equal(saiu, false);
});

test("o texto que o AGR compos (com a apresentacao) e o que sai", async () => {
  let texto = "";
  const bd = { query: async <R,>() => ({ rows: [{ channel_id: "c", phone_number_id: "p" }] as unknown as readonly R[] }) };
  await mensagemDaPassagem({ ...PEDIDO, mensagem: "Sou o assistente.\nVou passar." }, bd, async (pedido) => {
    texto = pedido.corpo.tipo === "texto" ? pedido.corpo.texto : "";
    return { ok: true } as never;
  });
  assert.equal(texto, "Sou o assistente.\nVou passar.");
});

test("o aviso da degradacao sai como nao-bot, ao contacto da conversa, com o texto do AGR (KAM-333)", async () => {
  const pedidos: Record<string, unknown>[] = [];
  const bd = {
    query: async <R,>() => ({
      rows: [{ channel_id: "c-1", phone_number_id: "p-1", contact_id: PEDIDO.contactId }] as unknown as readonly R[],
    }),
  };
  const saiu = await avisoDaDegradacao({ tenantId: T, conversationId: V }, bd, async (pedido) => {
    pedidos.push(pedido as unknown as Record<string, unknown>);
    return { ok: true, id: "o-1", wamid: "w-1", repetido: false } as never;
  }, () => 7);
  assert.equal(saiu, true);
  assert.equal(pedidos.length, 1);
  assert.equal(pedidos[0]?.doBot, false, "em `pausada` o guarda calava o do bot");
  assert.equal(pedidos[0]?.contactId, PEDIDO.contactId);
  assert.equal(pedidos[0]?.idempotencyKey, `hnd:degradado:${V}:7`);
  // KAM-333, decisão 2A: com os dois botões de saída da pausa.
  assert.deepEqual(pedidos[0]?.corpo, {
    tipo: "botoes",
    texto: MSG_DEGRADADO,
    botoes: [
      { id: "continuar", titulo: "Continuar" },
      { id: "falar_com_a_loja", titulo: "Falar com a loja" },
    ],
  });
  // O texto e o do AGR, que deixou de chegar ao cliente: as duas copias nao divergem.
  const agr = readFileSync(new URL("../../agr/src/kamba_agr/verticais/vendedor/textos.py", import.meta.url), "utf8");
  const m = /^MSG_DEGRADADO: Final = \(\n((?:\s+"[^"]*"\n)+)\)/m.exec(agr);
  assert.ok(m, "MSG_DEGRADADO nao encontrado no textos.py do AGR");
  assert.equal([...(m[1] ?? "").matchAll(/"([^"]*)"/g)].map((x) => x[1]).join(""), MSG_DEGRADADO);
});

test("a quem pode estar em perigo, o aviso diz para onde ligar, com ou sem o atendimento configurado (KAM-607)", async () => {
  const bd = {
    query: async <R,>() => ({
      rows: [{ channel_id: "c-1", phone_number_id: "p-1", contact_id: PEDIDO.contactId }] as unknown as readonly R[],
    }),
  };
  for (const porConfigurar of [false, true]) {
    const textos: unknown[] = [];
    await avisoDaDegradacao({ tenantId: T, conversationId: V }, bd, async (pedido) => {
      textos.push((pedido.corpo as { texto?: string }).texto);
      return { ok: true, id: "o-1", wamid: "w-1", repetido: false } as never;
    }, () => 7, porConfigurar, true);
    assert.deepEqual(textos, [MSG_PERIGO_SEM_COLEGA]);
  }
  const agr = readFileSync(new URL("../../agr/src/kamba_agr/verticais/vendedor/textos.py", import.meta.url), "utf8");
  const m = /^MSG_PERIGO_SEM_COLEGA: Final = \(\n((?:\s+"[^"]*"\n)+)\)/m.exec(agr);
  assert.equal([...(m?.[1] ?? "").matchAll(/"([^"]*)"/g)].map((x) => x[1]).join(""), MSG_PERIGO_SEM_COLEGA);
  // O motivo da pausa e que escolhe o texto, e a fila guarda-o se a rede falhar.
  const r = await comAMensagemAFalhar(new Error("rede"), false, "handoff_degradado_perigo");
  assert.equal(r.jobs[0]?.carga["texto"], MSG_PERIGO_SEM_COLEGA);
});

test("sem conversa, o aviso da degradacao nao se envia (KAM-333)", async () => {
  const bd = { query: async <R,>() => ({ rows: [] as readonly R[] }) };
  assert.equal(await avisoDaDegradacao({ tenantId: T, conversationId: V }, bd, async () => assert.fail("nao devia enviar")), false);
});

// KAM-487: em staging, a 2026-12-25, a mensagem levantou uma vez e o cliente ficou sem nada.
async function comAMensagemAFalhar(erro: Error, filaEmBaixo = false, motivo = "handoff_degradado", depois?: unknown) {
  const { cliente } = ligacao();
  const original = cliente.query.bind(cliente) as (t: string) => Promise<unknown>;
  (cliente as unknown as { query: (t: string) => Promise<unknown> }).query = (t: string) =>
    t.includes("tc.phone_number_id")
      ? Promise.resolve({ rows: [{ channel_id: "c-1", phone_number_id: "p-1", contact_id: PEDIDO.contactId }] })
      : original(t);
  const { p: base } = portas();
  const jobs: { id: string; carga: Record<string, unknown> }[] = [];
  const linhas: { outcome: string; error_code?: string }[] = [];
  const chaves: string[] = [];
  const anotar = (c: never) => linhas.push(c);
  const p: Portas = {
    ...base,
    fila: {
      enfileirar: async (id: string, carga: Record<string, unknown>) => {
        if (filaEmBaixo) throw new Error("redis");
        jobs.push({ id, carga });
        return true;
      },
    } as unknown as Portas["fila"],
    log: { info: anotar, warn: anotar, error: anotar } as never,
    enviar: async (pedido) => {
      chaves.push(pedido.idempotencyKey);
      // `depois`: o que a segunda tentativa recebe, em vez de levantar outra vez.
      if (depois !== undefined && chaves.length > 1) return depois as never;
      throw erro;
    },
  };
  const m = montagem({ connect: async () => cliente }, p);
  await m.avisarPausa!({ tenantId: T, conversationId: V, motivo } as never);
  return { jobs, linhas, chaves };
}

test("um aviso que levanta fica na fila com a chave da primeira tentativa, os botoes e a classe do erro (KAM-487)", async () => {
  METRICAS_DO_HND.repor();
  const r = await comAMensagemAFalhar(new Error("timeout exceeded when trying to connect"));
  assert.deepEqual(METRICAS_DO_HND.ler(), {}, "na fila ainda nao se perdeu");
  assert.equal(r.chaves.length, 1);
  assert.equal(r.jobs.length, 1);
  assert.equal(r.jobs[0]?.id, `mensagem:${r.chaves[0]}`);
  const { desde, ...carga } = r.jobs[0]!.carga;
  assert.ok(!Number.isNaN(Date.parse(String(desde))));
  assert.deepEqual(carga, {
    tenant_id: T,
    conversation_id: V,
    texto: MSG_DEGRADADO,
    chave: r.chaves[0],
    botoes: ["continuar", "falar_com_a_loja"],
    handoff_id: null,
  });
  assert.deepEqual(r.linhas.map((l) => [l.outcome, l.error_code]), [["aviso_da_degradacao_falhou", "sem_ligacao_a_base"]]);
});

test("com a fila em baixo tenta outra vez aqui, com a mesma chave, e a falha fica como erro (KAM-487)", async () => {
  METRICAS_DO_HND.repor();
  const r = await comAMensagemAFalhar(new Error("rede"), true);
  assert.deepEqual(METRICAS_DO_HND.ler(), { "hnd_mensagem_perdida_total:esgotada": 1 });
  assert.equal(r.chaves.length, 2);
  assert.equal(new Set(r.chaves).size, 1);
  assert.deepEqual(r.linhas.map((l) => l.outcome), [
    "aviso_da_degradacao_falhou",
    "mensagem_sem_fila",
    "aviso_da_degradacao_falhou",
    "mensagem_esgotada",
  ]);
});

test("a segunda tentativa sem prova de envio, ou recusada pelo tecto de debito, conta (KAM-488)", async () => {
  for (const [depois, motivo] of [
    [{ ok: true, id: "o", wamid: null, repetido: true }, "por_confirmar"],
    [{ ok: false, motivo: "RATE_LIMITED", codigo: null }, "recusada"],
  ] as const) {
    METRICAS_DO_HND.repor();
    await comAMensagemAFalhar(new Error("rede"), true, "handoff_degradado", depois);
    assert.deepEqual(METRICAS_DO_HND.ler(), { [`hnd_mensagem_perdida_total:${motivo}`]: 1 });
  }
  METRICAS_DO_HND.repor();
  await comAMensagemAFalhar(new Error("rede"), true, "handoff_degradado", { ok: false, motivo: "WINDOW_CLOSED", codigo: null });
  assert.deepEqual(METRICAS_DO_HND.ler(), {});
});

test("um canal sem credencial nao se repete (KAM-487)", async () => {
  METRICAS_DO_HND.repor();
  const r = await comAMensagemAFalhar(new CanalSemCredencialError("sem_segredo"));
  assert.deepEqual(METRICAS_DO_HND.ler(), { "hnd_mensagem_perdida_total:sem_credencial": 1 });
  assert.equal(r.chaves.length, 1);
  assert.deepEqual(r.jobs, []);
});

test("o «humano a caminho» que levanta fica na fila com a passagem e o texto do AGR (KAM-487)", { timeout: 5_000 }, async () => {
  globalThis.fetch = (async () =>
    new Response(JSON.stringify({ id: 5, source_id: "s-5", contact_inboxes: [{ source_id: "s-5" }], payload: { contact: { id: 5, contact_inboxes: [{ source_id: "s-5" }] } } }), {
      status: 200,
      headers: { "content-type": "application/json" },
    })) as typeof fetch;
  const { cliente } = ligacao();
  const { p: base } = portas();
  let chegou!: (v: readonly [string, Record<string, unknown>]) => void;
  const mensagem = new Promise<readonly [string, Record<string, unknown>]>((r) => (chegou = r));
  const p: Portas = {
    ...base,
    fila: {
      enfileirar: async (id: string, carga: Record<string, unknown>) => {
        if (id.startsWith("mensagem:")) chegou([id, carga]);
        return true;
      },
    } as unknown as Portas["fila"],
    enviar: async () => Promise.reject(new Error("rede")),
  };
  const original = cliente.query.bind(cliente) as (t: string) => Promise<unknown>;
  (cliente as unknown as { query: (t: string) => Promise<unknown> }).query = (t: string) =>
    t.includes("tc.phone_number_id") ? Promise.resolve({ rows: [{ channel_id: "c-1", phone_number_id: "p-1" }] }) : original(t);
  const r = await montagem({ connect: async () => cliente }, p).passagem.abrir({ ...PEDIDO, mensagem: "Vou passar." } as typeof PEDIDO);
  assert.equal(r.aberto.estado, "waiting");
  const [id, carga] = await mensagem;
  assert.equal(id, `mensagem:hnd:${PEDIDO.handoffId}:msg`);
  assert.equal(carga.handoff_id, PEDIDO.handoffId);
  assert.equal(carga.texto, "Vou passar.");
});

// KAM-607: em staging, com o Chatwoot lento, o 111 só chegou 99 s depois de a conversa parar.
for (const caso of ["Chatwoot parado", "passagem aceite", "o 111 falhou"] as const) {
  test(`quem está em perigo lê o 111 antes da passagem: ${caso} (KAM-607)`, { timeout: 5_000 }, async () => {
    const PERIGO = `${LIGUE_PARA_O_111} Vou também passar a conversa a um colega da loja, que lhe responde aqui.`;
    const parado = caso === "Chatwoot parado";
    globalThis.fetch = (async () =>
      parado
        ? new Promise<Response>(() => undefined)
        : new Response(JSON.stringify({ id: 5, source_id: "s-5", contact_inboxes: [{ source_id: "s-5" }], payload: { contact: { id: 5, contact_inboxes: [{ source_id: "s-5" }] } } }), {
            status: 200,
            headers: { "content-type": "application/json" },
          })) as typeof fetch;
    const connect = async () => {
      const { cliente } = ligacao(); // uma por pedido, como o *pool*: a passagem e o 111 correm ao mesmo tempo
      const original = cliente.query.bind(cliente) as (t: string) => Promise<unknown>;
      (cliente as unknown as { query: (t: string) => Promise<unknown> }).query = (t: string) =>
        t.includes("tc.phone_number_id")
          ? Promise.resolve({ rows: [{ channel_id: "c-1", phone_number_id: "p-1", contact_id: PEDIDO.contactId }] })
          : original(t);
      return cliente;
    };
    const saidas: [string, string][] = [];
    let acabou!: () => void;
    const fim = new Promise<void>((r) => (acabou = r));
    const p: Portas = {
      ...portas().p,
      enviar: async (pedido) => {
        saidas.push([pedido.idempotencyKey, (pedido.corpo as { texto: string }).texto]);
        if (parado || pedido.idempotencyKey.endsWith(":msg")) acabou();
        if (caso === "o 111 falhou" && pedido.idempotencyKey.endsWith(":111")) throw new Error("rede");
        return { ok: true, id: "o", wamid: "w", repetido: false } as never;
      },
    };
    const aberta = montagem({ connect }, p).passagem.abrir({ ...PEDIDO, motivo: "perigo", mensagem: PERIGO } as typeof PEDIDO);
    if (!parado) assert.equal((await aberta).aberto.estado, "waiting");
    await fim;
    const o111: [string, string] = [`hnd:${PEDIDO.handoffId}:111`, LIGUE_PARA_O_111];
    const passagem = `hnd:${PEDIDO.handoffId}:msg`;
    assert.deepEqual(saidas, parado ? [o111] : [o111, [passagem, caso === "o 111 falhou" ? PERIGO : "Vou passar a conversa a um colega da loja, que lhe responde aqui."]]);
    // O texto de onde se tira o 111 é o do AGR: se ele mudar, o cliente lia-o duas vezes.
    const agr = readFileSync(new URL("../../agr/src/kamba_agr/verticais/vendedor/textos.py", import.meta.url), "utf8");
    const m = /^MSG_PERIGO: Final = \(\n((?:\s+"[^"]*"\n)+)\)/m.exec(agr);
    assert.equal([...(m?.[1] ?? "").matchAll(/"([^"]*)"/g)].map((x) => x[1]).join(""), PERIGO);
  });
}

for (const [porque, erro, vezes] of [
  ["o prazo da tranca, à primeira", Object.assign(new Error("lock timeout"), { code: "55P03" }), 1],
  ["outro erro, à segunda", new Error("a base caiu"), 2],
] as const) {
  test(`o modo que nao mudou fica na fila, e o cliente le a mensagem na mesma: ${porque} (KAM-466)`, { timeout: 5_000 }, async () => {
    globalThis.fetch = (async () =>
      new Response(JSON.stringify({ id: 5, source_id: "s-5", contact_inboxes: [{ source_id: "s-5" }], payload: { contact: { id: 5, contact_inboxes: [{ source_id: "s-5" }] } } }), {
        status: 200,
        headers: { "content-type": "application/json" },
      })) as typeof fetch;
    const { cliente } = ligacao();
    const original = cliente.query.bind(cliente) as (t: string) => Promise<unknown>;
    let trancas = 0;
    const prazos: unknown[] = [];
    (cliente as unknown as { query: (t: string, v?: unknown[]) => Promise<unknown> }).query = (t, v) => {
      if (t.includes("tc.phone_number_id")) return Promise.resolve({ rows: [{ channel_id: "c-1", phone_number_id: "p-1" }] });
      if (t.includes("SELECT contact_id::text")) return Promise.resolve({ rows: [{ contact_id: PEDIDO.contactId }] });
      if (t.includes("set_config('lock_timeout'")) prazos.push(v?.[0]);
      if (t.includes("pg_advisory_xact_lock")) {
        trancas += 1;
        return Promise.reject(erro);
      }
      return original(t);
    };
    const { p: base } = portas();
    const jobs: [string, unknown][] = [];
    let saiu!: () => void;
    const mensagem = new Promise<void>((r) => (saiu = r));
    const p: Portas = {
      ...base,
      fila: {
        enfileirar: async (id: string, carga: unknown) => {
          if (id.startsWith("modo:")) jobs.push([id, carga]);
          return true;
        },
      } as unknown as Portas["fila"],
      enviar: async () => {
        saiu();
        return { ok: true, wamid: "w", repetido: false } as never;
      },
    };
    await montagem({ connect: async () => cliente }, p).passagem.abrir(PEDIDO);
    await mensagem;
    assert.deepEqual(jobs, [[`modo:${PEDIDO.handoffId}`, { tenant_id: T, conversation_id: V, handoff_id: PEDIDO.handoffId }]]);
    assert.equal(trancas, vezes);
    assert.equal(prazos[0], "90000", "o prazo da conversa, e nao o das outras trancas");
  });
}

test("a pausa por abuso leva a mesma chave na fila e na primeira tentativa (KAM-487)", async () => {
  const r = await comAMensagemAFalhar(new Error("rede"), false, "abuso");
  assert.match(r.chaves[0] ?? "", /^hnd:abuso:/);
  assert.deepEqual(r.jobs.map((j) => j.carga.chave), r.chaves);
});

test("a paragem espera pela mensagem que esta a meio, e so ate ao tecto (KAM-487)", async () => {
  const { cliente } = ligacao();
  const original = cliente.query.bind(cliente) as (t: string) => Promise<unknown>;
  (cliente as unknown as { query: (t: string) => Promise<unknown> }).query = (t: string) =>
    t.includes("tc.phone_number_id") ? Promise.resolve({ rows: [{ channel_id: "c", phone_number_id: "p", contact_id: "k" }] }) : original(t);
  let largar!: () => void;
  let saiu = false;
  const espera = new Promise<void>((r) => (largar = r));
  const m = montagem({ connect: async () => cliente }, {
    ...portas().p,
    enviar: async () => {
      await espera;
      saiu = true;
      return { ok: true } as never;
    },
  });
  void m.avisarPausa!({ tenantId: T, conversationId: V, motivo: "abuso" } as never);
  const vivo = setTimeout(() => {}, 5_000);
  await m.acabar(20);
  assert.equal(saiu, false);
  setTimeout(largar, 20);
  await m.acabar(4_000);
  clearTimeout(vivo);
  assert.equal(saiu, true);
});

// ------------------------------------------------------------------ KAM-447

for (const falta of ["chatwoot_bot_token", "chatwoot_user_token", "chatwoot_bot_secret"]) {
  test(`sem o ${falta} no cofre a passagem fica degradada, sem falar com o Chatwoot, e o aviso nao promete a loja (KAM-447)`, async () => {
    globalThis.fetch = (async () => assert.fail("nao ha com que falar com o Chatwoot")) as typeof fetch;
    const { cliente, estado } = ligacao();
    const original = cliente.query.bind(cliente) as (t: string) => Promise<unknown>;
    (cliente as unknown as { query: (t: string) => Promise<unknown> }).query = (t: string) =>
      t.includes("tc.phone_number_id")
        ? Promise.resolve({ rows: [{ channel_id: "c-1", phone_number_id: "p-1", contact_id: PEDIDO.contactId }] })
        : original(t);
    const { p: base, enfileirados } = portas();
    const corpos: unknown[] = [];
    const p: Portas = {
      ...base,
      cofre: {
        get: async (ref) => {
          if (ref === `${falta}/${T}`) throw new SecretAusenteError(ref, "ensaio");
          return "valor-do-cofre";
        },
      },
      enviar: async (pedido) => {
        corpos.push(pedido.corpo);
        return { ok: true, id: "o-1", wamid: "w-1", repetido: false } as never;
      },
    };
    const m = montagem({ connect: async () => cliente }, p);
    const { aberto } = await m.passagem.abrir(PEDIDO);
    assert.equal(aberto.estado, "degraded");
    assert.equal(aberto.porConfigurar, true);
    assert.deepEqual(enfileirados, [`abertura:por_configurar:${PEDIDO.handoffId}`]);
    assert.ok(estado.sql.some((s) => s.includes("conversation.handoff_blocked")), "o dono nao foi avisado");

    await m.avisarPausa!({ tenantId: T, conversationId: V, motivo: "handoff_degradado" });
    assert.deepEqual(corpos, [
      { tipo: "botoes", texto: TEXTOS_POR_CONFIGURAR.aoCliente, botoes: [{ id: "continuar", titulo: "Continuar" }] },
    ]);
  });
}
