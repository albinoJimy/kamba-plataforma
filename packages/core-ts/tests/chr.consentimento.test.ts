/**
 * O `ConsentGate` na entrada do CHR (KAM-329, critérios 3 e 4).
 *
 * Duas peças, cada uma com o seu duplo:
 *
 * - o passo 5c do CHR: quem passa pelo gate (o cliente, em `bot` ou
 *   `pausada`), e o que o modo devolvido decide (o AGR, o dono, ou nada);
 * - o `consentimentoPelaMaquina`: a tradução da entrada, a pausa passada ao
 *   gate, e o `cliente_reactivou` **só** quando o gate autoriza em `pausada`.
 */

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  Chr,
  type ClienteDoChr,
  type ConsentimentoDoChr,
  type EntregaDoChr,
  MetricasDoChr,
  ResolvedorDeCanal,
  type BotaoComPessoa,
} from "../src/chr/index.ts";
import type { AgentInvocation } from "../src/chr/index.ts";
import type { Mensagem, Resultado } from "../src/consentimento/index.ts";
import type { Gatilho, Modo } from "../src/modos/index.ts";
import { BOTAO_DO_COLEGA, consentimentoPelaMaquina, entradaDoConsentimento } from "../src/modos/index.ts";
import { SQL_ASSISTENTE_PARADO, SQL_CONFIRMA_PAGAMENTOS, SQL_ESCOLHER_O_ASSISTENTE, SQL_GRAVAR_MENSAGEM_DO_WHATSAPP,
  SQL_PERGUNTA_PENDENTE } from "../src/chr/index.ts";
import { explodir } from "../src/entrada/explosao.ts";
import { BOTAO_DO_TEMPLATE_DE_RETOMA } from "../src/resposta/index.ts";
import { linhaDeCanal, mensagemDe } from "./apoio/chr-base-falsa.ts";

const TENANT = "11111111-1111-4111-8111-111111111111";
const CANAL = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const CONVERSA = "44444444-4444-4444-8444-444444444444";

class Canais implements ClienteDoChr {
  async query() {
    return { rows: [linhaDeCanal({ tenant_id: TENANT, channel_id: CANAL })] };
  }
}

/** A conversa abre no `modo` dado, e o contacto tem o `papel` dado. */
class Base implements ClienteDoChr {
  readonly modo: Modo;
  readonly papel: "cliente" | "dono";
  /** As instruções, por ordem (o texto gravado na `agent_messages`, a pergunta pendente). */
  readonly consultas: string[] = [];
  /** O `message_id` que a `SQL_PERGUNTA_PENDENTE` devolve, ou nenhum. */
  pendente: string | null = null;
  parado = false;
  confirma = false;
  constructor(modo: Modo, papel: "cliente" | "dono") {
    this.modo = modo;
    this.papel = papel;
  }
  valoresDaEscolha: readonly unknown[] = [];
  async query(sql: string, valores: readonly unknown[] = []) {
    this.consultas.push(sql);
    if (sql === SQL_ESCOLHER_O_ASSISTENTE) this.valoresDaEscolha = valores;
    if (sql === SQL_ASSISTENTE_PARADO) return { rows: [{ parado: this.parado }] };
    if (sql === SQL_CONFIRMA_PAGAMENTOS) return { rows: [{ confirma: this.confirma }] };
    if (sql === SQL_PERGUNTA_PENDENTE) {
      return { rows: this.pendente === null ? [] : [{ message_id: this.pendente }] };
    }
    if (sql.includes("INSERT INTO platform.conversations")) {
      return { rows: [{ id: CONVERSA, mode: this.modo }] };
    }
    if (/SELECT\s+papel\s+FROM\s+platform\.contacts/i.test(sql)) {
      return { rows: [{ papel: this.papel }] };
    }
    return { rows: [] };
  }
}

