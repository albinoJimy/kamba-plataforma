/**
 * A máquina de modos ligada aos sítios onde os gatilhos acontecem (KAM-327).
 *
 * ```text
 * explosao        um echo cujo texto e `/bot` da `comandoBot: true`, e o corpo
 *                 nao entra no evento
 * CHR             o echo leva o `comandoBot` ao dono; fora de `bot`, a mensagem
 *                 do cliente passa pela porta `modos`, e o modo que ela devolve
 *                 decide entre o AGR e o dono
 * tratadorDoEcho  o echo do dono dispara `echo_do_dono` (ou `comando_bot`)
 *                 depois do COMMIT da coexistencia; o nosso, o sem conversa e a
 *                 mensagem nao disparam nada
 * volta das 24 h  cada tenant `ativo`; a falha de um nao para os outros
 * ```
 *
 * O SQL, a RLS, o evento `v3` no outbox e a idempotência provam-se contra a base
 * em `packages/core-ts/tests_bd/modos.bd.test.ts`.
 */

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  type AgentInvocation,
  type ChannelContext,
  Chr,
  type ClienteDoChr,
  type EntregaDoChr,
  MetricasDoChr,
  type Modo,
  ResolvedorDeCanal,
} from "../src/chr/index.ts";
import { MetricasDaCoexistencia, SQL_CONVERSA_DO_ECHO, SQL_REGISTAR_ECHO } from "../src/coexistencia/index.ts";
import { explodir } from "../src/entrada/explosao.ts";
import {
  type EntregaAoDono,
  type Gatilho,
  PRAZO_DA_ORFA_MS,
  PRAZO_DA_PASSAGEM_MS,
  SQL_PASSAGENS_A_EXPIRAR,
  SQL_TENANTS_DA_INACTIVIDADE,
  passagemPelaMaquina,
  voltaDasPassagens,
  PRAZO_DE_DESISTIR_MS,
  PRAZO_DO_AVISO_PARADO_MS,
  SQL_AVISOS_PARADOS,
  SQL_HUMANO_SEM_PASSAGEM,
  tratadorDoEcho,
  voltaDaInactividade,
  prazoDaPausaLigado,
  VARIAVEL_DO_PRAZO_DA_PAUSA,
} from "../src/modos/index.ts";
import { SQL_POR_WAMID } from "../src/outbound/index.ts";
import { linhaDeCanal } from "./apoio/chr-base-falsa.ts";

const PNID = "999000000000021";
const WABA = "999000000000022";
const TENANT = "11111111-1111-4111-8111-111111111111";
const CANAL = "22222222-2222-4222-8222-222222222222";
const CONTACTO = "33333333-3333-4333-8333-333333333333";
const CONVERSA = "44444444-4444-4444-8444-444444444444";

function echoDe(item: Readonly<Record<string, unknown>>): unknown {
  return {
    object: "whatsapp_business_account",
    entry: [
      {
        id: WABA,
        changes: [
          {
            field: "smb_message_echoes",
            value: {
              metadata: { display_phone_number: "999 000 000 001", phone_number_id: PNID },
              message_echoes: [{ id: "wamid.ECHO.1", to: "999000000002", ...item }],
            },
          },
        ],
      },
    ],
  };
}

function mensagemDe(item: Readonly<Record<string, unknown>>): unknown {
  return {
    object: "whatsapp_business_account",
    entry: [
      {
        id: WABA,
        changes: [
          {
            field: "messages",
            value: {
              metadata: { display_phone_number: "999 000 000 001", phone_number_id: PNID },
              messages: [{ id: "wamid.MSG.1", from: "999000000002", ...item }],
            },
          },
        ],
      },
    ],
  };
}

function unico(corpo: unknown) {
  const { eventos } = explodir(corpo, "c".repeat(64));
  assert.equal(eventos.length, 1);
  return eventos[0]!;
}

