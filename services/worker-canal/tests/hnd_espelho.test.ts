/**
 * O canal com o colega (KAM-343): o espelho do cliente no Chatwoot, a resposta do agente
 * ao cliente e a reabertura de uma passagem degradada.
 *
 * Cada ensaio falha na árvore sem a correcção: antes dela nenhum destes símbolos existia,
 * e a `EntregaDoCanal.dono` só contava.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import type { HumanEvent } from "@kamba/core-ts/hnd";
import type { Pedido, Resultado } from "@kamba/core-ts/outbound";
import { SQL_PAROU_DESDE, SQL_REPETICAO_DISPENSADA, SQL_TEXTO_VIGENTE } from "@kamba/core-ts/consentimento";

import { EntregaDoCanal, cargaDoEspelho } from "../src/entrada.ts";
import {
  MSG_ALTERNATIVAS,
  MSG_FIM_DO_ATENDIMENTO,
  MSG_HUMANO_A_CAMINHO,
  MSG_PAUSADA_POR_ABUSO,
  NOTA_DO_PARAR,
  SQL_MODO_DA_CONVERSA,
  SQL_PASSAGEM_EXISTE,
  avisoAoCliente,
  respostaDoAgente,
  tratarDoEspelho,
} from "../src/hnd_servidor.ts";

const T = "11111111-1111-4111-8111-111111111111";
const V = "33333333-3333-4333-8333-333333333333";
const C = "22222222-2222-4222-8222-222222222222";

const CONTEXTO = { tenant_id: T, channel_id: "canal" } as never;

function entrega(modo: "humano" | "dono" | "pausada", texto: string | null = "quero trocar") {
  return { contexto: CONTEXTO, conversationId: V, contactId: C, wamid: "wamid.A", modo, mensagem: { waType: texto === null ? "image" : "text", texto } };
}

test("o espelho so leva a mensagem de uma conversa em humano", () => {
  assert.equal(cargaDoEspelho(entrega("dono")), null);
  assert.equal(cargaDoEspelho(entrega("pausada")), null);
  const carga = cargaDoEspelho(entrega("humano"));
  assert.equal(carga?.conversation_id, V);
  assert.equal(carga?.texto, "quero trocar");
  // Um tipo sem texto vai com o tipo entre parênteses rectos.
  assert.equal(cargaDoEspelho(entrega("humano", null))?.texto, "[image]");
});

test("a entrega ao dono enfileira o espelho por wamid, e uma fila em baixo nao a faz falhar", async () => {
  const jobs: string[] = [];
  const avisos: unknown[] = [];
  const fila = {
    enfileirar: async (id: string) => {
      jobs.push(id);
      return true;
    },
    pendentes: async () => 0,
  };
  const dono = new EntregaDoCanal(async () => {}, undefined, { fila });
  await dono.dono(entrega("humano") as never);
  assert.deepEqual(jobs, ["espelho:wamid.A"]);

  const emBaixo = new EntregaDoCanal(async () => {}, undefined, {
    fila: { enfileirar: async () => Promise.reject(new Error("redis")), pendentes: async () => 0 },
    log: { warn: (c: unknown) => avisos.push(c) } as never,
  });
  await emBaixo.dono(entrega("humano") as never);
  assert.equal(avisos.length, 1);
});

/** Um `montar` falso: o que o `tratarDoEspelho` pede a cada volta. */
function montagemFalsa(
  modo: string | null,
  desfechoDoEspelho = "espelhada",
  expirada: { conversationId: string; estado: string } | null = { conversationId: V, estado: "timeout" },
) {
  const feito: string[] = [];
  const m = {
    handoff: {
      expirar: async () => {
        feito.push("expirar");
        return expirada;
      },
      espelharNaPassagem: async () => {
        feito.push("espelhar");
        return desfechoDoEspelho;
      },
      reabrir: async () => {
        feito.push("reabrir");
        return "cw-9";
      },
      prepararParaOAgente: async (_t: string, h: string) => {
        feito.push(`preparar:${h}`);
        return true;
      },
      close: async (_id: string, outcome: string) => {
        feito.push(`close:${outcome}`);
      },
    },
    maquina: {
      disparar: async (_a: unknown, gatilho: string) => {
        feito.push(gatilho);
        return { mudou: true, modo: "humano" };
      },
    },
    bd: {
      query: async (sql: string) => {
        if (sql.includes("c.mode")) return { rows: modo === null ? [] : [{ conversation_id: V, contact_id: C, mode: modo }] };
        if (sql.includes("tc.phone_number_id")) return { rows: [{ channel_id: "canal", phone_number_id: "pn", contact_id: C }] };
        return { rows: [] };
      },
    },
  };
  const com = (async (_t: string, f: (x: never) => Promise<unknown>) => f(m as never)) as never;
  return { feito, com };
}