class Entrega implements EntregaDoChr {
  readonly aoAgr: AgentInvocation[] = [];
  aoDono = 0;
  /** O modo com que cada mensagem chegou ao dono: o espelho no Chatwoot lê-o. */
  readonly modos: (Modo | null)[] = [];
  readonly botoes: (string | undefined)[] = [];
  async agr(invocacao: AgentInvocation): Promise<void> {
    this.aoAgr.push(invocacao);
  }
  async dono(entrega: Parameters<EntregaDoChr["dono"]>[0]): Promise<void> {
    this.aoDono += 1;
    this.modos.push(entrega.modo);
    this.botoes.push(entrega.mensagem?.botao);
  }
}

function montar(
  modo: Modo,
  papel: "cliente" | "dono",
  resposta: { invocaAgr: boolean; modo: Modo; retoma?: boolean },
  loja: { paragem: boolean; parado: boolean } = { paragem: false, parado: false },
  continuarEscrito = false,
) {
  const mudos: Parameters<BotaoComPessoa>[0][] = [];
  const pedidos: Parameters<ConsentimentoDoChr>[0][] = [];
  const entrega = new Entrega();
  const bd = new Base(modo, papel);
  bd.parado = loja.parado;
  const chr = new Chr({
    resolvedor: new ResolvedorDeCanal(new Canais()),
    contacto: async () => ({ contactId: "c-1" }),
    entrega,
    quarentena: async () => {},
    metricas: new MetricasDoChr(),
    comTenant: async (_t, trabalho) => trabalho(bd),
    // Em `pausada` o `cliente_escreveu` não muda nada: devolve o modo lido.
    modos: async () => modo,
    consentimento: async (p) => {
      pedidos.push(p);
      return resposta;
    },
    paragem: loja.paragem,
    continuarEscrito,
    botaoComPessoa: async (toque) => {
      mudos.push(toque);
    },
  });
  return { chr, entrega, pedidos, bd, mudos };
}

const toque = (botao: string) => mensagemDe({ eventKey: "wamid.T", waType: "interactive", botao, hora: "2026-12-10T09:01:00.000Z" });
const TEXTO = mensagemDe({ texto: "tem arroz?", hora: "2026-12-10T09:00:00.000Z" });

describe("a pergunta do primeiro contacto nao se perde (KAM-343, decisao 5A)", () => {
  const CONTINUAR = mensagemDe({
    eventKey: "wamid.CONT",
    waType: "interactive",
    botao: "continuar",
    hora: "2026-12-10T09:01:00.000Z",
  });

  it("**o texto barrado pelo gate fica guardado antes do aviso**", async () => {
    const { chr, bd } = montar("bot", "cliente", { invocaAgr: false, modo: "bot" });
    assert.equal((await chr.tratar(TEXTO)).desfecho, "barrado_pelo_consentimento");
    assert.equal(bd.consultas.filter((s) => s === SQL_GRAVAR_MENSAGEM_DO_WHATSAPP).length, 1);
  });

  it("**depois do «Continuar», o AGR responde a pergunta pendente, e nao ao toque**", async () => {
    const { chr, entrega, bd } = montar("bot", "cliente", { invocaAgr: true, modo: "bot", retoma: true });
    bd.pendente = "99999999-9999-4999-8999-999999999999";
    assert.equal((await chr.tratar(CONTINUAR)).desfecho, "encaminhado");
    const inv = entrega.aoAgr[0]!;
    assert.equal(inv.message_id, bd.pendente);
    assert.equal(inv.type, "text");
    assert.equal(inv.botao, undefined);
    assert.equal(inv.wamid, "wamid.CONT");
  });

  it("sem pergunta pendente, o «Continuar» chega ao AGR como toque, como antes", async () => {
    const { chr, entrega } = montar("bot", "cliente", { invocaAgr: true, modo: "bot", retoma: true });
    await chr.tratar(CONTINUAR);
    assert.equal(entrega.aoAgr[0]?.botao, "continuar");
    assert.equal(entrega.aoAgr[0]?.message_id, undefined);
  });

  it("um texto autorizado nao procura pergunta pendente, nem um «Continuar» barrado", async () => {
    const a = montar("bot", "cliente", { invocaAgr: true, modo: "bot" });
    await a.chr.tratar(TEXTO);
    assert.ok(!a.bd.consultas.includes(SQL_PERGUNTA_PENDENTE));
    const b = montar("bot", "cliente", { invocaAgr: false, modo: "bot" });
    await b.chr.tratar(CONTINUAR);
    assert.ok(!b.bd.consultas.includes(SQL_PERGUNTA_PENDENTE));
    // Um «Continuar» que nao desbloqueou nada agora (o segundo, ou um antigo): nao retoma.
    const c = montar("bot", "cliente", { invocaAgr: true, modo: "bot", retoma: false });
    c.bd.pendente = "99999999-9999-4999-8999-999999999999";
    await c.chr.tratar(CONTINUAR);
    assert.ok(!c.bd.consultas.includes(SQL_PERGUNTA_PENDENTE));
    assert.equal(c.entrega.aoAgr[0]?.botao, "continuar");
  });
});

