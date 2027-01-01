/**
 * O canal com o colega (KAM-343): o espelho do cliente no Chatwoot, a resposta do agente
 * ao cliente e a reabertura de uma passagem degradada.
 *
 * Cada ensaio falha na árvore sem a correcção: antes dela nenhum destes símbolos existia,
 * e a `EntregaDoCanal.dono` só contava.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import { AtendimentoPorConfigurarError, ProvedorIndisponivelError, TENTATIVAS, TENTATIVAS_DA_PASSAGEM, type FilaDoEspelhoBullmq, type HumanEvent } from "@kamba/core-ts/hnd";
import type { Pedido, Resultado } from "@kamba/core-ts/outbound";
import { CanalSemCredencialError } from "@kamba/core-ts/resposta";
import { SQL_ESCRITO_NA_PASSAGEM, chaveDoContactoNoProvedor } from "@kamba/core-ts/modos";
import { SQL_AVISOS_ESGOTADOS, SQL_MENSAGEM_DISPENSADA, SQL_PAROU_DESDE, SQL_PAROU_NA_PASSAGEM, SQL_REPETICAO_DISPENSADA, SQL_TEXTO_VIGENTE } from "@kamba/core-ts/consentimento";
import { SQL_ASSISTENTE_PARADO } from "@kamba/core-ts/chr";

import { EntregaDoCanal, cargaDoEspelho } from "../src/entrada.ts";
import * as hnd from "../src/hnd_servidor.ts";
import {
  MSG_ALTERNATIVAS,
  MSG_FIM_DO_ATENDIMENTO,
  METRICAS_DO_HND,
  MSG_HUMANO_A_CAMINHO,
  MSG_PAUSADA_POR_ABUSO,
  NOTA_DO_CLIENTE_POR_AVISAR,
  NOTA_DO_PARAR,
  RESUMO_DO_TECTO,
  MSG_ASSISTENTE_FALHOU,
  MSG_SEM_PASSAGEM,
  SQL_CANAL_DA_CONVERSA,
  aoFalharNaFila,
  SQL_MODO_DA_CONVERSA,
  SQL_PASSAGEM_DA_CONVERSA,
  SQL_PASSAGEM_EXISTE,
  avisoAoCliente,
  TEXTOS_APROVADOS,
  VARIAVEL_DOS_TEXTOS_DA_PAUSA,
  textosDaPausa,
  respostaDoAgente,
  tratarDoEspelho,
} from "../src/hnd_servidor.ts";
import { TEXTOS_POR_CONFIGURAR } from "../src/por_configurar.ts";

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
  // Uma imagem com legenda (KAM-384) leva as duas coisas: o colega tem de saber que havia imagem.
  const comLegenda = { ...entrega("humano"), mensagem: { waType: "image", texto: "tem este em azul?" } };
  assert.equal(cargaDoEspelho(comLegenda)?.texto, "[image] tem este em azul?");
});

test("**o colega le o botao que o cliente tocou, e nao «[interactive]»** (KAM-635)", () => {
  const toque = (botao?: string) =>
    cargaDoEspelho({ ...entrega("humano"), mensagem: { waType: "interactive", texto: null, ...(botao === undefined ? {} : { botao }) } })?.texto;
  assert.equal(toque("continuar"), "[o cliente tocou em «Continuar»]");
  assert.equal(toque("falar_com_humano"), "[o cliente tocou em «Falar com um colega»]");
  // O `id` de um botao que nao e do aviso e nosso e interno: nao se mostra.
  assert.equal(toque("falta:pedir_reembolso:9b2d"), "[o cliente tocou num botão]");
  assert.equal(toque("constructor"), "[o cliente tocou num botão]");
  assert.equal(toque(), "[interactive]");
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
const FILA: FilaDoEspelhoBullmq = { enfileirar: async () => true, pendentes: async () => 0, fechar: async () => {} };

function montagemFalsa(
  modo: string | null,
  desfechoDoEspelho = "espelhada",
  expirada: { conversationId: string; estado: string } | null = { conversationId: V, estado: "timeout" },
  { ganhou = true, substituida = false, dispensada = false, externo = null, aoReabrir, guardada = null, parou = () => false, depois, semPausa = false, escrito = [] }: {
    ganhou?: boolean;
    substituida?: boolean;
    dispensada?: boolean;
    externo?: string | null;
    aoReabrir?: Error;
    guardada?: { mensagem: string; eventId: string | null } | null;
    parou?: () => boolean;
    semPausa?: boolean;
    escrito?: readonly { id: string; texto: string; criado_at: string }[];
    /** O que se lê na segunda leitura, depois de perguntar ao AGR. */
    depois?: { modo?: string | null; substituida?: boolean };
  } = {},
) {
  let texto = guardada;
  let leituras = 0;
  const feito: string[] = [];
  const alvos: unknown[] = [];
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
        if (aoReabrir !== undefined) throw aoReabrir;
        return "cw-9";
      },
      prepararParaOAgente: async (_t: string, h: string) => {
        feito.push(`preparar:${h}`);
        return true;
      },
      notaDePassagemSemEfeito: async (_t: string, externo: string) => {
        feito.push(`nota:${externo}`);
      },
      close: async (_id: string, outcome: string) => {
        feito.push(`close:${outcome}`);
      },
      mensagemGuardada: async () => texto,
      largarMensagem: async () => {
        if (texto !== null) feito.push("largar");
        texto = null;
      },
      notaNaConversa: async (_t: string, externo: string, nota: string) => {
        feito.push(`nota:${externo}:${nota}`);
      },
    },
    passagem: {
      resolvido: async (_t: string, h: string, externo: string) => {
        feito.push(`resolvido:${h}:${externo}`);
      },
    },
    maquina: {
      disparar: async (alvo: unknown, gatilho: string, seguinte?: string) => {
        feito.push(seguinte === undefined ? gatilho : `${gatilho}+${seguinte}`);
        alvos.push(alvo);
        return { mudou: ganhou, ganhou, modo: "humano" };
      },
    },
    bd: {
      query: async (sql: string) => {
        if (sql.includes("c.mode")) {
          leituras += 1;
          const segunda = leituras > 1;
          const agora = !segunda ? modo : depois?.modo !== undefined ? depois.modo : "humano";
          const outra = segunda && depois?.substituida !== undefined ? depois.substituida : substituida;
          return { rows: agora === null ? [] : [{ conversation_id: V, contact_id: C, mode: agora, substituida: outra, dispensada, external_id: externo, sem_pausa: semPausa }] };
        }
        if (sql === SQL_MODO_DA_CONVERSA) return { rows: [{ mode: modo }] };
        if (sql === SQL_ESCRITO_NA_PASSAGEM) return { rows: escrito };
        if (sql === SQL_PAROU_NA_PASSAGEM) return { rows: [{ parou: parou() }] };
        if (sql.includes("tc.phone_number_id")) return { rows: [{ channel_id: "canal", phone_number_id: "pn", contact_id: C }] };
        return { rows: [] };
      },
    },
  };
  const com = (async (_t: string, f: (x: never) => Promise<unknown>) => f(m as never)) as never;
  return { feito, alvos, com };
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
  await assert.rejects(tratarDoEspelho("espelho/wamid.A", { tenant_id: T, conversation_id: V, wamid: "wamid.A" }, com, { fila: FILA }));
  const ok = montagemFalsa("humano");
  await tratarDoEspelho("espelho/wamid.A", { tenant_id: T, conversation_id: V, wamid: "wamid.A", texto: "x" }, ok.com, { fila: FILA });
  assert.deepEqual(ok.feito, ["espelhar"]);
});