function enviador() {
  const enviados: Pedido[] = [];
  const enviar = async (p: Pedido): Promise<Resultado> => {
    enviados.push(p);
    return { ok: true, wamid: "w", repetido: false } as Resultado;
  };
  return { enviados, enviar };
}

test("um espelho cuja passagem ainda nao tem conversa la levanta, para a fila voltar a tentar", async () => {
  const { com } = montagemFalsa("humano", "por_abrir");
  await assert.rejects(tratarDoEspelho("espelho/wamid.A", { tenant_id: T, conversation_id: V, wamid: "wamid.A" }, com, {}));
  const ok = montagemFalsa("humano");
  await tratarDoEspelho("espelho/wamid.A", { tenant_id: T, conversation_id: V, wamid: "wamid.A", texto: "x" }, ok.com, {});
  assert.deepEqual(ok.feito, ["espelhar"]);
});

test("**o job `aberta` prepara a conversa para o colega, e o `abertura` nao** (KAM-333)", async () => {
  // O id chega como o BullMQ o guarda, com `/` (`idDoBullmq`).
  const { feito, com } = montagemFalsa("humano");
  await tratarDoEspelho("aberta/h1", { tenant_id: T, handoff_id: "h1" }, com, {});
  assert.deepEqual(feito, ["preparar:h1"]);
  const outra = montagemFalsa("pausada");
  await tratarDoEspelho("abertura/h1", { tenant_id: T, handoff_id: "h1", chave_do_contacto: "k", resumo: "r" }, outra.com, {});
  assert.equal(outra.feito.includes("preparar:h1"), false);
});

test("**a reabertura de uma conversa pausada pe-la em humano e avisa o cliente**", async () => {
  const { feito, com } = montagemFalsa("pausada");
  const { enviados, enviar } = enviador();
  await tratarDoEspelho("abertura/h1", { tenant_id: T, handoff_id: "h1", chave_do_contacto: "k", resumo: "r" }, com, { enviar });
  assert.deepEqual(feito, ["reabrir", "handoff_pedido"]);
  assert.equal(enviados.length, 1);
  assert.equal(enviados[0]?.doBot, false);
  assert.equal(enviados[0]?.idempotencyKey, "hnd:h1:msg");
  assert.equal(enviados[0]?.corpo.tipo === "texto" && enviados[0].corpo.texto, MSG_HUMANO_A_CAMINHO);
});

test("**com a conversa ainda em bot a reabertura levanta, sem cancelar nem abrir nada**", async () => {
  const { feito, com } = montagemFalsa("bot");
  const { enviados, enviar } = enviador();
  await assert.rejects(tratarDoEspelho("abertura/h1", { tenant_id: T, handoff_id: "h1" }, com, { enviar }));
  assert.deepEqual(feito, []);
  assert.equal(enviados.length, 0);
});

test("uma passagem que ja nao esta degradada nao se reabre", async () => {
  const { feito, com } = montagemFalsa(null);
  await tratarDoEspelho("abertura/h1", { tenant_id: T, handoff_id: "h1" }, com, {});
  assert.deepEqual(feito, []);
});

function resposta(troca: Partial<HumanEvent> = {}): HumanEvent {
  return {
    acontecimento: "mensagem_de_agente",
    externalId: "cw-1",
    handoffId: "h1",
    texto: "Ola, sou a Ana da loja.",
    mensagemId: "77",
    estado: null,
    resolver: "7",
    ...troca,
  };
}

function baseDaResposta(externalId: string | null, consultas: unknown[][] = []) {
  return {
    query: async (sql: string, valores: unknown[]) => (consultas.push([sql, ...valores]), {
      rows: [{ conversation_id: V, external_id: externalId, contact_id: C, channel_id: "canal", phone_number_id: "pn" }],
    }),
  } as never;
}