describe("a escolha de continuar com o assistente (KAM-620)", () => {
  it("**so o toque em «Continuar», em `bot` e com o assistente a responder, fica guardado**", async () => {
    const casos: [string, ReturnType<typeof montar>, ReturnType<typeof mensagemDe>, number][] = [
      ["o toque em bot", montar("bot", "cliente", { invocaAgr: true, modo: "bot" }), toque("continuar"), 1],
      ["outro botao", montar("bot", "cliente", { invocaAgr: true, modo: "bot" }), toque("saber_mais"), 0],
      ["barrado: o assistente nao lhe responde", montar("bot", "cliente", { invocaAgr: false, modo: "bot" }), toque("continuar"), 0],
      ["o dono", montar("bot", "dono", { invocaAgr: true, modo: "bot" }), toque("continuar"), 0],
      ["um texto", montar("bot", "cliente", { invocaAgr: true, modo: "bot" }), TEXTO, 0],
      ["em pausa, a transicao ja cancela a passagem", montar("pausada", "cliente", { invocaAgr: true, modo: "bot" }), toque("continuar"), 0],
      ["com o assistente parado ninguem lhe responde", montar("bot", "cliente", { invocaAgr: true, modo: "bot" }, { paragem: true, parado: true }), toque("continuar"), 0],
    ];
    for (const [nome, { chr, bd }, evento, vezes] of casos) {
      await chr.tratar(evento);
      assert.equal(bd.consultas.filter((s) => s === SQL_ESCOLHER_O_ASSISTENTE).length, vezes, nome);
    }
  });

  it("**um toque repetido pela fila guarda a hora do toque, e nao a da repeticao**", async () => {
    const { chr, bd } = montar("bot", "cliente", { invocaAgr: true, modo: "bot" });
    const hora = "2026-12-10T09:01:00.000Z";
    await chr.tratar(mensagemDe({ eventKey: "wamid.R", waType: "interactive", botao: "continuar", hora }));
    assert.deepEqual(bd.valoresDaEscolha, [TENANT, CONVERSA, new Date(hora)]);
  });
});

