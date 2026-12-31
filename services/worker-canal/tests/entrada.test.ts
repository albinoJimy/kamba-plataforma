/**
 * O processo de entrada do `worker-canal` (KAM-013).
 *
 * A decisão — explodir, registar, encaminhar, pôr em quarentena — é de
 * `@kamba/core-ts/entrada` e está provada lá. Aqui prova-se a **montagem**: que
 * o encaminhador do esqueleto recebe o que devia receber, que o `/metrics`
 * responde e que a sonda continua a responder.
 */

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { type AvisoDaMeta, KINDS_DE_GESTAO } from "@kamba/core-ts/avisos_meta";
import type { AvisoDeSincronizacao } from "@kamba/core-ts/coexistencia";
import { SQL_LER_DEFINICOES } from "@kamba/core-ts/definicoes";
import { sha256Hex, tratarCorpo } from "@kamba/core-ts/entrada";
import type { ClienteSql } from "@kamba/core-ts/entrada";

import {
  EncaminhadorDoCanal,
  EncaminhadorQueSoRegista,
  PORTA_POR_OMISSAO,
  ambienteDasChaves,
  criarApp,
  EntregaDoCanal,
  encaminhadorDaEntrada,
  identidadeDaEntrada,
  avisoPeloEnvio,
  maquinaDaEntrada,
  MSG_LOJA_INDISPONIVEL,
  mensagemEstatica,
  repeticaoPelaFila,
  gestaoPelaFila,
  ingestaoPelaFila,
} from "../src/entrada.ts";
import { CanalSemCredencialError } from "@kamba/core-ts/resposta";
import {
  SQL_CONTACTO_DA_CONVERSA,
  SQL_CONVERSA_PARA_MODO,
  SQL_EMITIR_MODE_CHANGED,
  SQL_MUDAR_MODO,
} from "@kamba/core-ts/modos";
import { SERVICE } from "../src/meta.ts";
import { ChavesDeIdentidadeEmFaltaError, Identidade, gerarChaveVersionada } from "@kamba/core-ts/identity";
import { METRICAS_DA_GUARDA, comTenant } from "@kamba/core-ts/tenant_guard";

const WABA = "109876543210987";

/** A base reduzida a «aceita e devolve um id novo». A dedup prova-se em core-ts. */
class BaseQueAceita implements ClienteSql {
  conta = 0;

  async query(sql: string): Promise<{ rows: Record<string, unknown>[] }> {
    if (sql.includes("INSERT INTO platform.inbound_events")) {
      this.conta += 1;
      return { rows: [{ id: `id-${this.conta}` }] };
    }
    return { rows: [] };
  }
}

function trabalhoDe(corpo: unknown) {
  const bytes = Buffer.from(JSON.stringify(corpo), "utf8");
  return {
    trabalho: { corpo: bytes.toString("base64"), recebidoEm: 0 },
    resumo: sha256Hex(new Uint8Array(bytes)),
  };
}

function mudanca(field: string, value: unknown): unknown {
  return { entry: [{ id: WABA, changes: [{ field, value }] }] };
}