test("**a resposta do agente chega ao cliente, sem passar pelo guarda**", async () => {
  const { enviados, enviar } = enviador();
  const notas: string[] = [];
  const handoff = { notaNaConversa: async (_t: string, _e: string, n: string) => (notas.push(n), true) };
  await respostaDoAgente(T, resposta(), baseDaResposta("cw-1"), handoff, enviar);
  assert.equal(enviados.length, 1);
  assert.equal(enviados[0]?.doBot, false);
  assert.equal(enviados[0]?.conversationId, V);
  assert.equal(enviados[0]?.idempotencyKey, "hnd:h1:77");
  assert.deepEqual(notas, []);
});

test("uma resposta de outra conversa no provedor nao sai", async () => {
  const { enviados, enviar } = enviador();
  const handoff = { notaNaConversa: async () => true };
  await respostaDoAgente(T, resposta({ externalId: "cw-outra" }), baseDaResposta("cw-1"), handoff, enviar);
  assert.equal(enviados.length, 0);
});

test("**com a janela fechada o agente ve uma nota privada**", async () => {
  const notas: string[] = [];
  const handoff = { notaNaConversa: async (_t: string, e: string, n: string) => (notas.push(`${e}:${n}`), true) };
  const enviar = async (): Promise<Resultado> => ({ ok: false, motivo: "WINDOW_CLOSED" }) as Resultado;
  await respostaDoAgente(T, resposta(), baseDaResposta("cw-1"), handoff, enviar);
  assert.equal(notas.length, 1);
  assert.match(notas[0] ?? "", /^cw-1:.*janela de 24 h/);
});

test("**a passagem expirada fecha-se e o cliente recebe as alternativas pelo HND, uma vez por passagem** (KAM-343, criterio 5)", async () => {
  const { feito, com } = montagemFalsa("pausada");
  const { enviados, enviar } = enviador();
  await tratarDoEspelho("expirado/h1/10", { tenant_id: T, handoff_id: "h1", orfa: false }, com, { enviar });
  assert.deepEqual(feito, ["expirar"]);
  assert.equal(enviados.length, 1);
  assert.equal(enviados[0]?.doBot, false);
  assert.equal(enviados[0]?.idempotencyKey, "hnd:h1:timeout");
  assert.equal(enviados[0]?.conversationId, V);
  assert.equal(enviados[0]?.corpo.tipo === "texto" && enviados[0].corpo.texto, MSG_ALTERNATIVAS);
});

test("a orfa, a passagem que um colega resolveu entretanto e a de outro tenant nao levam alternativas", async () => {
  for (const [carga, expirada] of [
    [{ orfa: true }, { conversationId: V, estado: "timeout" }],
    [{ orfa: false }, { conversationId: V, estado: "resumed" }],
    [{ orfa: false }, null],
  ] as const) {
    const { feito, com } = montagemFalsa("pausada", "espelhada", expirada);
    const { enviados, enviar } = enviador();
    await tratarDoEspelho("expirado/h1/10", { tenant_id: T, handoff_id: "h1", ...carga }, com, { enviar });
    assert.deepEqual(feito, ["expirar"]);
    assert.equal(enviados.length, 0);
  }
});

test("o aviso do HND sai com doBot false e a chave que lhe dao (KAM-343)", async () => {
  const { enviados, enviar } = enviador();
  const bd = { query: async () => ({ rows: [{ channel_id: "canal", phone_number_id: "pn", contact_id: C }] }) } as never;
  assert.equal(await avisoAoCliente({ tenantId: T, conversationId: V }, MSG_FIM_DO_ATENDIMENTO, "hnd:h1:fim", bd, enviar), true);
  assert.equal(enviados[0]?.doBot, false);
  assert.equal(enviados[0]?.idempotencyKey, "hnd:h1:fim");
  // Sem canal, nao sai nada.
  const vazio = { query: async () => ({ rows: [] }) } as never;
  assert.equal(await avisoAoCliente({ tenantId: T, conversationId: V }, MSG_FIM_DO_ATENDIMENTO, "k", vazio, enviar), false);
  assert.equal(enviados.length, 1);
});

test("os textos do HND nao prometem um colega que ninguem chamou (KAM-343, criterio 4)", () => {
  assert.doesNotMatch(MSG_PAUSADA_POR_ABUSO, /colega/);
});