describe("o assistente parado por falta de pagamento (KAM-534)", () => {
  const PARADA = { paragem: true, parado: true };
  const AUTORIZA = { invocaAgr: true, modo: "bot" } as const;

  it("**o cliente não recebe nada: nem o AGR corre, nem sai o aviso, nem se guarda o texto**", async () => {
    const { chr, entrega, pedidos, bd } = montar("bot", "cliente", AUTORIZA, PARADA);
    const r = await chr.tratar(TEXTO);
    assert.deepEqual([r.desfecho, r.saida, r.conversationId], ["assistente_parado", null, CONVERSA]);
    assert.deepEqual([entrega.aoAgr.length, entrega.aoDono, pedidos.length], [0, 0, 0]);
    assert.ok(!bd.consultas.includes(SQL_GRAVAR_MENSAGEM_DO_WHATSAPP));
  });

  it("o «PARAR» vale na mesma", async () => {
    const { chr, pedidos } = montar("bot", "cliente", { invocaAgr: false, modo: "pausada" }, PARADA);
    assert.equal((await chr.tratar(mensagemDe({ texto: "Parar" }))).desfecho, "entregue_ao_dono");
    assert.deepEqual(pedidos.map((p) => p.assistenteParado), [true]);
  });

  it("em pausa não sai o aviso, que prometia uma resposta; com o dono ou um colega a conversa segue", async () => {
    for (const modo of ["pausada", "dono", "humano"] as const) {
      const { chr, entrega, pedidos } = montar(modo, "cliente", { invocaAgr: false, modo }, PARADA);
      assert.equal((await chr.tratar(TEXTO)).desfecho, "entregue_ao_dono", modo);
      assert.deepEqual([entrega.aoDono, pedidos.length], [1, 0], modo);
    }
  });

  it("o dono continua a escrever ao assistente: confirma pagamentos do que já se vendeu", async () => {
    const { chr, entrega } = montar("bot", "dono", AUTORIZA, PARADA);
    assert.equal((await chr.tratar(TEXTO)).desfecho, "encaminhado");
    assert.equal(entrega.aoAgr.length, 1);
  });

  it("os botões de uma encomenda já feita passam, e os outros não; em pausa também não", async () => {
    for (const [botao, modo, desfecho] of [
      ["falta:pedir_reembolso:9b2d", "bot", "encaminhado"],
      ["dia:K-1042:2027-01-20:manha", "bot", "encaminhado"],
      ["enc:K-1042", "bot", "encaminhado"],
      ["corr:aceitar:9b2d", "bot", "encaminhado"],
      ["paguei:9b2d", "bot", "encaminhado"],
      [BOTAO_DO_COLEGA, "bot", "encaminhado"],
      ["refazer:K-1042", "bot", "assistente_parado"],
      ["confirm:9b2d", "bot", "assistente_parado"],
      ["menu:comprar", "bot", "assistente_parado"],
      ["falta:pedir_reembolso:9b2d", "pausada", "entregue_ao_dono"],
    ] as const) {
      const passagem = modo === "bot" ? AUTORIZA : ({ invocaAgr: false, modo } as const);
      const { chr } = montar(modo, "cliente", passagem, PARADA);
      assert.equal((await chr.tratar(mensagemDe({ waType: "interactive", texto: null, botao }))).desfecho, desfecho, `${botao} ${modo}`);
    }
  });

  it("a segunda pessoa que confirma pagamentos continua a escrever ao assistente (KAM-605)", async () => {
    const { chr, bd } = montar("bot", "cliente", AUTORIZA, PARADA);
    bd.confirma = true;
    assert.equal((await chr.tratar(TEXTO)).desfecho, "encaminhado");
  });

  it("os botões do aviso, que um toque numa encomenda pode abrir, chegam ao gate; nenhum acorda o assistente (KAM-605)", async () => {
    for (const [botao, passagem, desfecho] of [
      ["continuar", AUTORIZA, "assistente_parado"],
      ["saber_mais", { invocaAgr: false, modo: "bot" }, "barrado_pelo_consentimento"],
      ["falar_com_a_loja", { invocaAgr: false, modo: "humano" }, "entregue_ao_dono"],
    ] as const) {
      const { chr, pedidos, entrega } = montar("bot", "cliente", passagem, PARADA);
      assert.equal((await chr.tratar(mensagemDe({ waType: "interactive", texto: null, botao }))).desfecho, desfecho, botao);
      assert.deepEqual([pedidos.length, entrega.aoAgr.length], [1, 0], botao);
    }
  });

  it("uma loja que paga responde; e com a flag desligada nem se pergunta", async () => {
    const paga = montar("bot", "cliente", AUTORIZA, { paragem: true, parado: false });
    assert.equal((await paga.chr.tratar(TEXTO)).desfecho, "encaminhado");
    const desligada = montar("bot", "cliente", AUTORIZA, { paragem: false, parado: true });
    assert.equal((await desligada.chr.tratar(TEXTO)).desfecho, "encaminhado");
    assert.ok(!desligada.bd.consultas.includes(SQL_ASSISTENTE_PARADO));
  });
});