describe("o encaminhador do esqueleto", () => {
  it("recebe uma mensagem pelo chr", async () => {
    const encaminhador = new EncaminhadorQueSoRegista();
    const { trabalho, resumo } = trabalhoDe(
      mudanca("messages", { messages: [{ id: "wamid.A", type: "text" }] }),
    );
    const resultado = await tratarCorpo(new BaseQueAceita(), trabalho, encaminhador, resumo);
    assert.deepEqual(resultado.destinos, ["chr"]);
    assert.equal(encaminhador.entregues.length, 1);
    assert.equal(encaminhador.entregues[0]?.kind, "message");
  });

  it("um estado chega pelo outbound e o historico pela ingestao", async () => {
    for (const [corpo, destino, kind] of [
      [
        mudanca("messages", { statuses: [{ id: "wamid.A", status: "read" }] }),
        "outbound",
        "statuses",
      ],
      [mudanca("history", { threads: [] }), "ingestao", "history"],
      [mudanca("account_update", { event: "PARTNER_ADDED" }), "gestao_de_canal", "account_update"],
    ] as const) {
      const encaminhador = new EncaminhadorQueSoRegista();
      const { trabalho, resumo } = trabalhoDe(corpo);
      const resultado = await tratarCorpo(new BaseQueAceita(), trabalho, encaminhador, resumo);
      assert.deepEqual(resultado.destinos, [destino], kind);
      assert.equal(encaminhador.entregues[0]?.kind, kind);
    }
  });

  it("nao entrega nada de um corpo que vai a quarentena", async () => {
    const encaminhador = new EncaminhadorQueSoRegista();
    const resultado = await tratarCorpo(
      new BaseQueAceita(),
      { corpo: Buffer.from("{nao e json", "utf8").toString("base64"), recebidoEm: 0 },
      encaminhador,
      "c".repeat(64),
    );
    assert.equal(resultado.emQuarentena, 1);
    assert.deepEqual(encaminhador.entregues, []);
  });
});

describe("KAM-441: o braco da gestao de canal", () => {
  const chr = {
    tratar: async () => {
      throw new Error("um aviso da Meta nao vai ao CHR");
    },
  } as unknown as ConstructorParameters<typeof EncaminhadorDoCanal>[0];
  const agora = new Date("2026-12-27T12:00:00.000Z");

  it("cada campo de gestao vai a fila com o conteudo e a conta, e mais nenhum", async () => {
    const recebidos: AvisoDaMeta[] = [];
    const encaminhador = new EncaminhadorDoCanal(chr, undefined, undefined, gestaoPelaFila(async (a) => void recebidos.push(a), () => agora));
    for (const campo of [...KINDS_DE_GESTAO, "history"]) {
      const { trabalho, resumo } = trabalhoDe(mudanca(campo, { event: "ALGO_NOVO" }));
      await tratarCorpo(new BaseQueAceita(), trabalho, encaminhador, resumo);
    }
    assert.deepEqual(recebidos.map((a) => a.kind), [...KINDS_DE_GESTAO]);
    for (const a of recebidos) assert.deepEqual([a.gestao.wabaId, a.recebidoEm], [WABA, agora.toISOString()]);
  });

  it("sem a flag, o aviso conta-se e mais nada; com a fila em baixo, o corpo repete-se", async () => {
    const { trabalho, resumo } = trabalhoDe(mudanca("account_update", { event: "PARTNER_REMOVED" }));
    const semFlag = new EncaminhadorDoCanal(chr);
    assert.deepEqual((await tratarCorpo(new BaseQueAceita(), trabalho, semFlag, resumo)).destinos, ["gestao_de_canal"]);
    assert.equal(semFlag.entregues.length, 1);
    const emBaixo = new EncaminhadorDoCanal(chr, undefined, undefined, gestaoPelaFila(async () => {
      throw new Error("fila em baixo");
    }));
    await assert.rejects(tratarCorpo(new BaseQueAceita(), trabalho, emBaixo, resumo), /fila em baixo/);
  });
});