test("**a resposta do colega conta como actividade humana** (KAM-343): a volta das 24 h nao pausa uma conversa atendida", async () => {
  const { enviar } = enviador();
  const consultas: unknown[][] = [];
  const handoff = { notaNaConversa: async () => true };
  await respostaDoAgente(T, resposta(), baseDaResposta("cw-1", consultas), handoff, enviar);
  const actividade = consultas.find(([sql]) => String(sql).includes("last_human_activity_at"));
  assert.ok(actividade, "o last_human_activity_at tem de se escrever");
  assert.deepEqual(actividade.slice(2, 3), [V]);
});

// ------------------------------------------------------------------ KAM-343, critérios 8 e 10

/**
 * Uma base para a repetição e a passagem. Responde pela consulta exacta (as SQL têm ensaio
 * contra o PostgreSQL em `consentimento.bd.test.ts`) e guarda os parâmetros, que se conferem.
 */
function baseDaFase4(o: {
  saiuDepois?: boolean;
  parou?: boolean;
  vigente?: string;
  passagemExiste?: boolean;
  modo?: string | null;
}) {
  const consultas: [string, unknown[]][] = [];
  const m = {
    bd: {
      query: async (sql: string, valores: unknown[] = []) => {
        consultas.push([sql, valores]);
        if (sql === SQL_REPETICAO_DISPENSADA) return { rows: [{ saiu: o.saiuDepois === true, parou: o.parou === true }] };
        if (sql === SQL_TEXTO_VIGENTE) return { rows: o.vigente === undefined ? [] : [{ version: o.vigente }] };
        if (sql === SQL_PAROU_DESDE) return { rows: [{ parou: o.parou === true }] };
        if (sql === SQL_PASSAGEM_EXISTE) return { rows: o.passagemExiste === true ? [{ "?column?": 1 }] : [] };
        if (sql === SQL_MODO_DA_CONVERSA) return { rows: o.modo == null ? [] : [{ mode: o.modo }] };
        throw new Error(`consulta inesperada: ${sql.slice(0, 40)}`);
      },
    },
  };
  const com = (async (_t: string, f: (x: never) => Promise<unknown>) => f(m as never)) as never;
  return { com, consultas };
}

function registo() {
  const linhas: { nivel: string; outcome: unknown }[] = [];
  const log = {
    info: (c: { outcome: unknown }) => linhas.push({ nivel: "info", outcome: c.outcome }),
    warn: (c: { outcome: unknown }) => linhas.push({ nivel: "warn", outcome: c.outcome }),
    error: (c: { outcome: unknown }) => linhas.push({ nivel: "error", outcome: c.outcome }),
  };
  return { linhas, log: log as never };
}

const REPETICAO = {
  tenant_id: T,
  contact_id: C,
  conversation_id: V,
  channel_id: "canal",
  phone_number_id: "pn",
  original: `aviso:${V}:1`,
  chave: `aviso:${V}:1:r2`,
  repeticao: 2,
  ultima: false,
  versao_do_aviso: "v1",
  corpo: { tipo: "botoes", texto: "o aviso", botoes: [{ id: "continuar", titulo: "Continuar" }] },
};

test("**a repeticao do aviso que nao saiu envia com a chave dela, fora do guarda** (criterio 8)", async () => {
  const { com, consultas } = baseDaFase4({ vigente: "v1" });
  const { enviados, enviar } = enviador();
  await tratarDoEspelho(`repeticao/2/aviso/${V}/1`, REPETICAO, com, { enviar });
  assert.equal(enviados.length, 1);
  assert.equal(enviados[0]?.idempotencyKey, `aviso:${V}:1:r2`);
  assert.equal(enviados[0]?.doBot, false);
  assert.equal(enviados[0]?.conversationId, V);
  assert.deepEqual(enviados[0]?.corpo, REPETICAO.corpo);
  // Contado da linha falhada da original, nesta conversa.
  assert.deepEqual(consultas[0], [SQL_REPETICAO_DISPENSADA, [T, V, `aviso:${V}:1`]]);
});

