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

import { EntregaDoCanal, cargaDoEspelho } from "../src/entrada.ts";
import {
  MSG_ALTERNATIVAS,
  MSG_FIM_DO_ATENDIMENTO,
  MSG_HUMANO_A_CAMINHO,
  MSG_PAUSADA_POR_ABUSO,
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