describe("KAM-327 — o `/bot` do dono sai da explosao como booleano", () => {
  it("um echo cujo texto e `/bot`, com caixa e espacos, da `comandoBot`, e o corpo nao entra", () => {
    for (const body of ["/bot", "/BOT", "  /Bot  "]) {
      const e = unico(echoDe({ type: "text", text: { body } }));
      assert.equal(e.kind, "echo");
      assert.equal(e.comandoBot, true, JSON.stringify(body));
      assert.equal(e.texto, undefined, "o corpo do echo nao segue (ADR-010)");
      assert.ok(!JSON.stringify(e).toLowerCase().includes("/bot"), "nem em campo nenhum");
    }
  });

  it("outro texto, outro tipo ou uma mensagem do cliente nao tem o campo", () => {
    for (const corpo of [
      echoDe({ type: "text", text: { body: "/bot ja" } }),
      echoDe({ type: "text", text: { body: "bot" } }),
      echoDe({ type: "image", image: { caption: "/bot" } }),
      echoDe({ type: "text", text: "/bot" }),
      // O cliente a escrever `/bot` nao devolve conversa nenhuma ao bot.
      mensagemDe({ type: "text", text: { body: "/bot" } }),
    ]) {
      assert.equal(unico(corpo).comandoBot, undefined);
    }
  });
});

class CanalFalso implements ClienteDoChr {
  async query(_sql: string, parametros: readonly unknown[] = []) {
    return parametros[0] === PNID
      ? { rows: [linhaDeCanal({ tenant_id: TENANT, channel_id: CANAL })] }
      : { rows: [] };
  }
}

class Base implements ClienteDoChr {
  readonly modo: Modo;
  constructor(modo: Modo) {
    this.modo = modo;
  }
  async query(sql: string) {
    if (sql.includes("INSERT INTO platform.conversations")) return { rows: [{ id: CONVERSA, mode: this.modo }] };
    if (/SELECT\s+papel/i.test(sql)) return { rows: [{ papel: "cliente" }] };
    return { rows: [] };
  }
}

class Entrega implements EntregaDoChr {
  readonly aoAgr: AgentInvocation[] = [];
  readonly aoDono: EntregaAoDono[] = [];
  async agr(invocacao: AgentInvocation): Promise<void> {
    this.aoAgr.push(invocacao);
  }
  async dono(entrega: EntregaAoDono): Promise<void> {
    this.aoDono.push(entrega);
  }
}

function chr(modo: Modo, depois: Modo | null) {
  const entrega = new Entrega();
  const pedidos: { tenantId: string; conversationId: string }[] = [];
  const instancia = new Chr({
    resolvedor: new ResolvedorDeCanal(new CanalFalso()),
    contacto: async () => ({ contactId: CONTACTO }),
    entrega,
    quarentena: async () => {},
    metricas: new MetricasDoChr(),
    comTenant: async (_tenant, trabalho) => trabalho(new Base(modo)),
    ...(depois === null
      ? {}
      : {
          modos: async (alvo: { tenantId: string; conversationId: string }) => {
            pedidos.push(alvo);
            return depois;
          },
        }),
  });
  return { instancia, entrega, pedidos };
}

describe("KAM-327 — o CHR e a maquina de modos", () => {
  it("o echo leva o `comandoBot` ao dono, e nao resolve identidade", async () => {
    const { instancia, entrega } = chr("bot", "bot");
    await instancia.tratar(unico(echoDe({ type: "text", text: { body: "/bot" } })));
    assert.equal(entrega.aoDono.length, 1);
    assert.equal(entrega.aoDono[0]?.comandoBot, true);
    assert.equal(entrega.aoDono[0]?.contactId, null);
    assert.equal(entrega.aoDono[0]?.conversationId, null);
  });

  it("em `dono` com o silencio expirado, a porta devolve `bot` e a mensagem vai ao AGR", async () => {
    const { instancia, entrega, pedidos } = chr("dono", "bot");
    await instancia.tratar(unico(mensagemDe({ type: "text", text: { body: "ola" } })));
    assert.deepEqual(pedidos, [{ tenantId: TENANT, conversationId: CONVERSA }]);
    assert.equal(entrega.aoAgr.length, 1);
    assert.equal(entrega.aoDono.length, 0);
  });

  it("em `pausada`, a porta devolve `pausada` e a mensagem vai ao dono, com o modo dela", async () => {
    const { instancia, entrega, pedidos } = chr("pausada", "pausada");
    await instancia.tratar(unico(mensagemDe({ type: "text", text: { body: "ola" } })));
    assert.equal(pedidos.length, 1);
    assert.equal(entrega.aoAgr.length, 0);
    assert.equal(entrega.aoDono[0]?.modo, "pausada");
  });

  it("em `bot`, a porta nao e chamada: a celula e `sem_efeito`", async () => {
    const { instancia, entrega, pedidos } = chr("bot", "dono");
    await instancia.tratar(unico(mensagemDe({ type: "text", text: { body: "ola" } })));
    assert.equal(pedidos.length, 0);
    assert.equal(entrega.aoAgr.length, 1);
  });
});