describe("KAM-543: o braco da ingestao", () => {
  const chr = {} as unknown as ConstructorParameters<typeof EncaminhadorDoCanal>[0];
  const historico = mudanca("history", {
    metadata: { phone_number_id: "555" },
    history: [{ metadata: { progress: 100 }, threads: [{ id: "244900000001", messages: [{ text: { body: "segredo" } }] }] }],
  });

  it("os avisos da sincronizacao vao a fila com contagens, e nada do que trazem", async () => {
    const recebidos: AvisoDeSincronizacao[] = [];
    const encaminhador = new EncaminhadorDoCanal(chr, undefined, undefined, undefined, ingestaoPelaFila(async (a) => void recebidos.push(a)));
    const semNumero = mudanca("history", { history: [] });
    for (const c of [historico, semNumero, mudanca("smb_app_state_sync", { metadata: { phone_number_id: "555" }, state_sync: [{ type: "contact", contact: { phone_number: "244900000001" } }] })]) {
      const { trabalho, resumo } = trabalhoDe(c);
      await tratarCorpo(new BaseQueAceita(), trabalho, encaminhador, resumo);
    }
    const base = { ocorridoEm: null, completo: false, erros: [] };
    assert.deepEqual(recebidos, [
      { kind: "history", wabaId: WABA, phoneNumberId: "555", sincronizacao: { ...base, contactos: 0, mensagens: 1, completo: true } },
      { kind: "smb_app_state_sync", wabaId: WABA, phoneNumberId: "555", sincronizacao: { ...base, contactos: 1, mensagens: 0 } },
    ]);
  });

  it("com a fila em baixo, o corpo repete-se; sem o braco ligado, conta-se e mais nada", async () => {
    const { trabalho, resumo } = trabalhoDe(historico);
    const emBaixo = new EncaminhadorDoCanal(chr, undefined, undefined, undefined, ingestaoPelaFila(async () => {
      throw new Error("fila em baixo");
    }));
    await assert.rejects(tratarCorpo(new BaseQueAceita(), trabalho, emBaixo, resumo), /fila em baixo/);
    assert.deepEqual((await tratarCorpo(new BaseQueAceita(), trabalho, new EncaminhadorDoCanal(chr), resumo)).destinos, ["ingestao"]);
  });
});

describe("KAM-235: o braco outbound do encaminhador de producao", () => {
  const corpo = mudanca("messages", { statuses: [{ id: "wamid.A", status: "delivered" }] });

  it("um statuses vai ao estagio dos statuses, com o wamid e o estado, e nunca ao CHR", async () => {
    const recebidos: unknown[] = [];
    const chr = {
      tratar: async () => {
        throw new Error("um statuses nao vai ao CHR");
      },
    } as unknown as ConstructorParameters<typeof EncaminhadorDoCanal>[0];
    const encaminhador = new EncaminhadorDoCanal(chr, async (evento) => {
      recebidos.push(evento.estado);
    });
    const { trabalho, resumo } = trabalhoDe(corpo);
    const resultado = await tratarCorpo(new BaseQueAceita(), trabalho, encaminhador, resumo);
    assert.deepEqual(resultado.destinos, ["outbound"]);
    assert.deepEqual(recebidos, [{ wamid: "wamid.A", estado: "delivered", pricing: null }]);
    assert.equal(encaminhador.entregues.length, 1);
  });

  it("uma falha do estagio sobe, para o job repetir", async () => {
    const chr = {} as unknown as ConstructorParameters<typeof EncaminhadorDoCanal>[0];
    const encaminhador = new EncaminhadorDoCanal(chr, async () => {
      throw new Error("base em baixo");
    });
    const { trabalho, resumo } = trabalhoDe(corpo);
    await assert.rejects(tratarCorpo(new BaseQueAceita(), trabalho, encaminhador, resumo), /base em baixo/);
  });

  it("a montagem do processo: o tenant do canal, a escrita sob o contexto dele, e o aviso sem mensagem", async () => {
    const TENANT = "11111111-1111-4111-8111-111111111111";
    const pedidos: { sql: string; v: readonly unknown[] }[] = [];
    let existe = true;
    const bd = {
      async query(sql: string, v: readonly unknown[] = []) {
        pedidos.push({ sql, v });
        if (!existe || !sql.includes("platform.outbound_messages")) return { rows: [] };
        if (sql.includes("UPDATE")) return { rows: [{ id: "m1", estado_antes: "sent", state: "delivered", kind: "service" }] };
        return { rows: [{ id: "m1", state: "sent", kind: "service" }] };
      },
    };
    const resolvedor = {
      resolver: async (pnid: string) => ({
        resolvido: pnid === "pnid-ensaio" ? ({ contexto: { tenant_id: TENANT } } as never) : null,
        daCache: false,
      }),
    };
    const registos: Record<string, unknown>[] = [];
    const log = {
      info: (c: Record<string, unknown>) => registos.push(c),
      warn: (c: Record<string, unknown>) => registos.push(c),
    } as unknown as Parameters<typeof encaminhadorDaEntrada>[0]["log"];
    const chr = {} as unknown as Parameters<typeof encaminhadorDaEntrada>[0]["chr"];
    const encaminhador = encaminhadorDaEntrada({ chr, resolvedor, bd: bd as never, log });
    const corpoDoCanal = mudanca("messages", {
      metadata: { phone_number_id: "pnid-ensaio" },
      statuses: [{ id: "wamid.A", status: "delivered" }],
    });

    const { trabalho, resumo } = trabalhoDe(corpoDoCanal);
    await tratarCorpo(new BaseQueAceita(), trabalho, encaminhador, resumo);
    const contexto = pedidos.findIndex((p) => p.sql.includes("set_config('app.tenant_id'"));
    const escrita = pedidos.findIndex((p) => p.sql.includes("UPDATE platform.outbound_messages"));
    assert.ok(contexto >= 0 && escrita > contexto, "a escrita corre depois do contexto do tenant");
    assert.deepEqual(pedidos[contexto]!.v, [TENANT]);
    assert.deepEqual(pedidos[escrita]!.v.slice(0, 3), [TENANT, "wamid.A", "delivered"]);
    assert.ok(registos.some((r) => r.outcome === "estado_avancou"));

    // Um `statuses` antes da nossa escrita do `wamid`: o `Saida` avisa.
    existe = false;
    const outro = trabalhoDe(corpoDoCanal);
    await tratarCorpo(new BaseQueAceita(), outro.trabalho, encaminhador, outro.resumo);
    assert.ok(registos.some((r) => r.outcome === "status_sem_mensagem"), JSON.stringify(registos));
    assert.ok(registos.some((r) => r.outcome === "estado_nao_avancou"));
  });

  it("sem estagio, o braco conta e mais nada, como no esqueleto", async () => {
    const chr = {} as unknown as ConstructorParameters<typeof EncaminhadorDoCanal>[0];
    const encaminhador = new EncaminhadorDoCanal(chr);
    const { trabalho, resumo } = trabalhoDe(corpo);
    const resultado = await tratarCorpo(new BaseQueAceita(), trabalho, encaminhador, resumo);
    assert.deepEqual(resultado.destinos, ["outbound"]);
    assert.equal(encaminhador.entregues.length, 1);
  });
});