describe("o passo 5c do CHR (KAM-329)", () => {
  it("o cliente em `bot`: o gate barra e o AGR nao recebe nada", async () => {
    const { chr, entrega, pedidos } = montar("bot", "cliente", { invocaAgr: false, modo: "bot" });
    const r = await chr.tratar(TEXTO);
    assert.equal(r.desfecho, "barrado_pelo_consentimento");
    assert.equal(entrega.aoAgr.length, 0);
    assert.equal(entrega.aoDono, 0);
    assert.equal(pedidos.length, 1);
    assert.equal(pedidos[0]?.texto, "tem arroz?");
    assert.equal(pedidos[0]?.hora, "2026-12-10T09:00:00.000Z");
    assert.equal(pedidos[0]?.modo, "bot");
  });

  it("o cliente em `bot` com o gate a autorizar: o AGR recebe", async () => {
    const { chr, entrega } = montar("bot", "cliente", { invocaAgr: true, modo: "bot" });
    assert.equal((await chr.tratar(TEXTO)).desfecho, "encaminhado");
    assert.equal(entrega.aoAgr.length, 1);
  });

  it("o dono nao passa pelo gate", async () => {
    const { chr, entrega, pedidos } = montar("bot", "dono", { invocaAgr: false, modo: "bot" });
    await chr.tratar(TEXTO);
    assert.equal(pedidos.length, 0);
    assert.equal(entrega.aoAgr.length, 1);
  });

  it("«Falar com a loja»: o modo devolvido leva a mensagem ao dono e nao ao AGR", async () => {
    const { chr, entrega } = montar("bot", "cliente", { invocaAgr: false, modo: "humano" });
    assert.equal((await chr.tratar(TEXTO)).desfecho, "entregue_ao_dono");
    assert.equal(entrega.aoAgr.length, 0);
    assert.equal(entrega.aoDono, 1);
  });

  it("em `pausada`, a reactivacao devolve a conversa a `bot` e o AGR recebe esta mensagem", async () => {
    const { chr, entrega, pedidos } = montar("pausada", "cliente", { invocaAgr: true, modo: "bot" });
    assert.equal((await chr.tratar(TEXTO)).desfecho, "encaminhado");
    assert.equal(pedidos[0]?.modo, "pausada");
    assert.equal(entrega.aoAgr.length, 1);
  });

  it("**o «Continuar» do template `retomar_conversa` reactiva a `pausada` como o do aviso** (KAM-354)", async () => {
    // A resposta rápida de um template chega como `type: "button"` (INDÍCIO, mede-se em staging).
    const { eventos } = explodir(
      {
        object: "whatsapp_business_account",
        entry: [
          {
            id: "waba-1",
            changes: [
              {
                field: "messages",
                value: {
                  metadata: { phone_number_id: "pnid-1" },
                  messages: [
                    {
                      id: "wamid.TPL",
                      from_user_id: "bsuid-1",
                      type: "button",
                      button: { payload: BOTAO_DO_TEMPLATE_DE_RETOMA, text: "Continuar" },
                    },
                  ],
                },
              },
            ],
          },
        ],
      },
      "a".repeat(64),
    );
    const { chr, entrega, pedidos } = montar("pausada", "cliente", { invocaAgr: true, modo: "bot" });
    assert.equal((await chr.tratar(eventos[0]!)).desfecho, "encaminhado");
    assert.equal(pedidos[0]?.modo, "pausada");
    assert.equal(pedidos[0]?.botao, "continuar");
    assert.equal(entrega.aoAgr.length, 1);
  });

  it("em `pausada` sem reactivacao, a mensagem vai ao dono, como antes", async () => {
    const { chr, entrega } = montar("pausada", "cliente", { invocaAgr: false, modo: "pausada" });
    assert.equal((await chr.tratar(TEXTO)).desfecho, "entregue_ao_dono");
    assert.equal(entrega.aoAgr.length, 0);
  });

  it("**em `pausada`, «continuar» escrito vale o botao, e so a palavra exacta** (KAM-635)", async () => {
    const escrever = async (texto: string, ligada = true, modo: Modo = "pausada") => {
      const m = montar(modo, "cliente", { invocaAgr: true, modo: "bot", retoma: true }, undefined, ligada);
      m.bd.pendente = "m-pendente";
      await m.chr.tratar(mensagemDe({ texto, hora: "2026-12-10T09:00:00.000Z" }));
      return m;
    };
    for (const texto of ["continuar", " Continuar! ", "CONTINUAR."]) {
      const { pedidos, entrega, bd } = await escrever(texto);
      assert.equal(pedidos[0]?.botao, "continuar", texto);
      assert.equal(pedidos[0]?.texto, null, texto);
      // A palavra nao se grava: gravada, era ela a pergunta pendente, e nao a que o cliente fez.
      assert.equal(bd.consultas.includes(SQL_GRAVAR_MENSAGEM_DO_WHATSAPP), false, texto);
      assert.equal(entrega.aoAgr[0]?.message_id, "m-pendente", texto);
    }
    for (const texto of ["quero continuar", "continuar a compra", "sim", "ok", "continue"]) {
      const { pedidos } = await escrever(texto);
      assert.equal(pedidos[0]?.botao, null, texto);
      assert.equal(pedidos[0]?.texto, texto);
    }
    // Desligada (`prod`, ate ao parecer), ou fora da pausa (o primeiro aviso), e texto como outro.
    assert.equal((await escrever("continuar", false)).pedidos[0]?.botao, null);
    assert.equal((await escrever("continuar", true, "bot")).pedidos[0]?.botao, null);
  });

  it("**um botao do aviso tocado com uma pessoa a responder tem resposta, e o colega ve-o** (KAM-635)", async () => {
    for (const modo of ["humano", "dono"] as const) {
      for (const botao of ["continuar", "falar_com_a_loja", "saber_mais", BOTAO_DO_COLEGA]) {
        const { chr, mudos, entrega, pedidos } = montar(modo, "cliente", { invocaAgr: true, modo: "bot" });
        await chr.tratar(toque(botao));
        assert.equal(pedidos.length, 0);
        assert.equal(mudos.length, 1, `${modo} ${botao}`);
        assert.equal(mudos[0]?.conversationId, CONVERSA);
        assert.equal(entrega.botoes[0], botao);
      }
      const outro = montar(modo, "cliente", { invocaAgr: true, modo: "bot" });
      await outro.chr.tratar(toque("produto_7"));
      await outro.chr.tratar(TEXTO);
      assert.equal(outro.mudos.length, 0);
    }
    const dono = montar("humano", "dono", { invocaAgr: true, modo: "bot" });
    await dono.chr.tratar(toque("continuar"));
    assert.equal(dono.mudos.length, 0);
    // O toque que acabou de passar a conversa ja tem a resposta da passagem.
    const agora = montar("pausada", "cliente", { invocaAgr: false, modo: "humano" });
    await agora.chr.tratar(toque("falar_com_a_loja"));
    assert.equal(agora.mudos.length, 0);
  });

  it("em `humano` e `dono` o gate nao corre, salvo o «PARAR»", async () => {
    for (const modo of ["humano", "dono"] as const) {
      const { chr, pedidos } = montar(modo, "cliente", { invocaAgr: true, modo: "bot" });
      await chr.tratar(TEXTO);
      assert.equal(pedidos.length, 0, modo);
    }
  });

  it("**o «PARAR» com um colega ou o dono a responder passa pelo gate e pausa** (KAM-343)", async () => {
    for (const modo of ["humano", "dono"] as const) {
      const { chr, entrega, pedidos } = montar(modo, "cliente", { invocaAgr: false, modo: "pausada" });
      const r = await chr.tratar(mensagemDe({ texto: "PARAR", hora: "2026-12-10T09:00:00.000Z" }));
      assert.equal(pedidos.length, 1, modo);
      assert.equal(pedidos[0]?.modo, modo);
      assert.equal(r.desfecho, "entregue_ao_dono");
      assert.equal(entrega.aoAgr.length, 0);
      // Com um colega, entrega-se em `humano`, para o espelho o levar ao Chatwoot (achado 1
      // da revisão da fase 4a); com o dono, no modo que fica.
      assert.deepEqual(entrega.modos, [modo === "humano" ? "humano" : "pausada"], modo);
    }
  });
});