/** A base da coexistencia: o `wamid` nosso ou nao, e a conversa ou nao. */
class BaseDoEcho {
  readonly feitas: string[] = [];
  readonly nosso: boolean;
  readonly conversa: string | null;
  constructor(nosso: boolean, conversa: string | null) {
    this.nosso = nosso;
    this.conversa = conversa;
  }
  async query(sql: string, _parametros?: readonly unknown[]) {
    this.feitas.push(sql.trim().split(/\s+/).slice(0, 2).join(" "));
    if (sql === SQL_POR_WAMID) return { rows: this.nosso ? [{ id: "x" }] : [] };
    if (sql === SQL_REGISTAR_ECHO) return { rows: [{ id: "c" }] };
    if (sql === SQL_CONVERSA_DO_ECHO) return { rows: this.conversa === null ? [] : [{ id: this.conversa }] };
    return { rows: [] };
  }
}

const CONTEXTO = {
  tenant_id: TENANT,
  channel_id: CANAL,
  vertical: "vendedor",
  plano: "free",
  estado_tenant: "ativo",
  estado_canal: "ativo",
  channel_mode: "coexistencia",
  origem: "pme",
} as ChannelContext;

function echo(troca: Partial<EntregaAoDono> = {}): EntregaAoDono {
  return {
    contexto: CONTEXTO,
    conversationId: null,
    contactId: null,
    wamid: "wamid.ECHO.1",
    modo: null,
    interlocutor: { bsuid: null, telefone: "999000000002" },
    ...troca,
  };
}

function tratador(nosso: boolean, conversa: string | null) {
  const bd = new BaseDoEcho(nosso, conversa);
  const disparos: { conversationId: string; gatilho: Gatilho; depoisDoCommit: boolean }[] = [];
  const metricas = new MetricasDaCoexistencia();
  const tratar = tratadorDoEcho({
    bd,
    contacto: async () => ({ contactId: CONTACTO }),
    metricas,
    maquina: {
      disparar: async (alvo, gatilho) => {
        disparos.push({
          conversationId: alvo.conversationId,
          gatilho,
          depoisDoCommit: bd.feitas.at(-1) === "COMMIT",
        });
        return { resposta: { tipo: "sem_efeito" }, modo: "dono", mudou: false, ganhou: true, eventoId: null };
      },
    },
  });
  return { tratar, disparos, bd, metricas };
}