describe("as rotas do processo de entrada", () => {
  it("a sonda responde com o contrato do servico", async () => {
    const resposta = await criarApp().request("/healthz");
    assert.equal(resposta.status, 200);
    const corpo = (await resposta.json()) as { status: string; service: string };
    assert.equal(corpo.status, "ok");
    assert.equal(corpo.service, SERVICE);
  });

  it("o /metrics expoe as metricas DESTE processo, nao as do GWY", async () => {
    // Achado da revisão adversarial: servia-se aqui o `METRICAS` do GWY, que
    // este processo não incrementa — saíam `gwy_sig_fail 0` e
    // `inbound_queue_depth -1` permanentes (o segundo ao lado do valor real do
    // GWY, onde um alerta o lê e não dispara) e do trabalho que ele faz de
    // verdade não saía nada.
    const resposta = await criarApp().request("/metrics");
    assert.equal(resposta.status, 200);
    const texto = await resposta.text();
    for (const nome of [
      "inbound_events_total",
      "inbound_unrouted_total",
      "inbound_job_failed_total",
    ]) {
      assert.match(texto, new RegExp(`^# TYPE ${nome} counter$`, "m"), nome);
    }
    for (const nome of ["gwy_requests_total", "gwy_sig_fail", "inbound_queue_depth"]) {
      assert.equal(texto.includes(nome), false, `${nome} nao e deste processo`);
    }
  });

  it("a porta e a quarta do servico, distinta das do publicador e do consumidor", async () => {
    // 3011 é o publicador, 3012 o consumidor. Duas iguais faziam o segundo
    // processo morrer a arrancar, com `EADDRINUSE`.
    assert.equal(PORTA_POR_OMISSAO, 3013);
  });

  it("uma rota desconhecida nao responde 200", async () => {
    for (const caminho of ["/", "/wa/webhook", "/admin"]) {
      assert.notEqual((await criarApp().request(caminho)).status, 200, caminho);
    }
  });
});