test("**o job `aberta` prepara a conversa para o colega, e o `abertura` nao** (KAM-333)", async () => {
  // O id chega como o BullMQ o guarda, com `/` (`idDoBullmq`).
  const { feito, com } = montagemFalsa("humano");
  await tratarDoEspelho("aberta/h1", { tenant_id: T, handoff_id: "h1" }, com, { fila: FILA });
  assert.deepEqual(feito, ["preparar:h1"]);
  const outra = montagemFalsa("pausada");
  await tratarDoEspelho("abertura/h1", { tenant_id: T, handoff_id: "h1", chave_do_contacto: "k", resumo: "r" }, outra.com, { fila: FILA });
  assert.equal(outra.feito.includes("preparar:h1"), false);
});

test("**a reabertura de uma conversa pausada pe-la em humano e avisa o cliente**", async () => {
  const { feito, alvos, com } = montagemFalsa("pausada");
  const { enviados, enviar } = enviador();
  await tratarDoEspelho("abertura/h1", { tenant_id: T, handoff_id: "h1", chave_do_contacto: "k", resumo: "r" }, com, { fila: FILA, enviar });
  assert.deepEqual(feito, ["reabrir", "handoff_pedido"]);
  // KAM-459: e a maquina que confere, com a tranca, se esta passagem ainda espera.
  assert.deepEqual(alvos, [{ tenantId: T, conversationId: V, passagemPorReabrir: "h1" }]);
  assert.equal(enviados.length, 1);
  assert.equal(enviados[0]?.doBot, false);
  assert.equal(enviados[0]?.idempotencyKey, "hnd:h1:msg");
  assert.equal(enviados[0]?.corpo.tipo === "texto" && enviados[0].corpo.texto, MSG_HUMANO_A_CAMINHO);
});

const FALTA = "Falta um artigo do seu pedido. Um colega da loja vai falar consigo.";
const EVENTO = "44444444-4444-4444-8444-444444444444";
const ABERTURA = { tenant_id: T, handoff_id: "h1", chave_do_contacto: "k", resumo: "r" };
const textoDe = (p: Pedido | undefined): string | null => (p?.corpo.tipo === "texto" ? p.corpo.texto : null);

test("**a passagem recuperada sai com o texto com que foi pedida, uma vez** (KAM-476)", async () => {
  const { feito, com } = montagemFalsa("pausada", undefined, undefined, { guardada: { mensagem: FALTA, eventId: EVENTO } });
  const { enviados, enviar } = enviador();
  const perguntas: unknown[] = [];
  const conferir = async (p: unknown) => (perguntas.push(p), true);
  const registado: unknown[] = [];
  const log = { info: (c: unknown) => registado.push(c), warn: (c: unknown) => registado.push(c), error: (c: unknown) => registado.push(c) };
  await tratarDoEspelho("abertura/h1", ABERTURA, com, { fila: FILA, enviar, conferir, log: log as never });
  assert.deepEqual(enviados.map((p) => [textoDe(p), p.idempotencyKey, p.doBot]), [[FALTA, "hnd:h1:msg", false]]);
  assert.deepEqual(perguntas, [{ tenantId: T, eventId: EVENTO, mensagem: FALTA }]);
  assert.deepEqual(feito, ["reabrir", "handoff_pedido", "largar"]);
  assert.equal(JSON.stringify(registado).includes("Falta um artigo"), false, "o texto nao vai ao registo");

  // A fila que repete o job reabre outra vez: a chave é a mesma, e é ela que não deixa sair dois.
  await tratarDoEspelho("abertura/h1", ABERTURA, com, { fila: FILA, enviar, conferir });
  assert.deepEqual(new Set(enviados.map((p) => p.idempotencyKey)), new Set(["hnd:h1:msg"]));
});

test("**o texto que deixou de ser verdade, ou que ninguem confirma, da lugar ao generico** (KAM-476)", async () => {
  const casos: [string, (() => Promise<boolean>) | undefined, string][] = [
    ["a falta resolveu-se", async () => false, "texto_da_passagem_ja_nao_vale"],
    ["o AGR em baixo", async () => { throw new Error("x"); }, "texto_da_passagem_por_confirmar"],
    ["sem quem pergunte", undefined, "texto_da_passagem_ja_nao_vale"],
  ];
  for (const [nome, conferir, desfecho] of casos) {
    const { feito, com } = montagemFalsa("humano", undefined, undefined, { guardada: { mensagem: FALTA, eventId: EVENTO } });
    const { enviados, enviar } = enviador();
    const r = registo();
    await tratarDoEspelho("abertura/h1", ABERTURA, com, { fila: FILA, enviar, ...(conferir && { conferir }), log: r.log as never });
    assert.deepEqual(enviados.map(textoDe), [MSG_HUMANO_A_CAMINHO], nome);
    assert.equal(feito.at(-1), "largar", nome);
    assert.equal(JSON.stringify(r).includes(desfecho), true, nome);
  }
});

test("o texto de uma passagem que o cliente pediu nao se confere (KAM-476)", async () => {
  const { com } = montagemFalsa("humano", undefined, undefined, { guardada: { mensagem: FALTA, eventId: null } });
  const { enviados, enviar } = enviador();
  const conferir = async () => assert.fail("nao ha evento a conferir");
  await tratarDoEspelho("abertura/h1", ABERTURA, com, { fila: FILA, enviar, conferir });
  assert.deepEqual(enviados.map(textoDe), [FALTA]);
});

test("**quem disse PARAR enquanto o AGR confirmava nao recebe o texto** (KAM-476)", async () => {
  let parou = false;
  const { com } = montagemFalsa("humano", undefined, undefined, {
    guardada: { mensagem: FALTA, eventId: EVENTO },
    parou: () => parou,
  });
  const { enviados, enviar } = enviador();
  await tratarDoEspelho("abertura/h1", ABERTURA, com, { fila: FILA, enviar, conferir: async () => (parou = true) });
  assert.equal(enviados.length, 0);
});

test("**o que mudou enquanto o AGR confirmava tambem cala o texto** (KAM-476)", async () => {
  const casos = { "o colega fechou": { modo: null }, "voltou ao assistente": { modo: "bot" }, "pediu outra": { substituida: true } };
  for (const [nome, depois] of Object.entries(casos)) {
    const { com } = montagemFalsa("humano", undefined, undefined, { guardada: { mensagem: FALTA, eventId: EVENTO }, depois });
    const { enviados, enviar } = enviador();
    await tratarDoEspelho("abertura/h1", ABERTURA, com, { fila: FILA, enviar, conferir: async () => true });
    assert.equal(enviados.length, 0, nome);
  }
});

