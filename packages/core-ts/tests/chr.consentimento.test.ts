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
} from "../src/chr/index.ts";
import type { AgentInvocation } from "../src/chr/index.ts";
import type { Mensagem, Resultado } from "../src/consentimento/index.ts";
import type { Gatilho, Modo } from "../src/modos/index.ts";
import { BOTAO_DO_COLEGA, consentimentoPelaMaquina, entradaDoConsentimento } from "../src/modos/index.ts";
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
  constructor(modo: Modo, papel: "cliente" | "dono") {
    this.modo = modo;
    this.papel = papel;
  }
  async query(sql: string) {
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
  async agr(invocacao: AgentInvocation): Promise<void> {
    this.aoAgr.push(invocacao);
  }
  async dono(): Promise<void> {
    this.aoDono += 1;
  }
}

function montar(
  modo: Modo,
  papel: "cliente" | "dono",
  resposta: { invocaAgr: boolean; modo: Modo },
) {
  const pedidos: Parameters<ConsentimentoDoChr>[0][] = [];
  const entrega = new Entrega();
  const bd = new Base(modo, papel);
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
  });
  return { chr, entrega, pedidos };
}

const TEXTO = mensagemDe({ texto: "tem arroz?", hora: "2026-12-10T09:00:00.000Z" });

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

  it("em `pausada` sem reactivacao, a mensagem vai ao dono, como antes", async () => {
    const { chr, entrega } = montar("pausada", "cliente", { invocaAgr: false, modo: "pausada" });
    assert.equal((await chr.tratar(TEXTO)).desfecho, "entregue_ao_dono");
    assert.equal(entrega.aoAgr.length, 0);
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

  it("**em `pausada`, o «Falar com um colega» do assistente e o «Falar com a loja»** (KAM-343, decisao 3A)", () => {
    // Em pausa o AGR nao corre: o botao abre a passagem pelo gate, sem o aviso.
    assert.deepEqual(entradaDoConsentimento(BOTAO_DO_COLEGA, null, true), { tipo: "botao", id: "falar_com_a_loja" });
    // Em `bot` e do assistente: segue para o AGR, que abre a passagem com o resumo.
    assert.deepEqual(entradaDoConsentimento(BOTAO_DO_COLEGA, null), { tipo: "outro" });
    assert.equal(BOTAO_DO_COLEGA, "falar_com_humano");
  });

  it("em `bot` passa o que o gate decide e nao dispara nada", async () => {
    const { porta, tratados, disparados } = adaptador(resultado({ invocaAgr: true }));
    assert.deepEqual(await porta({ ...PEDIDO, modo: "bot" }), { invocaAgr: true, modo: "bot" });
    assert.equal(tratados[0]?.emPausa, false);
    assert.equal(tratados[0]?.mensagem.hora, PEDIDO.hora);
    assert.deepEqual(disparados, []);
  });

  it("em `pausada` com o gate a autorizar dispara `cliente_reactivou`, e so ai", async () => {
    const sim = adaptador(resultado({ accao: "registar_e_seguir", invocaAgr: true, registou: true }));
    assert.deepEqual(await sim.porta({ ...PEDIDO, modo: "pausada", botao: "continuar", texto: null }), {
      invocaAgr: true,
      modo: "bot",
    });
    assert.equal(sim.tratados[0]?.emPausa, true);
    assert.deepEqual(sim.disparados, ["cliente_reactivou"]);

    const nao = adaptador(resultado({ accao: "enviar_aviso", mensagens: 1 }));
    assert.deepEqual(await nao.porta({ ...PEDIDO, modo: "pausada" }), { invocaAgr: false, modo: "pausada" });
    assert.deepEqual(nao.disparados, []);
  });

  it("uma reactivacao que a maquina nao fez nao invoca o AGR", async () => {
    const { porta } = adaptador(resultado({ invocaAgr: true }), "pausada");
    assert.deepEqual(await porta({ ...PEDIDO, modo: "pausada" }), { invocaAgr: false, modo: "pausada" });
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