describe("KAM-327 — o tratador do echo", () => {
  it("o echo do dono dispara `echo_do_dono` sobre a conversa, depois do COMMIT", async () => {
    const { tratar, disparos } = tratador(false, CONVERSA);
    assert.notEqual(await tratar(echo()), null);
    assert.deepEqual(disparos, [{ conversationId: CONVERSA, gatilho: "echo_do_dono", depoisDoCommit: true }]);
  });

  it("o `/bot` dispara `comando_bot`, e nao `echo_do_dono`", async () => {
    const { tratar, disparos } = tratador(false, CONVERSA);
    await tratar(echo({ comandoBot: true }));
    assert.deepEqual(disparos.map((d) => d.gatilho), ["comando_bot"]);
  });

  it("um echo nosso, ou para quem nao tem conversa, nao dispara nada e conta-se", async () => {
    for (const [nosso, conversa, desfecho] of [
      [true, CONVERSA, "nosso"],
      [false, null, "sem_conversa"],
    ] as const) {
      const { tratar, disparos, metricas } = tratador(nosso, conversa);
      assert.equal(await tratar(echo()), null);
      assert.equal(disparos.length, 0);
      assert.match(metricas.exposicao(), new RegExp(`coex_echo_total\\{desfecho="${desfecho}"\\} 1`));
    }
  });

  it("um echo sem destinatario nao resolve contacto nem dispara", async () => {
    const { tratar, disparos } = tratador(false, CONVERSA);
    assert.equal(await tratar(echo({ interlocutor: null })), null);
    assert.equal(disparos.length, 0);
  });

  it("uma mensagem que vai ao dono nao toca na base nem dispara: ja transitou no CHR", async () => {
    const { tratar, disparos, bd } = tratador(false, CONVERSA);
    const { interlocutor: _fora, ...mensagem } = echo({ conversationId: CONVERSA, contactId: CONTACTO, modo: "dono" });
    assert.equal(await tratar(mensagem), null);
    assert.equal(disparos.length, 0);
    assert.deepEqual(bd.feitas, []);
  });
});

describe("KAM-327 — a volta das 24 h", () => {
  it("passa por cada tenant da lista, e a falha de um nao para os outros", async () => {
    const lote = {
      query: async (sql: string) => {
        assert.equal(sql, SQL_TENANTS_DA_INACTIVIDADE);
        return { rows: [{ tenant_id: "a" }, { tenant_id: "b" }, { tenant_id: "c" }] };
      },
    };
    const vistos: string[] = [];
    const volta = await voltaDaInactividade(lote, {
      pausarPorInactividade: async (tenant) => {
        vistos.push(tenant);
        if (tenant === "b") throw new Error("base em baixo");
        return { pausadas: 2, ids: ["1", "2"], eventos: ["e1", "e2"] };
      },
    });
    assert.deepEqual(vistos, ["a", "b", "c"]);
    assert.deepEqual(volta, { tenants: 3, pausadas: 4, reactivadas: 0, eventos: 4, falhas: 1 });
  });

  it("**o prazo da pausa so corre com a flag ligada, e desligada e a omissao** (KAM-353, D1)", async () => {
    const lote = { query: async () => ({ rows: [{ tenant_id: "a" }] }) };
    const reactivados: string[] = [];
    const maquina = {
      pausarPorInactividade: async () => ({ pausadas: 0, ids: [], eventos: [] }),
      reactivarPausasVencidas: async (tenant: string) => {
        reactivados.push(tenant);
        return { pausadas: 1, ids: ["c"], eventos: ["e"] };
      },
    };
    assert.equal((await voltaDaInactividade(lote, maquina)).reactivadas, 0);
    assert.equal((await voltaDaInactividade(lote, maquina, false)).reactivadas, 0);
    assert.deepEqual(reactivados, []);
    assert.deepEqual(await voltaDaInactividade(lote, maquina, true), {
      tenants: 1,
      pausadas: 0,
      reactivadas: 1,
      eventos: 1,
      falhas: 0,
    });
    assert.deepEqual(reactivados, ["a"]);
    // A flag: so `ligada` a liga.
    assert.equal(prazoDaPausaLigado({}), false);
    assert.equal(prazoDaPausaLigado({ [VARIAVEL_DO_PRAZO_DA_PAUSA]: "sim" }), false);
    assert.equal(prazoDaPausaLigado({ [VARIAVEL_DO_PRAZO_DA_PAUSA]: " ligada " }), true);
    assert.equal(VARIAVEL_DO_PRAZO_DA_PAUSA, "KAMBA_PAUSA_COM_PRAZO");
  });
});