test("**com a janela fechada o colega le que o cliente nao foi avisado** (KAM-476)", async () => {
  const { feito, com } = montagemFalsa("humano", undefined, undefined, { guardada: { mensagem: FALTA, eventId: null } });
  const recusa = (motivo: string) => async () => ({ ok: false, motivo }) as Resultado;
  await tratarDoEspelho("abertura/h1", ABERTURA, com, { fila: FILA, enviar: recusa("WINDOW_CLOSED") });
  assert.deepEqual(feito, ["reabrir", `nota:cw-9:${NOTA_DO_CLIENTE_POR_AVISAR}`, "largar"]);
  // Outra recusa não é a janela: a nota mentia.
  const outra = montagemFalsa("humano");
  await tratarDoEspelho("abertura/h1", ABERTURA, outra.com, { fila: FILA, enviar: recusa("SEND_FAILED") });
  assert.deepEqual(outra.feito, ["reabrir"]);
});

test("**um processo que cai antes de enviar deixa o texto guardado, e a repeticao manda-o** (KAM-476)", async () => {
  const { feito, com } = montagemFalsa("humano", undefined, undefined, { guardada: { mensagem: FALTA, eventId: null } });
  const cai = async () => { throw new Error("queda"); };
  await assert.rejects(tratarDoEspelho("abertura/h1", ABERTURA, com, { fila: FILA, enviar: cai }));
  assert.equal(feito.includes("largar"), false);
  const { enviados, enviar } = enviador();
  await tratarDoEspelho("abertura/h1", ABERTURA, com, { fila: FILA, enviar });
  assert.deepEqual(enviados.map(textoDe), [FALTA]);
});

test("**o cliente que voltou ao assistente durante a reabertura nao recebe aviso, e o colega leva a nota** (KAM-459)", async () => {
  const { feito, com } = montagemFalsa("pausada", undefined, undefined, { ganhou: false });
  const { enviados, enviar } = enviador();
  await tratarDoEspelho("abertura/h1", { tenant_id: T, handoff_id: "h1", chave_do_contacto: "k", resumo: "r" }, com, { fila: FILA, enviar });
  assert.deepEqual(feito, ["reabrir", "handoff_pedido", "close:cancelled", "nota:cw-9"]);
  assert.equal(enviados.length, 0);
});

test("**o modo que ficou por mudar muda-se pela fila, e so com o colega a espera** (KAM-466)", async () => {
  const carga = { tenant_id: T, conversation_id: V, handoff_id: "h1" };
  const m = montagemFalsa("bot");
  await tratarDoEspelho("modo/h1", carga, m.com, { fila: FILA });
  assert.deepEqual(m.feito, ["handoff_pedido"]);
  assert.deepEqual(m.alvos, [{ tenantId: T, conversationId: V, passagemAEspera: "h1" }]);

  const parou = montagemFalsa("bot", undefined, undefined, { parou: () => true });
  await tratarDoEspelho("modo/h1", carga, parou.com, { fila: FILA });
  assert.deepEqual(parou.feito, [], "quem disse PARAR ja nao vai a uma pessoa");
});

test("**o que o cliente escreveu enquanto o modo nao mudava chega ao colega** (KAM-466)", async () => {
  const carga = { tenant_id: T, conversation_id: V, handoff_id: "h1" };
  const escrito = [{ id: "m-1", texto: "A morada e Rua X", criado_at: "2026-12-27T12:00:00Z" }];
  const postos: unknown[] = [];
  const fila: FilaDoEspelhoBullmq = { ...FILA, enfileirar: async (id, c) => (postos.push([id, c]), true) };
  await tratarDoEspelho("modo/h1", carga, montagemFalsa("bot", undefined, undefined, { escrito }).com, { fila });
  assert.deepEqual(postos, [[
    "espelho:m-1",
    { tenant_id: T, conversation_id: V, wamid: "m-1", wa_type: "text", texto: "A morada e Rua X", criado_em: "2026-12-27T12:00:00.000Z" },
  ]]);
  await tratarDoEspelho("modo/h1", carga, montagemFalsa("bot", undefined, undefined, { escrito, ganhou: false }).com, { fila });
  assert.equal(postos.length, 1, "sem o modo mudar, o assistente continua a responder");
});

test("**o `resolvido` que esgotou a espera repete-se pela fila** (KAM-466)", async () => {
  const m = montagemFalsa("humano");
  await tratarDoEspelho("modo/resolvido/h1", { tenant_id: T, handoff_id: "h1", external_id: "cw-1" }, m.com, { fila: FILA });
  assert.deepEqual(m.feito, ["resolvido:h1:cw-1"]);
});

test("**a pausa que nunca entrou nao prende a reabertura: passado o prazo, abre-se a partir do bot** (KAM-466)", async () => {
  const { feito, alvos, com } = montagemFalsa("bot", undefined, undefined, { semPausa: true });
  const { enviados, enviar } = enviador();
  await tratarDoEspelho("abertura/h1", ABERTURA, com, { fila: FILA, enviar });
  assert.deepEqual(feito, ["reabrir", "handoff_pedido"]);
  assert.deepEqual(alvos, [{ tenantId: T, conversationId: V, passagemPorReabrir: "h1" }]);
  assert.equal(enviados.length, 1, "o cliente le que um colega vai responder");
});

test("**uma passagem substituida por outra mais nova fecha-se sem abrir conversa nem avisar** (KAM-459)", async () => {
  for (const modo of ["bot", "pausada", "humano"]) {
    const { feito, com } = montagemFalsa(modo, undefined, undefined, { substituida: true });
    const { enviados, enviar } = enviador();
    await tratarDoEspelho("abertura/h1", { tenant_id: T, handoff_id: "h1" }, com, { fila: FILA, enviar });
    assert.deepEqual(feito, ["close:cancelled"], modo);
    assert.equal(enviados.length, 0, modo);
  }
});

test("**quem escolheu continuar com o assistente nao e passado ao colega, com prazo ou sem ele** (KAM-620)", async () => {
  for (const semPausa of [false, true]) {
    const { feito, com } = montagemFalsa("bot", undefined, undefined, { dispensada: true, semPausa });
    const { enviados, enviar } = enviador();
    const r = registo();
    await tratarDoEspelho("abertura/h1", ABERTURA, com, { fila: FILA, enviar, log: r.log as never });
    assert.deepEqual(feito, ["close:cancelled"]);
    assert.equal(enviados.length, 0);
    assert.equal(JSON.stringify(r).includes("reabertura_dispensada"), true);
  }
  // Uma volta anterior ja abriu a conversa no Chatwoot e falhou a seguir: o colega fica avisado.
  const aberta = montagemFalsa("bot", undefined, undefined, { dispensada: true, externo: "cw-9" });
  await tratarDoEspelho("abertura/h1", ABERTURA, aberta.com, { fila: FILA });
  assert.deepEqual(aberta.feito, ["close:cancelled", "nota:cw-9"]);
});

test("**com a conversa ainda em bot a reabertura levanta, sem cancelar nem abrir nada**", async () => {
  const { feito, com } = montagemFalsa("bot");
  const { enviados, enviar } = enviador();
  await assert.rejects(tratarDoEspelho("abertura/h1", { tenant_id: T, handoff_id: "h1" }, com, { fila: FILA, enviar }));
  assert.deepEqual(feito, []);
  assert.equal(enviados.length, 0);
});