test("**a repeticao nao sai a quem disse PARAR, nem com o texto que deixou de vigorar** (achados 4 e 6)", async () => {
  for (const o of [{ parou: true, vigente: "v1" }, { vigente: "v2" }]) {
    const { com } = baseDaFase4(o);
    const { enviados, enviar } = enviador();
    await tratarDoEspelho("repeticao/2/x", REPETICAO, com, { enviar });
    assert.equal(enviados.length, 0, JSON.stringify(o));
  }
  // A confirmacao do PARAR e o «Saber mais» nao levam versao: repetem-se sem a ler.
  const { com } = baseDaFase4({});
  const { enviados, enviar } = enviador();
  const { versao_do_aviso: _v, ...semVersao } = REPETICAO;
  await tratarDoEspelho("repeticao/2/x", semVersao, com, { enviar });
  assert.equal(enviados.length, 1);
});

test("**a repeticao nao sai se alguma coisa ja chegou ao cliente depois da falha** (criterio 8)", async () => {
  const { com, consultas } = baseDaFase4({ saiuDepois: true, vigente: "v1" });
  const { enviados, enviar } = enviador();
  await tratarDoEspelho("repeticao/2/x", REPETICAO, com, { enviar });
  assert.equal(enviados.length, 0);
  assert.equal(consultas.length, 1);
});

test("**a ultima repeticao que falha e o que o painel ve: aviso_esgotado** (criterio 8)", async () => {
  const { com } = baseDaFase4({ vigente: "v1" });
  const falha = async (): Promise<Resultado> => ({ ok: false, motivo: "SEND_FAILED", codigo: null }) as Resultado;
  const ultima = registo();
  await tratarDoEspelho("repeticao/3/x", { ...REPETICAO, repeticao: 3, ultima: true }, com, { enviar: falha, log: ultima.log });
  assert.deepEqual(ultima.linhas, [{ nivel: "error", outcome: "aviso_esgotado" }]);
  const meio = registo();
  await tratarDoEspelho("repeticao/2/x", REPETICAO, com, { enviar: falha, log: meio.log });
  assert.deepEqual(meio.linhas, [{ nivel: "warn", outcome: "repeticao_do_aviso_falhou" }]);
});

const PASSAGEM = {
  tenant_id: T,
  contact_id: C,
  conversation_id: V,
  handoff_id: "44444444-4444-4444-8444-444444444444",
  motivo: "falar_com_a_loja",
  resumo: "r",
};

test("**o pedido que o HND nao recebeu abre-se quando ele volta** (criterio 10)", async () => {
  for (const modo of ["humano", "pausada"]) {
    const { com } = baseDaFase4({ modo });
    const abertos: unknown[] = [];
    await tratarDoEspelho(`passagem/${PASSAGEM.handoff_id}`, PASSAGEM, com, {}, async (p) => {
      abertos.push(p);
    });
    assert.deepEqual(abertos, [
      { tenantId: T, contactId: C, conversationId: V, handoffId: PASSAGEM.handoff_id, motivo: "falar_com_a_loja", resumo: "r" },
    ], modo);
  }
});

test("o pedido nao se abre outra vez, nem numa conversa que ja voltou ao bot, nem a quem disse PARAR", async () => {
  for (const o of [{ passagemExiste: true, modo: "humano" }, { modo: "bot" }, { modo: null }, { modo: "humano", parou: true }]) {
    const { com } = baseDaFase4(o);
    const abertos: unknown[] = [];
    await tratarDoEspelho(`passagem/${PASSAGEM.handoff_id}`, { ...PASSAGEM, pedido_em: "2026-12-13T10:00:00.000Z" }, com, {}, async (p) => {
      abertos.push(p);
    });
    assert.deepEqual(abertos, [], JSON.stringify(o));
  }
});

test("**a resposta do colega nao chega a quem disse PARAR; o colega ve uma nota** (criterio 9, achado 1)", async () => {
  const { enviados, enviar } = enviador();
  const notas: string[] = [];
  const handoff = { notaNaConversa: async (_t: string, e: string, n: string) => (notas.push(`${e}:${n}`), true) };
  const bd = {
    query: async () => ({
      rows: [{ conversation_id: V, external_id: "cw-1", contact_id: C, channel_id: "canal", phone_number_id: "pn", parou: true }],
    }),
  } as never;
  await respostaDoAgente(T, resposta(), bd, handoff, enviar);
  assert.equal(enviados.length, 0);
  assert.deepEqual(notas, [`cw-1:${NOTA_DO_PARAR}`]);
});