describe("o ambiente das chaves de identidade (KAM-187)", () => {
  it("staging da um provedor de staging, e nao de dev", () => {
    // Era `prod ? prod : dev`: o `exigirAmbienteDoKeyProvider` comparava `staging`
    // com `dev` e o processo nao arrancava no compose de *staging*.
    assert.equal(ambienteDasChaves({ KAMBA_ENV: "staging" }), "staging");
    assert.equal(ambienteDasChaves({ KAMBA_ENV: " prod " }), "prod");
    assert.equal(ambienteDasChaves({ KAMBA_ENV: "dev" }), "dev");
  });

  it("um valor desconhecido nao vira staging nem prod", () => {
    // A recusa de um valor desconhecido e do `exigirAmbienteDoKeyProvider`, que
    // compara com o declarado; aqui so se prova que nao se promove nada.
    assert.equal(ambienteDasChaves({ KAMBA_ENV: "producao" }), "dev");
    assert.equal(ambienteDasChaves({}), "dev");
  });
});

describe("o arranque da identidade em prod (KAM-227; criterio 9 do KAM-008 emendado)", () => {
  const chave = (kid: string) => gerarChaveVersionada(kid);
  const completo = (): NodeJS.ProcessEnv => ({
    KAMBA_ENV: "prod",
    KAMBA_SECRET_PEPPER_CONTACT_HMAC: chave("p1"),
    KAMBA_SECRET_KEK_CONTACT_DEK: chave("k1"),
  });

  it("**arranca em prod**, com as chaves no ambiente do lancador (decisao do fundador, 2026-11-20)", async () => {
    assert.ok((await identidadeDaEntrada(completo())) instanceof Identidade);
  });

  it("sem o pepper ou sem a KEK, ou com um deles vazio, nao arranca, e nomeia o que falta", async () => {
    const casos: [string, string | undefined, string][] = [
      ["KAMBA_SECRET_PEPPER_CONTACT_HMAC", undefined, "pepper_contact_hmac"],
      ["KAMBA_SECRET_KEK_CONTACT_DEK", undefined, "kek_contact_dek"],
      ["KAMBA_SECRET_PEPPER_CONTACT_HMAC", "", "pepper_contact_hmac"],
      ["KAMBA_SECRET_KEK_CONTACT_DEK", "k1:curta", "kek_contact_dek"],
    ];
    for (const [variavel, valor, ref] of casos) {
      const env = completo();
      if (valor === undefined) delete env[variavel];
      else env[variavel] = valor;
      await assert.rejects(identidadeDaEntrada(env), (erro: unknown) => {
        if (!(erro instanceof ChavesDeIdentidadeEmFaltaError)) return false;
        assert.deepEqual(erro.refs, [ref]);
        return true;
      });
    }
  });
});

/** KAM-219: faz subir o contador da guarda pelo caminho real — um `comTenant` cuja base recusa o tecto. */
async function recusaNoTecto(): Promise<number> {
  const cliente = { async query() { return { rows: [] }; } };
  const erro = Object.assign(new Error("permission denied for table trust_level"), { code: "42501" });
  await assert.rejects(comTenant(cliente, "0b6f1d2e-3c4a-4b5c-8d6e-7f8091a2b3c4", async () => { throw erro; }));
  return METRICAS_DA_GUARDA.recusas();
}