test("uma passagem que ja nao esta degradada nao se reabre", async () => {
  const { feito, com } = montagemFalsa(null);
  await tratarDoEspelho("abertura/h1", { tenant_id: T, handoff_id: "h1" }, com, { fila: FILA });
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

test("KAM-564: a resposta numa passagem que a retencao ja apagou nao sai, e o colega fica a saber", async () => {
  const { enviados, enviar } = enviador();
  const notas: string[] = [];
  const handoff = { notaNaConversa: async (_t: string, e: string, n: string) => (notas.push(`${e}:${n}`), true) };
  await respostaDoAgente(T, resposta(), { query: async () => ({ rows: [] }) } as never, handoff, enviar);
  assert.equal(enviados.length, 0);
  assert.equal(notas.length, 1);
  assert.match(notas[0] ?? "", /^cw-1:.*não chegou ao cliente/);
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
  await tratarDoEspelho("expirado/h1/10", { tenant_id: T, handoff_id: "h1", orfa: false }, com, { fila: FILA, enviar });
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
    await tratarDoEspelho("expirado/h1/10", { tenant_id: T, handoff_id: "h1", ...carga }, com, { fila: FILA, enviar });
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

test("numa loja com o assistente parado nenhum aviso convida a escrever, e nenhum leva botões (KAM-605)", async (t) => {
  const flags = ["KAMBA_MENSALIDADE", "KAMBA_PARAGEM_DO_ASSISTENTE"];
  const antes = flags.map((f) => process.env[f]);
  t.after(() => flags.forEach((f, i) => (antes[i] === undefined ? delete process.env[f] : (process.env[f] = antes[i]))));
  const dizer = async (texto: string, parado: boolean) => {
    const { enviados, enviar } = enviador();
    const bd = {
      query: async (sql: string) =>
        ({ rows: sql === SQL_ASSISTENTE_PARADO ? [{ parado }] : [{ channel_id: "canal", phone_number_id: "pn", contact_id: C }] }),
    } as never;
    await avisoAoCliente({ tenantId: T, conversationId: V }, texto, "k", bd, enviar, ["continuar"]);
    return enviados[0]?.corpo as { tipo: string; texto: string };
  };
  // Todos os textos ao cliente deste processo: um novo que convide a escrever e não entre na lista cai aqui.
  const todos = Object.entries(hnd).flatMap(([nome, v]) =>
    nome.startsWith("MSG_") ? [v as string] : nome === "TEXTOS_APROVADOS" ? Object.values(v as Record<string, string>) : [],
  );
  assert.ok(todos.length >= 9, String(todos.length));
  for (const f of flags) process.env[f] = "ligada";
  for (const texto of [...todos, TEXTOS_POR_CONFIGURAR.aoCliente]) {
    const corpo = await dizer(texto, true);
    assert.equal(corpo.tipo, "texto", texto);
    assert.doesNotMatch(corpo.texto, /escreva|escrever-|é só escrever|o assistente|toque|peça/i, corpo.texto);
    assert.deepEqual([(await dizer(texto, false)).texto, (await dizer(texto, false)).tipo], [texto, "botoes"], "a loja que paga lê o de sempre");
  }
  delete process.env["KAMBA_PARAGEM_DO_ASSISTENTE"];
  assert.equal((await dizer(MSG_FIM_DO_ATENDIMENTO, true)).texto, MSG_FIM_DO_ATENDIMENTO, "sem a flag, nada muda");
});

test("os textos do HND nao prometem um colega que ninguem chamou (KAM-343, criterio 4)", () => {
  assert.doesNotMatch(MSG_PAUSADA_POR_ABUSO, /colega/);
});

test("**os textos da pausa: os de antes por omissao, os aprovados com a flag** (KAM-353, D2 e D3)", () => {
  assert.deepEqual(textosDaPausa({}), { abuso: MSG_PAUSADA_POR_ABUSO, alternativas: MSG_ALTERNATIVAS });
  assert.deepEqual(textosDaPausa({ [VARIAVEL_DOS_TEXTOS_DA_PAUSA]: "sim" }).abuso, MSG_PAUSADA_POR_ABUSO);
  const aprovados = textosDaPausa({ [VARIAVEL_DOS_TEXTOS_DA_PAUSA]: "ligada" });
  assert.deepEqual(aprovados, { abuso: TEXTOS_APROVADOS.pausaPorAbuso, alternativas: TEXTOS_APROVADOS.alternativas });
  // P10: em `pausada`, escrever da o aviso com o «Continuar» e o «Falar com a loja», e nao o
  // assistente. Os aprovados dizem isso, e nao prometem um colega a caminho.
  for (const texto of Object.values(aprovados)) {
    assert.doesNotMatch(texto, /é só escrever|escrever-me outra vez/);
    assert.match(texto, /pode escolher continuar com o assistente ou falar com uma pessoa da loja/);
  }
  assert.equal(VARIAVEL_DOS_TEXTOS_DA_PAUSA, "KAMBA_TEXTOS_DA_PAUSA");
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
  /** KAM-524: a conversa ou o contacto ja nao existem. */
  semContacto?: boolean;
  parou?: boolean;
  vigente?: string;
  passagemExiste?: boolean;
  modo?: string | null;
  esgotados?: number;
  /** O PARAR na conversa, so para o `SQL_PAROU_DESDE` (a repeticao le o `parou`). */
  parouNaConversa?: boolean;
  /** KAM-343, 6A: a conversa ja tem passagem; a maquina nao mudou o modo. */
  comPassagem?: boolean;
  naoMudou?: boolean;
}) {
  const consultas: [string, unknown[]][] = [];
  const disparos: string[] = [];
  const m = {
    maquina: {
      disparar: async (_alvo: unknown, gatilho: string) => {
        disparos.push(gatilho);
        return { mudou: o.naoMudou !== true, modo: "bot" };
      },
    },
    bd: {
      query: async (sql: string, valores: unknown[] = []) => {
        consultas.push([sql, valores]);
        if (sql === SQL_REPETICAO_DISPENSADA) {
          return { rows: [{ saiu: o.saiuDepois === true, parou: o.parou === true, sem_contacto: o.semContacto === true }] };
        }
        if (sql === SQL_TEXTO_VIGENTE) return { rows: o.vigente === undefined ? [] : [{ version: o.vigente }] };
        if (sql === SQL_PAROU_DESDE) return { rows: [{ parou: (o.parouNaConversa ?? o.parou) === true }] };
        if (sql === SQL_PASSAGEM_EXISTE) return { rows: o.passagemExiste === true ? [{ "?column?": 1 }] : [] };
        if (sql === SQL_MODO_DA_CONVERSA) return { rows: o.modo == null ? [] : [{ mode: o.modo }] };
        if (sql === SQL_AVISOS_ESGOTADOS) return { rows: [{ esgotados: String(o.esgotados ?? 0) }] };
        if (sql === SQL_PASSAGEM_DA_CONVERSA) return { rows: o.comPassagem === true ? [{ "?column?": 1 }] : [] };
        if (sql === SQL_CANAL_DA_CONVERSA) return { rows: [{ channel_id: "canal-1", phone_number_id: "pn-1", contact_id: "c-1" }] };
        throw new Error(`consulta inesperada: ${sql.slice(0, 40)}`);
      },
    },
  };
  const com = (async (_t: string, f: (x: never) => Promise<unknown>) => f(m as never)) as never;
  return { com, consultas, disparos };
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
  await tratarDoEspelho(`repeticao/2/aviso/${V}/1`, REPETICAO, com, { fila: FILA, enviar });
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
    await tratarDoEspelho("repeticao/2/x", REPETICAO, com, { fila: FILA, enviar });
    assert.equal(enviados.length, 0, JSON.stringify(o));
  }
  // A confirmacao do PARAR e o «Saber mais» nao levam versao: repetem-se sem a ler.
  const { com } = baseDaFase4({});
  const { enviados, enviar } = enviador();
  const { versao_do_aviso: _v, ...semVersao } = REPETICAO;
  await tratarDoEspelho("repeticao/2/x", semVersao, com, { fila: FILA, enviar });
  assert.equal(enviados.length, 1);
});

test("**a repeticao nao sai se alguma coisa ja chegou ao cliente depois da falha** (criterio 8)", async () => {
  const { com, consultas } = baseDaFase4({ saiuDepois: true, vigente: "v1" });
  const { enviados, enviar } = enviador();
  await tratarDoEspelho("repeticao/2/x", REPETICAO, com, { fila: FILA, enviar });
  assert.equal(enviados.length, 0);
  assert.equal(consultas.length, 1);
});

test("**a ultima repeticao que falha e o que o painel ve: aviso_esgotado** (criterio 8)", async () => {
  const { com } = baseDaFase4({ vigente: "v1" });
  const falha = async (): Promise<Resultado> => ({ ok: false, motivo: "SEND_FAILED", codigo: null }) as Resultado;
  const ultima = registo();
  await tratarDoEspelho("repeticao/3/x", { ...REPETICAO, repeticao: 3, ultima: true }, com, { fila: FILA, enviar: falha, log: ultima.log });
  assert.deepEqual(ultima.linhas, [{ nivel: "error", outcome: "aviso_esgotado" }]);
  const meio = registo();
  await tratarDoEspelho("repeticao/2/x", REPETICAO, com, { fila: FILA, enviar: falha, log: meio.log });
  assert.deepEqual(meio.linhas, [{ nivel: "warn", outcome: "repeticao_do_aviso_falhou" }]);
});

test("**a repeticao a um contacto que ja nao existe acaba a primeira, sem envio nem passagem** (KAM-524)", async () => {
  // A ultima, com um tecto ja cheio: e a que abria uma passagem de quem foi apagado.
  const { com, consultas } = baseDaFase4({ semContacto: true, vigente: "v1", esgotados: 2, modo: "bot" });
  const levanta = async (): Promise<Resultado> => {
    throw new Error("ContactoDesconhecidoError");
  };
  const abertos: unknown[] = [];
  const r = registo();
  const ultima = { ...REPETICAO, repeticao: 3, ultima: true };
  await tratarDoEspelho("repeticao/3/x", ultima, com, { fila: FILA, enviar: levanta, log: r.log }, async (p) => (abertos.push(p), ABERTA));
  assert.deepEqual(r.linhas, [{ nivel: "info", outcome: "repeticao_dispensada_sem_contacto" }]);
  assert.equal(abertos.length, 0);
  assert.equal(consultas.length, 1);
});

test("**uma falha verdadeira da repeticao sobe para a fila, que volta a tentar** (KAM-524)", async () => {
  const { com } = baseDaFase4({ vigente: "v1" });
  const emBaixo = async (): Promise<Resultado> => {
    throw new Error("connection timeout");
  };
  await assert.rejects(tratarDoEspelho("repeticao/2/x", REPETICAO, com, { fila: FILA, enviar: emBaixo }), /connection timeout/);
});

/** Uma passagem que abriu no Chatwoot. */
const ABERTA = { externalId: "cw-1", repetido: false, estado: "waiting" } as const;

test("**o 2.o aviso esgotado na conversa abre a passagem como o Falar com a loja** (decisao 6A)", async () => {
  const falha = async (): Promise<Resultado> => ({ ok: false, motivo: "SEND_FAILED", codigo: null }) as Resultado;
  const ULTIMA = { ...REPETICAO, chave: `aviso:${V}:2:r3`, original: `aviso:${V}:2`, repeticao: 3, ultima: true };
  for (const modo of ["bot", "pausada"]) {
    const { com, consultas, disparos } = baseDaFase4({ vigente: "v1", esgotados: 2, modo });
    const abertos: { handoffId: string; motivo: string; resumo: string }[] = [];
    const r = registo();
    await tratarDoEspelho("repeticao/3/x", ULTIMA, com, { fila: FILA, enviar: falha, log: r.log }, async (p) => {
      abertos.push(p);
      return ABERTA;
    });
    assert.equal(abertos.length, 1, modo);
    assert.equal(abertos[0]?.motivo, "sem_escolha_no_aviso");
    assert.equal(abertos[0]?.resumo, RESUMO_DO_TECTO);
    assert.match(abertos[0]?.handoffId ?? "", /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-8[0-9a-f]{3}-[0-9a-f]{12}$/);
    // Aberta no Chatwoot: o modo muda pelo `depoisDeAberta` do anfitriao, e nao aqui.
    assert.deepEqual(disparos, [], modo);
    // Todas as versoes e pausas da conversa: so a ultima repeticao de cada aviso.
    assert.deepEqual(consultas.find(([s]) => s === SQL_AVISOS_ESGOTADOS)?.[1], [T, V, `aviso:${V}:%:r3%`]);
    // O PARAR de sempre, e nao so desde o aviso (achado A3).
    assert.deepEqual(consultas.find(([s]) => s === SQL_PAROU_DESDE)?.[1], [T, V, new Date(0)]);
    assert.deepEqual(r.linhas.map((l) => l.outcome), ["aviso_esgotado", "tecto_dos_avisos_falhados"]);
  }
  // A mesma chave, a mesma passagem: a repeticao do job volta a ela.
  const ids = new Set<string>();
  for (let i = 0; i < 2; i += 1) {
    const { com } = baseDaFase4({ vigente: "v1", esgotados: 2, modo: "bot" });
    await tratarDoEspelho("repeticao/3/x", ULTIMA, com, { fila: FILA, enviar: falha }, async (p) => (ids.add(p.handoffId), ABERTA));
  }
  assert.equal(ids.size, 1);
});

test("a passagem degradada do tecto poe a conversa em humano ja", async () => {
  const falha = async (): Promise<Resultado> => ({ ok: false, motivo: "SEND_FAILED", codigo: null }) as Resultado;
  const { com, disparos } = baseDaFase4({ vigente: "v1", esgotados: 3, modo: "bot" });
  await tratarDoEspelho("repeticao/3/x", { ...REPETICAO, repeticao: 3, ultima: true }, com, { fila: FILA, enviar: falha }, async () => ({
    externalId: "",
    repetido: false,
    estado: "degraded",
  }));
  assert.deepEqual(disparos, ["handoff_pedido"]);
  // Uma passagem que ja existia (o job repetido depois de ela ser resolvida) nao mexe no modo (achado A1).
  for (const estado of ["resolved", "cancelled", "degraded"]) {
    const outra = baseDaFase4({ vigente: "v1", esgotados: 3, modo: "bot" });
    await tratarDoEspelho("repeticao/3/x", { ...REPETICAO, repeticao: 3, ultima: true }, outra.com, { fila: FILA, enviar: falha }, async () => ({
      externalId: "",
      repetido: true,
      estado,
    }) as never);
    assert.deepEqual(outra.disparos, [], estado);
  }
});

test("**o tecto dos avisos numa loja sem o atendimento configurado pausa e avisa, sem o botao do consentimento** (KAM-447)", async () => {
  const falha = async (): Promise<Resultado> => ({ ok: false, motivo: "SEND_FAILED", codigo: null }) as Resultado;
  for (const repetido of [false, true]) {
    const { com, disparos } = baseDaFase4({ vigente: "v1", esgotados: 2, modo: "bot" });
    const enviados: Pedido[] = [];
    const enviar = async (p: Pedido): Promise<Resultado> => (enviados.push(p), falha());
    await tratarDoEspelho("repeticao/3/x", { ...REPETICAO, repeticao: 3, ultima: true }, com, { fila: FILA, enviar }, async () => ({
      externalId: "",
      repetido,
      estado: "degraded",
      porConfigurar: true,
    }));
    assert.deepEqual(disparos, repetido ? [] : ["pausa_do_assistente"]);
    const corpo = enviados[1]?.corpo;
    if (repetido) assert.equal(corpo, undefined);
    else assert.deepEqual(corpo, { tipo: "texto", texto: TEXTOS_POR_CONFIGURAR.aoCliente });
  }
});

test("**a reabertura sem o atendimento configurado tira a conversa de humano, avisa e continua na fila** (KAM-447)", async () => {
  const casos: [string, Error, string[], number][] = [
    ["humano", new AtendimentoPorConfigurarError("a conta"), ["reabrir", "handoff_resolvido+pausa_do_assistente"], 1],
    // Em `pausada` o cliente ja foi avisado, e sai de la a escrever.
    ["pausada", new AtendimentoPorConfigurarError("a conta"), ["reabrir"], 0],
    // Um provedor em baixo nao e uma loja por configurar.
    ["humano", new ProvedorIndisponivelError("503"), ["reabrir"], 0],
  ];
  for (const [modo, erro, esperado, avisos] of casos) {
    const { feito, com } = montagemFalsa(modo, undefined, undefined, { aoReabrir: erro });
    const { enviados, enviar } = enviador();
    await assert.rejects(tratarDoEspelho("abertura/h1", { tenant_id: T, handoff_id: "h1" }, com, { fila: FILA, enviar }), erro);
    assert.deepEqual(feito, esperado, `${modo} ${erro.name}`);
    assert.deepEqual(enviados.map((p) => p.idempotencyKey), avisos === 1 ? ["hnd:h1:por_configurar"] : []);
  }
});

test("**a reabertura que passou a outro job acaba, e o aviso que levanta fica na fila** (KAM-447)", async () => {
  const erro = new AtendimentoPorConfigurarError("a conta");
  erro.passouAOutroJob = true;
  const { feito, com } = montagemFalsa("humano", undefined, undefined, { aoReabrir: erro });
  const jobs: string[] = [];
  await tratarDoEspelho("abertura/h1", { tenant_id: T, handoff_id: "h1" }, com, {
    enviar: async () => { throw new Error("sem ligacao"); },
    fila: { ...FILA, enfileirar: async (id) => (jobs.push(id), true) },
  });
  assert.deepEqual(feito, ["reabrir", "handoff_resolvido+pausa_do_assistente"]);
  assert.deepEqual(jobs, ["mensagem:hnd:h1:por_configurar"]);
});

test("o tecto nao abre com um so esgotado, com a conversa ja com alguem, nem fora do aviso", async () => {
  const falha = async (): Promise<Resultado> => ({ ok: false, motivo: "SEND_FAILED", codigo: null }) as Resultado;
  const casos: [Parameters<typeof baseDaFase4>[0], Record<string, unknown>][] = [
    [{ vigente: "v1", esgotados: 1, modo: "bot" }, {}],
    [{ vigente: "v1", esgotados: 2, modo: "humano" }, {}],
    [{ vigente: "v1", esgotados: 2, modo: "dono" }, {}],
    // Quem disse PARAR na conversa nao passa a humano (achado A3).
    [{ vigente: "v1", esgotados: 2, modo: "bot", parouNaConversa: true }, {}],
    // A confirmacao do PARAR e o «Saber mais» nao sao o aviso.
    [{ esgotados: 5, modo: "bot" }, { original: `parar:${V}:1`, chave: `parar:${V}:1:r3`, versao_do_aviso: undefined }],
  ];
  for (const [o, troca] of casos) {
    const { com, disparos } = baseDaFase4(o);
    const abertos: unknown[] = [];
    const carga = { ...REPETICAO, repeticao: 3, ultima: true, ...troca };
    await tratarDoEspelho("repeticao/3/x", carga, com, { fila: FILA, enviar: falha }, async (p) => (abertos.push(p), ABERTA));
    assert.deepEqual(abertos, [], JSON.stringify(o));
    assert.deepEqual(disparos, [], JSON.stringify(o));
  }
  // Uma repeticao que nao e a ultima nao conta nada.
  const { com, consultas } = baseDaFase4({ vigente: "v1", esgotados: 9, modo: "bot" });
  await tratarDoEspelho("repeticao/2/x", REPETICAO, com, { fila: FILA, enviar: falha }, async () => ABERTA);
  assert.equal(consultas.some(([s]) => s === SQL_AVISOS_ESGOTADOS), false);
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
    await tratarDoEspelho(`passagem/${PASSAGEM.handoff_id}`, PASSAGEM, com, { fila: FILA }, async (p) => {
      abertos.push(p);
      return ABERTA;
    });
    assert.deepEqual(abertos, [
      { tenantId: T, contactId: C, conversationId: V, handoffId: PASSAGEM.handoff_id, motivo: "falar_com_a_loja", resumo: "r" },
    ], modo);
  }
});

test("**o pedido que a base nao deixou guardar regista-se com a hora dele, e nao se abre aqui** (KAM-579)", async () => {
  const registados: unknown[] = [];
  const com = (async (_t: string, f: (x: never) => Promise<unknown>) =>
    f({ handoff: { registarDegradada: async (...a: unknown[]) => registados.push(a) > 0 } } as never)) as never;
  const carga = { ...PASSAGEM, pedido_em: "2026-12-29T11:18:33.000Z" };
  await tratarDoEspelho(`por_registar/${PASSAGEM.handoff_id}`, carga, com, { fila: FILA }, async () => assert.fail("quem abre e a `abertura`"));
  assert.deepEqual(registados, [
    [
      { tenantId: T, chaveDoContacto: chaveDoContactoNoProvedor(T, C), conversationId: V, handoffId: PASSAGEM.handoff_id, motivo: "falar_com_a_loja", resumo: "r" },
      new Date("2026-12-29T11:18:33.000Z"),
    ],
  ]);
});

test("um pedido por registar que esgota a fila deixa um erro no registo (KAM-579)", () => {
  const { linhas, log } = registo();
  const falhou = aoFalharNaFila(log);
  falhou("por_registar/h1", TENTATIVAS_DA_PASSAGEM - 1, new Error("x"), T);
  assert.deepEqual(linhas.filter((l) => l.nivel === "error"), []);
  falhou("por_registar/h1", TENTATIVAS_DA_PASSAGEM, new Error("x"), T);
  falhou("por_registar/h1", 1, Object.assign(new Error("x"), { name: "UnrecoverableError" }), T);
  assert.deepEqual(linhas.filter((l) => l.nivel === "error").map((l) => l.outcome), ["passagem_perdida", "passagem_perdida"]);
});

test("o pedido nao se abre outra vez, nem numa conversa que ja voltou ao bot, nem a quem disse PARAR", async () => {
  for (const o of [{ passagemExiste: true, modo: "humano" }, { modo: "bot" }, { modo: null }, { modo: "humano", parou: true }]) {
    const { com } = baseDaFase4(o);
    const abertos: unknown[] = [];
    await tratarDoEspelho(`passagem/${PASSAGEM.handoff_id}`, { ...PASSAGEM, pedido_em: "2026-12-13T10:00:00.000Z" }, com, { fila: FILA }, async (p) => {
      abertos.push(p);
      return ABERTA;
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

// ------------------------------------------------------------------ KAM-343, decisao 6A

test("**o `humano` sem passagem volta a `bot` e o cliente e avisado, uma vez por volta** (decisao 6A)", async () => {
  const { com, disparos } = baseDaFase4({});
  const { enviados, enviar } = enviador();
  const { linhas, log } = registo();
  await tratarDoEspelho("sem_passagem/" + V + "/7", { tenant_id: T, conversation_id: V, hora: 7 }, com, { fila: FILA, enviar, log });
  assert.deepEqual(disparos, ["handoff_resolvido"]);
  assert.equal(enviados.length, 1);
  assert.equal((enviados[0]?.corpo as { texto: string }).texto, MSG_SEM_PASSAGEM);
  assert.equal(enviados[0]?.idempotencyKey, `hnd:sem_passagem:${V}:7`);
  assert.equal(enviados[0]?.doBot, false);
  assert.ok(linhas.some((l) => l.outcome === "humano_sem_passagem_voltou_ao_bot"));
});

test("o `humano` que entretanto ganhou passagem nao volta nem e avisado", async () => {
  const { com, disparos } = baseDaFase4({ comPassagem: true });
  const { enviados, enviar } = enviador();
  await tratarDoEspelho("sem_passagem/" + V + "/7", { tenant_id: T, conversation_id: V, hora: 7 }, com, { fila: FILA, enviar });
  assert.equal(enviados.length, 0);
  assert.equal(disparos.length, 0);
});

test("**o aviso que nao sai lanca, e a repeticao do job (ja em `bot`) envia com a mesma chave** (achado 3)", async () => {
  const falha = async (): Promise<Resultado> => ({ ok: false, motivo: "SEND_FAILED", codigo: 1 }) as Resultado;
  const primeira = baseDaFase4({});
  await assert.rejects(
    tratarDoEspelho("sem_passagem/" + V + "/7", { tenant_id: T, conversation_id: V, hora: 7 }, primeira.com, { fila: FILA, enviar: falha }),
  );
  const repeticao = baseDaFase4({ naoMudou: true });
  const { enviados, enviar } = enviador();
  await tratarDoEspelho("sem_passagem/" + V + "/7", { tenant_id: T, conversation_id: V, hora: 7 }, repeticao.com, { fila: FILA, enviar });
  assert.equal(enviados[0]?.idempotencyKey, `hnd:sem_passagem:${V}:7`);
  const turno = baseDaFase4({ modo: "bot" });
  await assert.rejects(
    tratarDoEspelho("assistente_falhou/wamid.X", { tenant_id: T, conversation_id: V, wamid: "wamid.X" }, turno.com, { fila: FILA, enviar: falha }),
  );
});

test("**o turno que o AGR perdeu de vez avisa o cliente em `bot`, e so em `bot`** (decisao 6A)", async () => {
  const { com } = baseDaFase4({ modo: "bot" });
  const { enviados, enviar } = enviador();
  await tratarDoEspelho("assistente_falhou/wamid.X", { tenant_id: T, conversation_id: V, wamid: "wamid.X" }, com, { fila: FILA, enviar });
  assert.equal(enviados.length, 1);
  assert.equal((enviados[0]?.corpo as { texto: string }).texto, MSG_ASSISTENTE_FALHOU);
  assert.equal(enviados[0]?.idempotencyKey, "agr:falhou:wamid.X");
  assert.equal(enviados[0]?.doBot, false);
  for (const modo of ["humano", "pausada", "dono", null]) {
    const fora = baseDaFase4({ modo });
    const e = enviador();
    await tratarDoEspelho("assistente_falhou/wamid.X", { tenant_id: T, conversation_id: V, wamid: "wamid.X" }, fora.com, { fila: FILA, enviar: e.enviar });
    assert.equal(e.enviados.length, 0, String(modo));
  }
});

test("KAM-353: o /metrics do HND expoe a saida dos textos do HND (desistencias e janela fechada)", async () => {
  const { criarApp } = await import("../src/hnd_servidor.ts");
  const texto = await (await criarApp().request("/metrics")).text();
  assert.match(texto, /^# TYPE outbound_window_closed_total counter$/m);
  // KAM-622: a que o `envio_desistido_pela_graph` le.
  assert.match(texto, /^outbound_refused_total\{destino="cliente"\} \d+$/m);
  assert.match(texto, /^# TYPE reply_suppressed_total counter$/m);
});

// KAM-487: a mensagem que levantou à primeira volta pela fila, com a mesma chave.
const DEVIDA = {
  tenant_id: T,
  conversation_id: V,
  texto: MSG_HUMANO_A_CAMINHO,
  chave: "hnd:h-1:msg",
  handoff_id: "h-1",
  botoes: [],
  desde: "2026-12-25T11:19:04.000Z",
};

async function repetida(
  dispensa: { saiu?: boolean; parou?: boolean; passou?: boolean },
  enviar: (p: Pedido) => Promise<Resultado>,
  carga: Record<string, unknown> = DEVIDA,
) {
  const linhas: { nivel: string; outcome: unknown }[] = [];
  const valores: unknown[] = [];
  const registar = (nivel: string) => (c: { outcome: unknown }) => linhas.push({ nivel, outcome: c.outcome });
  const m = {
    bd: {
      query: async (sql: string, v: unknown[]) => {
        if (sql === SQL_MENSAGEM_DISPENSADA) {
          valores.push(...v);
          return { rows: [{ saiu: false, parou: false, passou: false, ...dispensa }] };
        }
        return { rows: [{ channel_id: "canal", phone_number_id: "pn", contact_id: C }] };
      },
    },
  };
  const com = (async (_t: string, f: (x: never) => Promise<unknown>) => f(m as never)) as never;
  const log = { info: registar("info"), warn: registar("warn"), error: registar("error") } as never;
  await tratarDoEspelho("mensagem/hnd/h-1/msg", carga, com, { fila: FILA, enviar: enviar as never, log });
  return { linhas, valores };
}

test("a mensagem que falhou repete-se com a mesma chave (KAM-487)", async () => {
  const pedidos: Pedido[] = [];
  const r = await repetida({}, async (p) => {
    pedidos.push(p);
    return { ok: true, id: "o", wamid: "w", repetido: false } as never;
  });
  assert.equal(pedidos.length, 1);
  assert.equal(pedidos[0]?.idempotencyKey, "hnd:h-1:msg");
  assert.equal(pedidos[0]?.doBot, false);
  assert.deepEqual(pedidos[0]?.corpo, { tipo: "texto", texto: MSG_HUMANO_A_CAMINHO });
  assert.deepEqual(r.valores, [T, V, new Date(DEVIDA.desde), "h-1", "hnd:h-1:msg"]);
  assert.deepEqual(r.linhas, [{ nivel: "info", outcome: "mensagem_repetida_aceite" }]);
});

test("a repeticao leva os botoes do aviso", async () => {
  let corpo: Pedido["corpo"] | undefined;
  await repetida({}, async (p) => ((corpo = p.corpo), { ok: true, wamid: "w", repetido: false } as never), {
    ...DEVIDA,
    handoff_id: null,
    botoes: ["continuar"],
  });
  assert.deepEqual(corpo, { tipo: "botoes", texto: MSG_HUMANO_A_CAMINHO, botoes: [{ id: "continuar", titulo: "Continuar" }] });
});

for (const motivo of ["parou", "saiu", "passou"] as const) {
  test(`a repeticao nao sai quando ja nao faz sentido: ${motivo} (KAM-487)`, async () => {
    const r = await repetida({ [motivo]: true }, async () => assert.fail("nao devia enviar"));
    assert.deepEqual(r.linhas, [{ nivel: "info", outcome: `mensagem_repetida_dispensada_${motivo}` }]);
  });
}

test("uma linha sem wamid nao se diz que saiu, e uma recusa nao volta a fila (KAM-487)", async () => {
  METRICAS_DO_HND.repor();
  const semProva = await repetida({}, async () => ({ ok: true, id: "o", wamid: null, repetido: true }) as never);
  assert.deepEqual(semProva.linhas, [{ nivel: "warn", outcome: "mensagem_repetida_por_confirmar" }]);
  const recusada = await repetida({}, async () => ({ ok: false, motivo: "WINDOW_CLOSED", codigo: null }) as never);
  assert.deepEqual(recusada.linhas, [{ nivel: "warn", outcome: "mensagem_repetida_recusada" }]);
  // KAM-488: a janela fechada ja tem o seu alerta; o tecto de debito nao tinha nenhum.
  assert.deepEqual(METRICAS_DO_HND.ler(), { "hnd_mensagem_perdida_total:por_confirmar": 1 });
  await repetida({}, async () => ({ ok: false, motivo: "RATE_LIMITED", codigo: null }) as never);
  assert.equal(METRICAS_DO_HND.ler()["hnd_mensagem_perdida_total:recusada"], 1);
});

test("um job que o processo deixou a meio vezes demais conta como perdido, com o tenant (KAM-488)", () => {
  const linhas: unknown[] = [];
  const anotar = (c: unknown) => linhas.push(c);
  METRICAS_DO_HND.repor();
  // O que o BullMQ 6 da: `attemptsMade` 1 e um erro sem volta.
  const erro = Object.assign(new Error("job stalled more than allowable limit"), { name: "UnrecoverableError" });
  aoFalharNaFila({ warn: anotar, error: anotar } as never)("mensagem/hnd/h-1/msg", 1, erro, T);
  assert.deepEqual(METRICAS_DO_HND.ler(), { "hnd_mensagem_perdida_total:esgotada": 1 });
  assert.deepEqual(linhas.at(-1), { outcome: "mensagem_esgotada", tenant_id: T });
});

test("uma repeticao que levanta volta a fila, e um canal sem credencial nao (KAM-487)", async () => {
  await assert.rejects(repetida({}, async () => Promise.reject(new Error("base em baixo"))), /base em baixo/);
  METRICAS_DO_HND.repor();
  const r = await repetida({}, async () => Promise.reject(new CanalSemCredencialError("sem_segredo")));
  assert.deepEqual(METRICAS_DO_HND.ler(), { "hnd_mensagem_perdida_total:sem_credencial": 1 });
  assert.deepEqual(r.linhas, [{ nivel: "warn", outcome: "mensagem_repetida_recusada" }]);
});

test("a ultima tentativa de uma mensagem deixa um erro no registo (KAM-487)", () => {
  const linhas: unknown[] = [];
  const anotar = (nivel: string) => (c: { outcome: string; error_code?: string }) => linhas.push([nivel, c.outcome, c.error_code]);
  const aoFalhar = aoFalharNaFila({ warn: anotar("warn"), error: anotar("error") } as never);
  METRICAS_DO_HND.repor();
  aoFalhar("mensagem/hnd/h-1/msg", TENTATIVAS - 1, new Error("timeout exceeded when trying to connect"));
  // O `pg-pool` da-o a uma ligacao nova que nao abre a tempo.
  aoFalhar("mensagem/hnd/h-1/msg", 1, new Error("Connection terminated due to connection timeout"));
  aoFalhar("mensagem/hnd/h-1/msg", TENTATIVAS, new TypeError("segredo"));
  aoFalhar("espelho/wamid", TENTATIVAS, new Error("x"));
  assert.deepEqual(linhas, [
    ["warn", "espelho_tentativa_falhou", "mensagem:sem_ligacao_a_base"],
    ["warn", "espelho_tentativa_falhou", "mensagem:sem_ligacao_a_base"],
    ["warn", "espelho_tentativa_falhou", "mensagem:TypeError"],
    ["error", "mensagem_esgotada", undefined],
    ["warn", "espelho_tentativa_falhou", "espelho:Error"],
  ]);
  // KAM-488: so a que se perdeu conta, e uma vez.
  assert.deepEqual(METRICAS_DO_HND.ler(), { "hnd_mensagem_perdida_total:esgotada": 1 });
});

test("a repeticao larga a ligacao antes de enviar (KAM-487)", async () => {
  let presas = 0;
  const bd = { query: async (sql: string) => ({ rows: sql === SQL_MENSAGEM_DISPENSADA ? [] : [{ channel_id: "c", phone_number_id: "p", contact_id: C }] }) };
  const com = (async (_t: string, f: (x: never) => Promise<unknown>) => {
    presas += 1;
    return f({ bd } as never).finally(() => (presas -= 1));
  }) as never;
  let noEnvio = -1;
  const enviar = async () => ((noEnvio = presas), { ok: true, wamid: "w", repetido: false }) as never;
  await tratarDoEspelho("mensagem/x", DEVIDA, com, { fila: FILA, enviar });
  assert.equal(noEnvio, 0);
});