describe("KAM-343 — o que o cliente recebe a volta das passagens", () => {
  it("**a volta das passagens enfileira cada uma por passagem e por hora, e a falha de um tenant nao para os outros**", async () => {
    const lote = { query: async () => ({ rows: [{ tenant_id: "a" }, { tenant_id: "b" }, { tenant_id: "c" }] }) };
    const jobs: [string, Readonly<Record<string, unknown>>][] = [];
    const pedidos: unknown[][] = [];
    const agora = () => 10 * 3_600_000 + 5;
    const volta = await voltaDasPassagens(
      lote,
      async (tenant, sql, valores) => {
        if (tenant === "b") throw new Error("base em baixo");
        if (sql === SQL_HUMANO_SEM_PASSAGEM) {
          // KAM-343, decisao 6A: o prazo e o da passagem, contado da ultima mensagem do cliente.
          assert.deepEqual(valores.slice(0, 2), [tenant, new Date(agora() - PRAZO_DA_PASSAGEM_MS)]);
          return tenant === "c" ? [{ conversation_id: "v9" }] : [];
        }
        if (sql === SQL_AVISOS_PARADOS) {
          // KAM-475: os avisos guardados que ficaram parados.
          assert.deepEqual(valores.slice(0, 2), [tenant, new Date(agora() - PRAZO_DO_AVISO_PARADO_MS)]);
          assert.deepEqual(valores.slice(3), [new Date(agora() - PRAZO_DE_DESISTIR_MS)]);
          return tenant === "a" ? [{ conversation_id: "v1" }] : [];
        }
        assert.equal(sql, SQL_PASSAGENS_A_EXPIRAR);
        pedidos.push([...valores]);
        return tenant === "a" ? [{ handoff_id: "h1", orfa: false }, { handoff_id: "h2", orfa: true }] : [];
      },
      async (jobId, carga) => {
        jobs.push([jobId, carga]);
        return true;
      },
      agora,
    );
    assert.deepEqual(volta, { tenants: 3, passagens: 2, semPassagem: 1, avisosParados: 1, falhas: 1 });
    assert.deepEqual(jobs, [
      ["expirado:h1:10", { tenant_id: "a", handoff_id: "h1", orfa: false }],
      ["expirado:h2:10", { tenant_id: "a", handoff_id: "h2", orfa: true }],
      ["sem_passagem:v9:10", { tenant_id: "c", conversation_id: "v9", hora: 10 }],
    ]);
    // Os dois limites: 24 h para a expirada, 15 min para a orfa (decisao 4A).
    assert.deepEqual(pedidos[0]?.slice(0, 3), ["a", new Date(agora() - PRAZO_DA_PASSAGEM_MS), new Date(agora() - PRAZO_DA_ORFA_MS)]);
    assert.equal(PRAZO_DA_ORFA_MS, 15 * 60_000);
  });

  it("**o resolved que devolve a conversa ao bot avisa o cliente; o que nao muda o modo, nao** (decisao 1A)", async () => {
    const corpo = {
      event: "conversation_status_changed",
      conversation: { id: "cw-1", status: "resolved", custom_attributes: { handoffId: "h_abc" } },
    };
    const bd = { query: async () => ({ rows: [{ conversation_id: "conv-1" }] }) };
    for (const [mudou, modo, esperado] of [
      [true, "bot", 1],
      [false, "bot", 0],
      [true, "pausada", 0],
    ] as const) {
      const avisos: unknown[] = [];
      const passagem = passagemPelaMaquina({
        bd: bd as never,
        handoff: { receber: async () => ({ aceite: true }), openHandoff: async () => assert.fail("nao abre") } as never,
        maquina: { disparar: async () => ({ mudou, modo }) as never },
        aoVoltarAoBot: async (alvo) => {
          avisos.push(alvo);
        },
      });
      const tenant = "11111111-1111-4111-8111-111111111111";
      await passagem.receber(tenant, "s", corpo);
      assert.equal(avisos.length, esperado, `${mudou}/${modo}`);
      if (esperado === 1) assert.deepEqual(avisos[0], { tenantId: tenant, conversationId: "conv-1", handoffId: "h_abc" });
    }
  });
});