describe("KAM-219: a recusa da base sobre o tecto", () => {
  it("o /metrics da entrada serve-a, com o valor do processo", async () => {
    const n = await recusaNoTecto();
    assert.ok(n >= 1);
    const texto = await (await criarApp().request("/metrics")).text();
    assert.match(texto, /^# TYPE tenant_guard_tecto_recusado_total counter$/m);
    assert.match(texto, new RegExp(`^tenant_guard_tecto_recusado_total ${n}$`, "m"));
  });
});

describe("KAM-327: a maquina de modos do processo", () => {
  const TENANT = "11111111-1111-4111-8111-111111111111";
  const CONVERSA = "44444444-4444-4444-8444-444444444444";

  it("o /metrics expoe as metricas da maquina e da coexistencia", async () => {
    const texto = await (await criarApp().request("/metrics")).text();
    // KAM-353: e a saida dos avisos (as desistencias e a janela fechada contam aqui).
    for (const nome of ["conv_mode_transitions_total", "conv_mode_rejected_total", "coex_echo_total", "outbound_window_closed_total"]) {
      assert.match(texto, new RegExp(`^# TYPE ${nome} counter$`, "m"), nome);
    }
    // KAM-622: a que o `envio_desistido_pela_graph` le.
    assert.match(texto, /^outbound_refused_total\{destino="cliente"\} \d+$/m);
  });

  it("a maquina do processo emite o mode_changed na transaccao da escrita, sem porta a dar", async () => {
    const feitas: string[] = [];
    const bd = {
      async query(sql: string, parametros?: readonly unknown[]) {
        feitas.push(sql);
        if (sql === SQL_CONTACTO_DA_CONVERSA) return { rows: [{ contact_id: "33333333-3333-4333-8333-333333333333" }] };
        if (sql === SQL_CONVERSA_PARA_MODO) return { rows: [{ mode: "bot", last_human_activity_at: null }] };
        if (sql === SQL_MUDAR_MODO) return { rows: [{ modo_antes: "bot", modo_depois: parametros?.[2] }] };
        if (sql === SQL_EMITIR_MODE_CHANGED) return { rows: [{ event_id: "e1" }] };
        return { rows: [] };
      },
    };
    const r = await maquinaDaEntrada(bd).disparar({ tenantId: TENANT, conversationId: CONVERSA }, "echo_do_dono");
    assert.equal(r.modo, "dono");
    assert.equal(r.eventoId, "e1");
    const emitiu = feitas.indexOf(SQL_EMITIR_MODE_CHANGED);
    assert.ok(emitiu > feitas.indexOf(SQL_MUDAR_MODO) && emitiu < feitas.lastIndexOf("COMMIT"));
  });

  it("KAM-425: so com a flag ligada e que o silencio do dono se le da loja", async () => {
    const ha31 = new Date(Date.now() - 31 * 60_000);
    const correr = async (env: Record<string, string>) => {
      const feitas: string[] = [];
      const bd = {
        async query(sql: string, parametros?: readonly unknown[]) {
          feitas.push(sql);
          if (sql === SQL_CONTACTO_DA_CONVERSA) return { rows: [{ contact_id: "33333333-3333-4333-8333-333333333333" }] };
          if (sql === SQL_CONVERSA_PARA_MODO) return { rows: [{ mode: "dono", last_human_activity_at: ha31 }] };
          if (sql === SQL_LER_DEFINICOES) return { rows: [{ chave: "atendimento.silencio_dono_min", versao: 1, valor: 60 }] };
          if (sql === SQL_MUDAR_MODO) return { rows: [{ modo_antes: "dono", modo_depois: parametros?.[2] }] };
          if (sql === SQL_EMITIR_MODE_CHANGED) return { rows: [{ event_id: "e1" }] };
          return { rows: [] };
        },
      };
      const m = maquinaDaEntrada(bd, undefined, env);
      const { modo } = await m.disparar({ tenantId: TENANT, conversationId: CONVERSA }, "cliente_escreveu");
      return { modo, leu: feitas.includes(SQL_LER_DEFINICOES) };
    };
    assert.deepEqual(await correr({}), { modo: "bot", leu: false });
    assert.deepEqual(await correr({ KAMBA_DEFINICOES_DA_LOJA: "ligada" }), { modo: "dono", leu: true });
  });

  it("o braco do dono passa cada entrega ao tratador do echo", async () => {
    const vistas: unknown[] = [];
    const entrega = new EntregaDoCanal(async () => {}, async (e) => vistas.push(e));
    const pedido = { wamid: "wamid.E" } as Parameters<EntregaDoCanal["dono"]>[0];
    await entrega.dono(pedido);
    assert.deepEqual(vistas, [pedido]);
    assert.equal(entrega.aoDono, 1);
  });
});

describe("avisoPeloEnvio (KAM-329)", () => {
  const destino = {
    tenantId: "t",
    contactId: "c",
    conversationId: "v",
    channelId: "ch",
    phoneNumberId: "p",
    idempotencyKey: "aviso:v:1",
  };

  it("leva os tres botoes com os titulos, sem passar pelo guarda do bot", async () => {
    const pedidos: unknown[] = [];
    const enviar = avisoPeloEnvio(async (pedido) => {
      pedidos.push(pedido);
      return { ok: true, id: "o-1", wamid: "wamid.X", kind: "service", repetido: false } as never;
    });
    assert.equal(await enviar(destino, { texto: "ola", botoes: ["continuar", "falar_com_a_loja", "saber_mais"] }), "wamid.X");
    const pedido = pedidos[0] as { corpo: unknown; doBot: boolean; idempotencyKey: string };
    assert.equal(pedido.doBot, false);
    assert.equal(pedido.idempotencyKey, "aviso:v:1");
    assert.deepEqual(pedido.corpo, {
      tipo: "botoes",
      texto: "ola",
      botoes: [
        { id: "continuar", titulo: "Continuar" },
        { id: "falar_com_a_loja", titulo: "Falar com a loja" },
        { id: "saber_mais", titulo: "Saber mais" },
      ],
    });
  });

  it("sem botoes sai texto; uma recusa e um canal sem credencial dao null; o resto levanta", async () => {
    let corpo: unknown;
    await avisoPeloEnvio(async (p) => {
      corpo = p.corpo;
      return { ok: true, id: "o-2", wamid: null, kind: "service", repetido: false } as never;
    })(destino, { texto: "ok", botoes: [] });
    assert.deepEqual(corpo, { tipo: "texto", texto: "ok" });
    const recusa = avisoPeloEnvio(async () => ({ ok: false, motivo: "STATE_REFUSED", codigo: null }) as never);
    assert.equal(await recusa(destino, { texto: "x", botoes: [] }), null);
    const semCredencial = avisoPeloEnvio(async () => {
      throw new CanalSemCredencialError("sem_segredo");
    });
    assert.equal(await semCredencial(destino, { texto: "x", botoes: [] }), null);
    // KAM-466: a linha já existia e a Meta nunca respondeu. Não se dá por enviado, e a repetição fica agendada.
    const repetido = (wamid: string | null) => avisoPeloEnvio(async () => ({ ok: true, id: "o-3", wamid, kind: "service", repetido: true }) as never);
    assert.equal(await repetido(null)(destino, { texto: "x", botoes: [] }), null);
    assert.equal(await repetido("wamid.Y")(destino, { texto: "x", botoes: [] }), "wamid.Y");
    const outro = avisoPeloEnvio(async () => {
      throw new Error("rede");
    });
    await assert.rejects(outro(destino, { texto: "x", botoes: [] }), /rede/);
  });
});

describe("KAM-343, criterio 11: a mensagem estatica de um tenant ou canal suspenso", () => {
  const resultado = (saida: string | null) =>
    ({
      desfecho: "estado_recusou",
      contexto: { tenant_id: "t-1", channel_id: "c-1" },
      decisao: null,
      saida,
      conversationId: "v-1",
      contactId: "k-1",
      invocacao: null,
      motivo: null,
    }) as never;
  const evento = { phoneNumberId: "pn-1" } as never;

  it("**sai uma vez por contacto e bloco de 24 h, com estatica e doBot false**", async () => {
    const pedidos: Record<string, unknown>[] = [];
    const enviar = async (p: Record<string, unknown>) => (pedidos.push(p), { ok: true, id: "o", wamid: "w", kind: "service", repetido: false });
    const saida = mensagemEstatica(enviar as never, undefined, () => 3 * 24 * 3_600_000 + 5);
    await saida(resultado("mensagem_estatica"), evento);
    assert.equal(pedidos.length, 1);
    assert.equal(pedidos[0]?.estatica, true);
    assert.equal(pedidos[0]?.doBot, false);
    assert.equal(pedidos[0]?.idempotencyKey, "estatica:k-1:3");
    assert.equal(pedidos[0]?.phoneNumberId, "pn-1");
    assert.deepEqual(pedidos[0]?.corpo, { tipo: "texto", texto: MSG_LOJA_INDISPONIVEL });
  });

  it("nada sai sem a saida estatica (a mensagem de teste, um tenant activo) nem sem conversa", async () => {
    const pedidos: unknown[] = [];
    const saida = mensagemEstatica((async (p: unknown) => (pedidos.push(p), { ok: true })) as never);
    await saida(resultado(null), evento);
    await saida(resultado("mensagem_de_teste"), evento);
    await saida({ ...(resultado("mensagem_estatica") as object), conversationId: null } as never, evento);
    assert.equal(pedidos.length, 0);
  });

  it("um canal sem credencial nao parte o job, e outra falha sobe", async () => {
    const semCredencial = mensagemEstatica((async () => {
      throw new CanalSemCredencialError("sem_segredo");
    }) as never);
    await semCredencial(resultado("mensagem_estatica"), evento);
    const outra = mensagemEstatica((async () => {
      throw new Error("rede");
    }) as never);
    await assert.rejects(outra(resultado("mensagem_estatica"), evento));
  });

  it("**o encaminhador passa o resultado do CHR a saida do estado**", async () => {
    const vistos: unknown[] = [];
    const chr = { tratar: async () => "o-resultado" } as unknown as ConstructorParameters<typeof EncaminhadorDoCanal>[0];
    const encaminhador = new EncaminhadorDoCanal(chr, undefined, async (r) => {
      vistos.push(r);
    });
    await encaminhador.chr({} as never);
    assert.deepEqual(vistos, ["o-resultado"]);
  });
});

describe("repeticaoPelaFila (KAM-343, criterio 8)", () => {
  it("**tres jobs com atraso, de uma vez, cada um com a sua chave e o corpo do Saida**", async () => {
    const jobs: { id: string; carga: Record<string, unknown>; atrasoMs: number | undefined }[] = [];
    const repetir = repeticaoPelaFila({
      enfileirar: async (id, carga, opcoes) => {
        jobs.push({ id, carga: { ...carga }, atrasoMs: opcoes?.atrasoMs });
        return true;
      },
    });
    await repetir(
      { tenantId: "t", contactId: "c", conversationId: "v", channelId: "ch", phoneNumberId: "p", idempotencyKey: "aviso:v:2:pausa" },
      { texto: "o aviso", botoes: ["continuar"] },
      [60_000, 300_000, 900_000],
      "v2",
    );
    assert.deepEqual(jobs.map((j) => [j.id, j.atrasoMs, j.carga.chave, j.carga.ultima]), [
      ["repeticao:1:aviso:v:2:pausa", 60_000, "aviso:v:2:r1:pausa", false],
      ["repeticao:2:aviso:v:2:pausa", 300_000, "aviso:v:2:r2:pausa", false],
      ["repeticao:3:aviso:v:2:pausa", 900_000, "aviso:v:2:r3:pausa", true],
    ]);
    assert.equal(jobs[0]?.carga.tenant_id, "t");
    assert.equal(jobs[0]?.carga.original, "aviso:v:2:pausa");
    assert.equal(jobs[0]?.carga.versao_do_aviso, "v2");
    assert.deepEqual(jobs[0]?.carga.corpo, { tipo: "botoes", texto: "o aviso", botoes: [{ id: "continuar", titulo: "Continuar" }] });
  });
});