/** O resultado do gate, só com o que o adaptador lê. */
function resultado(troca: Partial<Resultado>): Resultado {
  return {
    accao: "seguir",
    invocaAgr: false,
    passaAHumano: false,
    pausaAConversa: false,
    mensagens: 0,
    registou: false,
    versao: "v1",
    estado: "valido",
    ...troca,
  };
}

function adaptador(r: Resultado, modoDepois: Modo = "bot") {
  const tratados: { mensagem: Mensagem; emPausa: boolean | undefined }[] = [];
  const disparados: Gatilho[] = [];
  const porta = consentimentoPelaMaquina({
    gate: () => ({
      tratar: async (mensagem: Mensagem, opcoes?: { readonly emPausa?: boolean }) => {
        tratados.push({ mensagem, emPausa: opcoes?.emPausa });
        return r;
      },
    }),
    maquina: {
      disparar: async (_alvo, gatilho) => {
        disparados.push(gatilho);
        return { resposta: { tipo: "transita", para: modoDepois }, modo: modoDepois, mudou: true, ganhou: true, eventoId: "e-1" };
      },
    },
  });
  return { porta, tratados, disparados };
}

const PEDIDO = {
  tenantId: TENANT,
  contactId: "c-1",
  conversationId: CONVERSA,
  channelId: CANAL,
  phoneNumberId: "pnid-1",
  wamid: "wamid.AAA",
  hora: "2026-12-10T09:00:00.000Z",
  botao: null,
  texto: "ola",
} as const;

describe("o consentimentoPelaMaquina (KAM-329, criterio 4)", () => {
  it("a entrada: um botao do aviso, um botao alheio, um texto, nada", () => {
    assert.deepEqual(entradaDoConsentimento("continuar", null), { tipo: "botao", id: "continuar" });
    assert.deepEqual(entradaDoConsentimento("produto_7", null), { tipo: "outro" });
    assert.deepEqual(entradaDoConsentimento(null, "PARAR"), { tipo: "texto", texto: "PARAR" });
    assert.deepEqual(entradaDoConsentimento(null, null), { tipo: "outro" });
  });

  it("**em `pausada`, o «Falar com um colega» abre a passagem fora do gate, sem prova** (KAM-343, decisao 3A)", async () => {
    const pedidos: unknown[] = [];
    const tratados: unknown[] = [];
    const porta = consentimentoPelaMaquina({
      gate: () => ({
        tratar: async (m: Mensagem) => {
          tratados.push(m);
          return resultado({});
        },
      }),
      maquina: { disparar: async () => Promise.reject(new Error("nao devia disparar")) },
      colega: async (...a) => {
        pedidos.push(a);
      },
    });
    const r = await porta({ ...PEDIDO, modo: "pausada", botao: BOTAO_DO_COLEGA, texto: null });
    assert.deepEqual(r, { invocaAgr: false, modo: "humano" });
    // O gate nao corre: nao ha aviso nem prova de um aviso que o cliente nao viu.
    assert.deepEqual(tratados, []);
    assert.deepEqual(pedidos, [
      [
        TENANT,
        CONVERSA,
        "humano",
        { contactId: "c-1", wamid: PEDIDO.wamid, channelId: CANAL, phoneNumberId: "pnid-1", pedido: "colega" },
      ],
    ]);
    assert.equal(BOTAO_DO_COLEGA, "falar_com_humano");
  });

  it("em `bot`, o «Falar com um colega» e do assistente: o gate decide, e o botao e `outro`", async () => {
    const colega: unknown[] = [];
    const tratados: Mensagem[] = [];
    const porta = consentimentoPelaMaquina({
      gate: () => ({
        tratar: async (m: Mensagem) => {
          tratados.push(m);
          return resultado({ invocaAgr: true });
        },
      }),
      maquina: { disparar: async () => Promise.reject(new Error("nao devia disparar")) },
      colega: async (...a) => {
        colega.push(a);
      },
    });
    assert.deepEqual(await porta({ ...PEDIDO, modo: "bot", botao: BOTAO_DO_COLEGA, texto: null }), {
      invocaAgr: true,
      modo: "bot",
      retoma: false,
    });
    assert.deepEqual(colega, []);
    assert.deepEqual(tratados[0]?.entrada, { tipo: "outro" });
    assert.deepEqual(entradaDoConsentimento(BOTAO_DO_COLEGA, null), { tipo: "outro" });
  });

  it("em `bot` passa o que o gate decide e nao dispara nada", async () => {
    const { porta, tratados, disparados } = adaptador(resultado({ invocaAgr: true }));
    assert.deepEqual(await porta({ ...PEDIDO, modo: "bot" }), { invocaAgr: true, modo: "bot", retoma: false });
    assert.equal(tratados[0]?.emPausa, false);
    assert.equal(tratados[0]?.mensagem.hora, PEDIDO.hora);
    assert.deepEqual(disparados, []);
  });

  it("em `pausada` com o gate a autorizar dispara `cliente_reactivou`, e so ai", async () => {
    const sim = adaptador(resultado({ accao: "registar_e_seguir", invocaAgr: true, registou: true }));
    assert.deepEqual(await sim.porta({ ...PEDIDO, modo: "pausada", botao: "continuar", texto: null }), {
      invocaAgr: true,
      modo: "bot",
      retoma: true,
    });
    assert.equal(sim.tratados[0]?.emPausa, true);
    assert.deepEqual(sim.disparados, ["cliente_reactivou"]);

    const nao = adaptador(resultado({ accao: "enviar_aviso", mensagens: 1 }));
    assert.deepEqual(await nao.porta({ ...PEDIDO, modo: "pausada" }), { invocaAgr: false, modo: "pausada" });
    assert.deepEqual(nao.disparados, []);
  });

  it("uma reactivacao que a maquina nao fez nao invoca o AGR", async () => {
    const { porta } = adaptador(resultado({ invocaAgr: true }), "pausada");
    assert.deepEqual(await porta({ ...PEDIDO, modo: "pausada" }), { invocaAgr: false, modo: "pausada", retoma: false });
  });

  it("**a retoma da pergunta so quando este «Continuar» gravou o consentimento** (KAM-343, decisao 5A)", async () => {
    const gravou = adaptador(resultado({ accao: "registar_e_seguir", invocaAgr: true, registou: true }));
    assert.equal((await gravou.porta({ ...PEDIDO, modo: "bot", botao: "continuar", texto: null })).retoma, true);
    // A prova ja existia (corrida, ou repeticao do job): nao retoma outra vez.
    const repetido = adaptador(resultado({ accao: "registar_e_seguir", invocaAgr: true, registou: false }));
    assert.equal((await repetido.porta({ ...PEDIDO, modo: "bot", botao: "continuar", texto: null })).retoma, false);
  });

  it("«Falar com a loja» e «PARAR» devolvem o modo que o gate pediu", async () => {
    assert.deepEqual(await adaptador(resultado({ passaAHumano: true })).porta({ ...PEDIDO, modo: "bot" }), {
      invocaAgr: false,
      modo: "humano",
    });
    assert.deepEqual(await adaptador(resultado({ pausaAConversa: true })).porta({ ...PEDIDO, modo: "bot" }), {
      invocaAgr: false,
      modo: "pausada",
    });
  });
});
