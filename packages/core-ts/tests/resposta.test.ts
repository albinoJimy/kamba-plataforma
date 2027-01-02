/**
 * A resposta do AGR, do lado de quem a entrega (KAM-224), sem base.
 *
 * O que aqui se mede é a **forma**: o *payload* que se aceita, o canal que cada
 * consumidor aplica, o `Pedido` que sai para o Outbound e o caminho da ligação
 * do `Saida`. A semântica contra o PostgreSQL e o `GraphFalso` — a RLS, a
 * reentrega e a DLQ — está em `tests_bd/resposta.bd.test.ts`.
 *
 * **O duplo da base lê o texto da instrução**: decide pelo `canal = 'whatsapp'`
 * e pelo `entregue_at IS NULL` escritos no SQL, e não pelos argumentos. Sem o
 * predicado do canal no texto, a resposta do painel saía pelo WhatsApp e o
 * ensaio fica vermelho.
 */

import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { describe, it } from "node:test";

import { Adiar } from "../src/eventos/consumo.ts";
import type { Envelope } from "../src/eventos/envelope.ts";
import { SQL_CONVERSA_PARA_MODO } from "../src/modos/consultas.ts";
import { SQL_ESTADO_PARA_ENVIO } from "../src/avisos_meta/consultas.ts";
import { SQL_ENFILEIRAR, SQL_JANELA, SQL_TEMPLATE } from "../src/outbound/consultas.ts";
import { corpoDaMeta } from "../src/outbound/cliente.ts";
import { MAXIMO_DA_IMAGEM, type CorpoDeTemplate, type Pedido, type Resultado } from "../src/outbound/contrato.ts";
import { ObjectoInexistenteError, criarStorageFake } from "../src/storage/index.ts";
import {
  ArteRecusadaError,
  ArteSemLeitorError,
  CANAIS_DA_RESPOSTA,
  CanalSemCredencialError,
  ReenvioAdiadoError,
  RespostaInexistenteError,
  RespostaInvalidaError,
  SQL_ESTADO_DO_ENVIO,
  SQL_AVISOS_AO_DONO_POR_DAR,
  SQL_MARCAR_ENTREGUE,
  SQL_RESPOSTA_DO_PAINEL,
  SQL_RESPOSTA_DO_WHATSAPP,
  TIPO_DA_RESPOSTA,
  ESPERA_DA_RECUSA_DO_CONTEUDO_S,
  ESPERA_DO_REENVIO_S,
  arteDoSto,
  botoesDaLinha,
  chaveDaArte,
  TEXTO_DO_BOTAO_DA_LOCALIZACAO,
  chaveDaImagem,
  chaveDaLocalizacao,
  chaveDoReenvio,
  decidirEnvio,
  templateDaLinha,
  efeitoDoOutbound,
  efeitoDoPainel,
  envioPeloSaida,
  exigirJpeg,
  lerResposta,
  listaDaLinha,
  templateDeRetoma,
  VARIAVEL_DO_TEMPLATE_DE_RETOMA,
  type DesfechoDaResposta,
} from "../src/resposta/index.ts";

const TENANT = "3f1c2a9e-0d4b-4e55-9a7c-1b2c3d4e5f60";
const OUTRO = "9e8d7c6b-5a4f-4e3d-8c2b-1a0f9e8d7c6b";
const CONTACTO = "2b3c4d5e-6f70-4182-93a4-b5c6d7e8f901";
const CONVERSA = "7a2b3c4d-5e6f-4a1b-8c2d-3e4f5a6b7c8d";
const CANAL = "5c6d7e8f-9a0b-4c1d-8e2f-3a4b5c6d7e8f";

interface Linha {
  reply_id: string;
  tenant: string;
  conversa: string;
  canal: string;
  chave: string;
  texto: string;
  botoes: unknown;
  template_nome: string | null;
  template_parametros: unknown;
  media_ref: string | null;
  lista: unknown;
  lista_titulo: string | null;
  pede_localizacao: boolean;
  turno_iniciado_em: Date | null;
  entregue_at: Date | null;
  validade_ate: Date | null;
}

/** As linhas da `agent_replies`, e as instruções que chegaram. */
class BaseFalsa {
  readonly linhas: Linha[] = [];
  readonly instrucoes: string[] = [];
  /** A linha do Outbound por chave, para o `repetido`: o estado, ou a linha inteira. */
  readonly envios = new Map<string, string | Record<string, unknown>>();
  /** O que se pediu para os avisos ao dono que não saíram (KAM-434). */
  readonly avisosAoDono: unknown[][] = [];

  nova(sobrepor: Partial<Linha> = {}): Linha {
    const linha: Linha = {
      reply_id: randomUUID(),
      tenant: TENANT,
      conversa: CONVERSA,
      canal: "whatsapp",
      chave: "wamid.ensaio:0",
      texto: "Temos em stock.",
      botoes: [],
      template_nome: null,
      template_parametros: [],
      media_ref: null,
      lista: null,
      lista_titulo: null,
      pede_localizacao: false,
      turno_iniciado_em: new Date("2026-11-19T11:59:58Z"),
      entregue_at: null,
      validade_ate: null,
      ...sobrepor,
    };
    this.linhas.push(linha);
    return linha;
  }

  async query(sql: string, p: readonly unknown[] = []): Promise<{ rows: Record<string, unknown>[]; rowCount: number }> {
    this.instrucoes.push(sql);
    const [tenant, replyId, conversa] = p as string[];
    // Cada predicado so vale se estiver no texto da instrucao: sem o
    // `r.conversation_id = $3`, o `reply_id` de outra conversa casava.
    const daConversa = /conversation_id = \$3/.test(sql);
    const casa = (l: Linha) =>
      l.tenant === tenant && l.reply_id === replyId && (!daConversa || l.conversa === conversa);
    if (sql === SQL_ESTADO_DO_ENVIO) {
      const estado = this.envios.get(`${tenant}|${String(replyId)}`);
      // O duplo só devolve o `wamid` e o `error_code` se o SQL os pedir.
      const pede = /\bwamid\b/.test(sql) && /\berror_code\b/.test(sql);
      const linha = typeof estado === "string" ? { state: estado } : estado;
      const rows =
        linha === undefined
          ? []
          : [pede ? linha : { state: linha["state"] }];
      return { rows, rowCount: rows.length };
    }
    if (sql === SQL_RESPOSTA_DO_WHATSAPP || sql === SQL_RESPOSTA_DO_PAINEL) {
      const canal = sql.includes("r.canal = 'whatsapp'") ? "whatsapp" : sql.includes("r.canal = 'painel'") ? "painel" : null;
      const rows = this.linhas
        .filter((l) => casa(l) && (canal === null || l.canal === canal))
        .map((l) => ({
          reply_id: l.reply_id,
          chave: l.chave,
          contact_id: CONTACTO,
          conversation_id: l.conversa,
          texto: l.texto,
          botoes: l.botoes,
          // So com as colunas no texto da instrucao (KAM-221): sem elas, a
          // resposta de *template* saia como texto e o ensaio fica vermelho.
          ...(sql.includes("r.template_nome, r.template_parametros")
            ? { template_nome: l.template_nome, template_parametros: l.template_parametros }
            : {}),
          // KAM-246: a chave da arte so com a coluna no texto da instrucao.
          ...(sql.includes("r.media_ref") ? { media_ref: l.media_ref } : {}),
          // KAM-375: a lista e o titulo do botao so com as colunas no texto.
          ...(sql.includes("r.lista, r.lista_titulo") ? { lista: l.lista, lista_titulo: l.lista_titulo } : {}),
          // KAM-395: só com a coluna no texto da instrução.
          ...(sql.includes("r.pede_localizacao") ? { pede_localizacao: l.pede_localizacao } : {}),
          turno_iniciado_em: l.turno_iniciado_em,
          entregue_at: l.entregue_at,
          // KAM-438: só com a coluna no texto da instrução.
          ...(sql.includes("r.validade_ate") ? { validade_ate: l.validade_ate } : {}),
          channel_id: CANAL,
          phone_number_id: "109876543210987",
        }));
      return { rows, rowCount: rows.length };
    }
    if (sql === SQL_MARCAR_ENTREGUE) {
      const so = sql.includes("entregue_at IS NULL");
      const alvo = this.linhas.filter((l) => casa(l) && (!so || l.entregue_at === null));
      for (const l of alvo) l.entregue_at = new Date();
      return { rows: [], rowCount: alvo.length };
    }
    if (sql === SQL_AVISOS_AO_DONO_POR_DAR) {
      this.avisosAoDono.push([...p]);
      return { rows: [], rowCount: 1 };
    }
    throw new Error(`instrucao sem semantica no duplo: ${sql.slice(0, 60)}`);
  }
}

function envelope(payload: Record<string, unknown>, tenant = TENANT, tipo = TIPO_DA_RESPOSTA): Envelope {
  const agora = new Date().toISOString();
  return {
    id: randomUUID(),
    tipo,
    versao: 1,
    tenant_id: tenant,
    ocorrido_em: agora,
    registado_em: agora,
    produtor: "ensaio",
    agregado: { tipo: "conversation", id: CONVERSA, seq: 1 },
    correlacao_id: null,
    causa_id: null,
    trace_id: null,
    classe_pii: "P0",
    finalidades: ["atendimento"],
    payload,
  } as Envelope;
}

function payload(linha: Linha, sobrepor: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    reply_id: linha.reply_id,
    thread_id: `${linha.tenant}:${CONTACTO}`,
    conversation_id: linha.conversa,
    contact_id: CONTACTO,
    canal: linha.canal,
    ...sobrepor,
  };
}

/** O Outbound visto pelo efeito: guarda os pedidos e devolve o resultado dado. */
function outbound(resultado: Resultado = { ok: true, id: "m1", wamid: "w1", kind: "service", repetido: false }) {
  const pedidos: Pedido[] = [];
  return {
    pedidos,
    enviar: async (pedido: Pedido): Promise<Resultado> => {
      pedidos.push(pedido);
      return resultado;
    },
  };
}

/** O Outbound que devolve, por ordem, os resultados dados; o último repete-se. */
function outboundEmSequencia(...resultados: (Resultado | Error)[]) {
  const pedidos: Pedido[] = [];
  return {
    pedidos,
    enviar: async (pedido: Pedido): Promise<Resultado> => {
      pedidos.push(pedido);
      const r = resultados[Math.min(pedidos.length, resultados.length) - 1]!;
      if (r instanceof Error) throw r;
      return r;
    },
  };
}

const ENVIADO: Resultado = { ok: true, id: "m1", wamid: "w1", kind: "service", repetido: false };
const REPETIDO: Resultado = { ok: true, id: "m1", wamid: null, kind: "service", repetido: true };

describe("lerResposta", () => {
  const base = { reply_id: randomUUID(), conversation_id: CONVERSA, contact_id: CONTACTO };

  it("aceita o payload do contrato, com o tenant do envelope", () => {
    const lido = lerResposta(TENANT, { ...base, thread_id: `${TENANT}:${CONTACTO}`, canal: "painel" });
    assert.equal(lido.canal, "painel");
    assert.equal(lido.threadId, `${TENANT}:${CONTACTO}`);
  });

  it("recusa um canal desconhecido, e não o trata como WhatsApp", () => {
    for (const canal of ["sms", "", null, undefined, "WHATSAPP"]) {
      assert.throws(
        () => lerResposta(TENANT, { ...base, thread_id: `${TENANT}:${CONTACTO}`, canal }),
        RespostaInvalidaError,
      );
    }
  });

  it("recusa um thread_id de outro tenant ou de outro contacto", () => {
    for (const thread of [`${OUTRO}:${CONTACTO}`, `${TENANT}:${randomUUID()}`, "x"]) {
      assert.throws(() => lerResposta(TENANT, { ...base, thread_id: thread, canal: "whatsapp" }), RespostaInvalidaError);
    }
  });

  it("recusa identificadores que não são uuid e um payload que não é objecto", () => {
    assert.throws(
      () => lerResposta(TENANT, { ...base, reply_id: "1; DROP", thread_id: `${TENANT}:${CONTACTO}`, canal: "whatsapp" }),
      RespostaInvalidaError,
    );
    for (const bruto of [null, [], "ola", 3]) assert.throws(() => lerResposta(TENANT, bruto), RespostaInvalidaError);
  });

  it("os canais são os dois do contrato", () => {
    assert.deepEqual([...CANAIS_DA_RESPOSTA], ["whatsapp", "painel"]);
  });
});

describe("botoesDaLinha", () => {
  it("lê a lista do jsonb, como objecto ou como texto", () => {
    const pares = [{ id: "falar_com_humano", titulo: "Falar com um colega" }];
    assert.deepEqual(botoesDaLinha(pares), pares);
    assert.deepEqual(botoesDaLinha(JSON.stringify(pares)), pares);
    assert.deepEqual(botoesDaLinha([]), []);
  });

  it("recusa um botão sem título ou sem id", () => {
    for (const mau of [[{ id: "x" }], [{ titulo: "x" }], [{ id: "", titulo: "x" }], {}, [null]]) {
      assert.throws(() => botoesDaLinha(mau), RespostaInvalidaError);
    }
  });
});

describe("listaDaLinha (KAM-375)", () => {
  const linhas = [
    { id: "opt:SKU-100", titulo: "Camisa Azul", descricao: "preço sob consulta" },
    { id: "opt:SKU-200", titulo: "Vestido" },
  ];

  it("sem lista nem titulo é null; com os dois lê as linhas, do jsonb ou do texto", () => {
    assert.equal(listaDaLinha(null, null), null);
    assert.equal(listaDaLinha(undefined, undefined), null);
    assert.deepEqual(listaDaLinha(linhas, "Ver opções"), { titulo: "Ver opções", linhas });
    assert.deepEqual(listaDaLinha(JSON.stringify(linhas), "Ver opções"), { titulo: "Ver opções", linhas });
    // Os tectos contam caracteres, como o Python: 24 letras acentuadas cabem.
    const acentos = [{ id: "opt:A", titulo: "ç".repeat(24) }];
    assert.deepEqual(listaDaLinha(acentos, "Ver opções")?.linhas, acentos);
  });

  it("recusa a lista sem titulo, o titulo sem lista, zero ou onze linhas e a linha sem forma", () => {
    const onze = Array.from({ length: 11 }, (_, n) => ({ id: `qty:${n + 1}`, titulo: String(n + 1) }));
    for (const [lista, titulo] of [
      [linhas, null],
      [null, "Ver opções"],
      [[], "Ver opções"],
      [onze, "Ver opções"],
      [[{ id: "opt:A" }], "Ver opções"],
      [[{ id: "", titulo: "A" }], "Ver opções"],
      [[{ id: "opt:A", titulo: "A", descricao: 3 }], "Ver opções"],
      [linhas, ""],
      [linhas, "x".repeat(21)],
      [[{ id: "opt:A", titulo: "x".repeat(25) }], "Ver opções"],
      [[{ id: "opt:A", titulo: "A", descricao: "" }], "Ver opções"],
      [[{ id: "opt:A", titulo: "A", descricao: "x".repeat(73) }], "Ver opções"],
      [[{ id: "o".repeat(201), titulo: "A" }], "Ver opções"],
      [[{ id: "opt:A", titulo: "A" }, { id: "opt:A", titulo: "B" }], "Ver opções"],
      ["{nao e json", "Ver opções"],
    ] as const) {
      assert.throws(() => listaDaLinha(lista, titulo), RespostaInvalidaError);
    }
  });
});

describe("templateDaLinha", () => {
  it("sem nome é texto livre; com nome leva os valores pela ordem", () => {
    assert.equal(templateDaLinha(null, []), null);
    assert.equal(templateDaLinha(undefined, undefined), null);
    assert.deepEqual(templateDaLinha("orcamento_pronto", ["ORC-ABCDEFGH"]), {
      nome: "orcamento_pronto",
      parametros: ["ORC-ABCDEFGH"],
    });
  });

  it("recusa parâmetros sem nome, um parâmetro que não é texto e um nome vazio", () => {
    for (const [nome, parametros] of [
      [null, ["x"]],
      ["orcamento_pronto", [3]],
      ["orcamento_pronto", "x"],
      ["", []],
    ] as const) {
      assert.throws(() => templateDaLinha(nome, parametros), RespostaInvalidaError);
    }
  });
});

describe("efeitoDoOutbound", () => {
  it("uma resposta de template sai como template, com os valores e o idioma base (KAM-221)", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova({ template_nome: "orcamento_pronto", template_parametros: ["ORC-ABCDEFGH"] });
    const saida = outbound({ ok: true, id: "m1", wamid: "w1", kind: "utility", repetido: false });
    const desfechos: DesfechoDaResposta[] = [];
    await efeitoDoOutbound(saida.enviar, { aoTratar: (d) => desfechos.push(d) })(bd, envelope(payload(linha)));
    assert.deepEqual(saida.pedidos[0]!.corpo, {
      tipo: "template",
      nome: "orcamento_pronto",
      idioma: "pt_PT",
      parametros: ["ORC-ABCDEFGH"],
    });
    assert.equal(saida.pedidos[0]!.idempotencyKey, linha.chave);
    assert.notEqual(linha.entregue_at, null);
    assert.deepEqual(desfechos, ["enviada"]);
  });

  it("um aviso do pedido leva o botão do catálogo, com o número do pedido (KAM-553)", async () => {
    for (const [nome, parametros, botao] of [
      ["order_paid", ["7K2M9QXR"], "enc:7K2M9QXR"],
      ["payment_reference_issued", ["7K2M9QXR", "12 500 Kz", "30/12/2026 às 18h00"], "pagar:7K2M9QXR"],
      ["order_expired", ["7K2M9QXR, PED1D000 e mais 2"], "falar_com_humano"],
    ] as const) {
      const bd = new BaseFalsa();
      const saida = outbound({ ok: true, id: "m1", wamid: "w1", kind: "utility", repetido: false });
      await efeitoDoOutbound(saida.enviar)(bd, envelope(payload(bd.nova({ template_nome: nome, template_parametros: [...parametros] }))));
      assert.deepEqual(saida.pedidos.map((p) => p.corpo), [{ tipo: "template", nome, idioma: "pt_PT", parametros: [...parametros], botoes: [botao] }]);
    }
  });

  it("um aviso escrito com a flag desligada não sai com outros valores, e fica por dar (KAM-553)", async () => {
    // Os quatro da referência são a entidade, a referência, o valor e o prazo: a mensagem tem três.
    for (const [nome, parametros] of [
      ["order_paid", []],
      ["payment_reference_issued", ["09999", "999 000 123", "24 500 Kz", "03/12/2026 às 14h30"]],
    ] as const) {
      const bd = new BaseFalsa();
      const linha = bd.nova({ template_nome: nome, template_parametros: [...parametros], chave: `agr_vendedor:${randomUUID()}:notificar_dono` });
      const saida = outbound();
      const desfechos: string[] = [];
      await efeitoDoOutbound(saida.enviar, { aoTratar: (d, m) => desfechos.push(`${d}:${m}`) })(bd, envelope(payload(linha)));
      assert.deepEqual([saida.pedidos, linha.entregue_at, desfechos], [[], null, ["recusada:TEMPLATE_NOT_APPROVED"]]);
      assert.equal(bd.avisosAoDono.length, 1, "alguém tem de saber que não saiu");
    }
  });

  it("o texto recusado com a janela fechada não troca para template: fica recusada (KAM-221)", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova({ chave: "orcamento:q1:1700000000000000" });
    const saida = outbound({ ok: false, motivo: "WINDOW_CLOSED", codigo: null });
    const desfechos: string[] = [];
    await efeitoDoOutbound(saida.enviar, { aoTratar: (d, m) => desfechos.push(`${d}:${m}`) })(bd, envelope(payload(linha)));
    // Um pedido so, e de texto: quem reemite com o *template* e o AGR.
    assert.equal(saida.pedidos.length, 1);
    assert.equal(saida.pedidos[0]!.corpo.tipo, "texto");
    assert.equal(linha.entregue_at, null);
    assert.deepEqual(desfechos, ["recusada:WINDOW_CLOSED"]);
  });

  it("um aviso ao dono que não saiu fica por dar, e só volta a sair com a certeza de que não chegou (KAM-434)", async () => {
    const casos = [
      [{ ok: false, motivo: "WINDOW_CLOSED", codigo: null }, true, "janela_fechada"],
      [{ ok: false, motivo: "GUARD_REFUSED", codigo: null }, true, "calado_no_envio"],
      [{ ok: false, motivo: "NOT_ALLOWED", codigo: null }, false, "nao_saiu"],
    ] as const;
    for (const [desfecho, volta, porque] of casos) {
      for (const sufixo of ["", ":volta-2"]) {
        const bd = new BaseFalsa();
        const linha = bd.nova({ chave: `agr_vendedor:${randomUUID()}:notificar_dono${sufixo}` });
        await efeitoDoOutbound(outbound(desfecho as never).enviar)(bd, envelope(payload(linha)));
        assert.deepEqual(bd.avisosAoDono, [[TENANT, linha.reply_id, volta, porque]]);
        assert.equal(linha.entregue_at, null);
      }
    }
  });

  it("um envio ambíguo ao dono fica por avisar e não se repete (KAM-434)", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova({ chave: `agr_vendedor:${randomUUID()}:notificar_dono` });
    bd.envios.set(`${TENANT}|${linha.chave}`, "ambiguous");
    const saida = outbound({ ok: true, id: "m1", wamid: null, kind: "service", repetido: true } as never);
    await efeitoDoOutbound(saida.enviar)(bd, envelope(payload(linha)));
    assert.equal(saida.pedidos.length, 1);
    assert.deepEqual(bd.avisosAoDono, [[TENANT, linha.reply_id, false, "nao_saiu"]]);
  });

  it("envia a resposta do WhatsApp uma vez, com a chave do turno, e marca-a entregue", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova({ botoes: [{ id: "falar_com_humano", titulo: "Falar com um colega" }] });
    const saida = outbound();
    const desfechos: DesfechoDaResposta[] = [];
    await efeitoDoOutbound(saida.enviar, { aoTratar: (d) => desfechos.push(d) })(bd, envelope(payload(linha)));
    assert.equal(saida.pedidos.length, 1);
    const pedido = saida.pedidos[0]!;
    assert.equal(pedido.tenantId, TENANT);
    assert.equal(pedido.idempotencyKey, "wamid.ensaio:0");
    assert.equal(pedido.channelId, CANAL);
    assert.equal(pedido.phoneNumberId, "109876543210987");
    assert.equal(pedido.doBot, true);
    assert.deepEqual(pedido.turnoIniciadoEm, new Date("2026-11-19T11:59:58Z"));
    assert.deepEqual(pedido.corpo, {
      tipo: "botoes",
      texto: "Temos em stock.",
      botoes: [{ id: "falar_com_humano", titulo: "Falar com um colega" }],
    });
    assert.notEqual(linha.entregue_at, null);
    assert.deepEqual(desfechos, ["enviada"]);
  });

  it("uma resposta com lista sai como corpo de lista, com o titulo do botao (KAM-375)", async () => {
    const bd = new BaseFalsa();
    const linhas = [
      { id: "opt:SKU-100", titulo: "Camisa Azul", descricao: "preço sob consulta" },
      { id: "opt:SKU-200", titulo: "Vestido" },
    ];
    const linha = bd.nova({ texto: "Escolha uma opção.", lista: linhas, lista_titulo: "Ver opções" });
    const saida = outbound();
    await efeitoDoOutbound(saida.enviar)(bd, envelope(payload(linha)));
    assert.deepEqual(saida.pedidos[0]!.corpo, {
      tipo: "lista",
      texto: "Escolha uma opção.",
      titulo: "Ver opções",
      linhas,
    });
    assert.notEqual(linha.entregue_at, null);
  });

  it("uma lista com botões não sai: o consumidor não escolhe entre dois corpos (KAM-375)", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova({
      lista: [{ id: "opt:A", titulo: "A" }],
      lista_titulo: "Ver opções",
      botoes: [{ id: "falar_com_humano", titulo: "Falar com um colega" }],
    });
    const saida = outbound();
    await assert.rejects(efeitoDoOutbound(saida.enviar)(bd, envelope(payload(linha))), RespostaInvalidaError);
    assert.equal(saida.pedidos.length, 0);
    assert.equal(linha.entregue_at, null);
  });

  it("a pergunta da morada sai como texto, e o botão da localização a seguir (KAM-505)", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova({ texto: "Onde é a entrega?", pede_localizacao: true });
    const saida = outbound();
    const desfechos: string[] = [];
    await efeitoDoOutbound(saida.enviar, { aoTratar: (d) => desfechos.push(d) })(bd, envelope(payload(linha)));
    assert.deepEqual(
      saida.pedidos.map((p) => [p.idempotencyKey, p.corpo, p.doBot]),
      [
        [linha.chave, { tipo: "texto", texto: "Onde é a entrega?" }, true],
        [chaveDaLocalizacao(linha.chave), { tipo: "localizacao", texto: TEXTO_DO_BOTAO_DA_LOCALIZACAO }, true],
      ],
    );
    assert.notEqual(linha.entregue_at, null);
    assert.deepEqual(desfechos, ["enviada", "localizacao_enviada"]);
  });

  it("um botão da localização que não sai não adia a pergunta, nem a deixa por entregar (KAM-505)", async () => {
    for (const motivo of ["SEND_FAILED", "RATE_LIMITED", "GUARD_REFUSED"] as const) {
      const bd = new BaseFalsa();
      const linha = bd.nova({ pede_localizacao: true });
      const recusado: Resultado = { ok: false, motivo, codigo: motivo === "SEND_FAILED" ? 131009 : null, esperarS: 0 };
      const saida = outboundEmSequencia(ENVIADO, recusado);
      const desfechos: string[] = [];
      await efeitoDoOutbound(saida.enviar, { aoTratar: (d) => desfechos.push(d) })(bd, envelope(payload(linha)));
      assert.equal(saida.pedidos.length, 2, motivo);
      assert.notEqual(linha.entregue_at, null);
      assert.deepEqual(desfechos, ["enviada", "localizacao_nao_enviada"]);
    }
  });

  it("um erro no envio do botão da localização não desfaz a entrega da pergunta (KAM-505)", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova({ pede_localizacao: true });
    const saida = outboundEmSequencia(ENVIADO, new Error("a base recusou"));
    const desfechos: string[] = [];
    await efeitoDoOutbound(saida.enviar, { aoTratar: (d) => desfechos.push(d) })(bd, envelope(payload(linha)));
    assert.notEqual(linha.entregue_at, null);
    assert.deepEqual(desfechos, ["enviada", "localizacao_nao_enviada"]);
  });

  it("sem a pergunta, o botão da localização não sai sozinho (KAM-505)", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova({ pede_localizacao: true });
    const saida = outbound({ ok: false, motivo: "GUARD_REFUSED", codigo: null, esperarS: 0 });
    await efeitoDoOutbound(saida.enviar)(bd, envelope(payload(linha)));
    assert.equal(saida.pedidos.length, 1);
    assert.equal(linha.entregue_at, null);
  });

  it("um pedido de localização com outro corpo, ou comprido de mais, não sai (KAM-395)", async () => {
    for (const mais of [
      { botoes: [{ id: "falar_com_humano", titulo: "Falar com um colega" }] },
      { lista: [{ id: "opt:A", titulo: "A" }], lista_titulo: "Ver opções" },
      { texto: "x".repeat(1025) },
    ]) {
      const bd = new BaseFalsa();
      const linha = bd.nova({ pede_localizacao: true, ...mais });
      const saida = outbound();
      await assert.rejects(efeitoDoOutbound(saida.enviar)(bd, envelope(payload(linha))), RespostaInvalidaError);
      assert.equal(saida.pedidos.length, 0);
    }
  });

  it("sem botões, o corpo é texto livre; sem início do turno, o pedido não o inventa", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova({ turno_iniciado_em: null });
    const saida = outbound();
    await efeitoDoOutbound(saida.enviar)(bd, envelope(payload(linha)));
    assert.deepEqual(saida.pedidos[0]!.corpo, { tipo: "texto", texto: "Temos em stock." });
    assert.equal("turnoIniciadoEm" in saida.pedidos[0]!, false);
  });

  it("uma resposta do painel não sai pelo WhatsApp, nem se lê", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova({ canal: "painel" });
    const saida = outbound();
    const desfechos: DesfechoDaResposta[] = [];
    await efeitoDoOutbound(saida.enviar, { aoTratar: (d) => desfechos.push(d) })(bd, envelope(payload(linha)));
    assert.equal(saida.pedidos.length, 0);
    assert.deepEqual(bd.instrucoes, []);
    assert.deepEqual(desfechos, ["de_outro_canal"]);
  });

  it("um evento que diz whatsapp sobre uma linha do painel não encontra linha", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova({ canal: "painel" });
    const saida = outbound();
    await assert.rejects(
      efeitoDoOutbound(saida.enviar)(bd, envelope(payload(linha, { canal: "whatsapp" }))),
      RespostaInexistenteError,
    );
    assert.equal(saida.pedidos.length, 0);
  });

  it("a linha de outro tenant não se vê: lança, e não envia", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova({ tenant: OUTRO });
    const saida = outbound();
    await assert.rejects(
      efeitoDoOutbound(saida.enviar)(bd, envelope(payload(linha, { thread_id: `${TENANT}:${CONTACTO}` }))),
      RespostaInexistenteError,
    );
    assert.equal(saida.pedidos.length, 0);
  });

  it("uma resposta já entregue não volta a sair", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova({ entregue_at: new Date() });
    const saida = outbound();
    const desfechos: DesfechoDaResposta[] = [];
    await efeitoDoOutbound(saida.enviar, { aoTratar: (d) => desfechos.push(d) })(bd, envelope(payload(linha)));
    assert.equal(saida.pedidos.length, 0);
    assert.deepEqual(desfechos, ["ja_entregue"]);
  });

  it("uma resposta fora da validade não sai, nem por um reenvio que chegou tarde (KAM-438)", async () => {
    const limite = new Date("2026-11-10T09:00:00.000Z");
    for (const [agora, desfecho, enviados] of [
      [limite, "caducada", 0],
      [new Date(limite.getTime() + 60_000), "caducada", 0],
      [new Date(limite.getTime() - 1), "enviada", 1],
    ] as const) {
      const bd = new BaseFalsa();
      const linha = bd.nova({ validade_ate: limite });
      const saida = outbound();
      const desfechos: DesfechoDaResposta[] = [];
      await efeitoDoOutbound(saida.enviar, { aoTratar: (d) => desfechos.push(d), agora: () => agora })(
        bd,
        envelope(payload(linha)),
      );
      assert.equal(saida.pedidos.length, enviados);
      assert.deepEqual(desfechos, [desfecho]);
      assert.equal(linha.entregue_at === null, enviados === 0);
    }
  });

  it("uma recusa do Outbound é desfecho: não lança e não marca entregue", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova();
    const saida = outbound({ ok: false, motivo: "WINDOW_CLOSED", codigo: null });
    const desfechos: string[] = [];
    await efeitoDoOutbound(saida.enviar, { aoTratar: (d, m) => desfechos.push(`${d}:${m}`) })(bd, envelope(payload(linha)));
    assert.equal(linha.entregue_at, null);
    assert.deepEqual(desfechos, ["recusada:WINDOW_CLOSED"]);
  });

  it("uma chave repetida cuja linha do Outbound saiu conta como repetida e marca", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova();
    bd.envios.set(`${TENANT}|${linha.chave}`, "delivered");
    const saida = outbound({ ok: true, id: "m1", wamid: "w1", kind: "service", repetido: true });
    const desfechos: DesfechoDaResposta[] = [];
    await efeitoDoOutbound(saida.enviar, { aoTratar: (d) => desfechos.push(d) })(bd, envelope(payload(linha)));
    assert.deepEqual(desfechos, ["repetida"]);
    assert.notEqual(linha.entregue_at, null);
  });

  it("uma chave repetida cuja linha ficou queued, failed ou sem linha reenvia uma vez, pela chave derivada (KAM-227)", async () => {
    for (const estado of ["queued", "failed", undefined]) {
      const bd = new BaseFalsa();
      const linha = bd.nova();
      if (estado !== undefined) bd.envios.set(`${TENANT}|${linha.chave}`, estado);
      const saida = outboundEmSequencia(REPETIDO, ENVIADO);
      const desfechos: DesfechoDaResposta[] = [];
      await efeitoDoOutbound(saida.enviar, { aoTratar: (d) => desfechos.push(d) })(bd, envelope(payload(linha)));
      assert.deepEqual(
        saida.pedidos.map((p) => p.idempotencyKey),
        [linha.chave, chaveDoReenvio(linha.chave)],
      );
      assert.equal(chaveDoReenvio(linha.chave), `${linha.chave}:reenvio`);
      assert.deepEqual(desfechos, ["reenviada"]);
      assert.notEqual(linha.entregue_at, null);
      // O reenvio é o mesmo pedido, só com outra chave.
      assert.deepEqual({ ...saida.pedidos[1], idempotencyKey: linha.chave }, saida.pedidos[0]);
    }
  });

  it("uma chave que saiu nunca se reenvia: a linha sent, delivered ou read conta como repetida", async () => {
    for (const estado of ["sent", "delivered", "read"]) {
      const bd = new BaseFalsa();
      const linha = bd.nova();
      bd.envios.set(`${TENANT}|${linha.chave}`, estado);
      const saida = outboundEmSequencia(REPETIDO, ENVIADO);
      const desfechos: DesfechoDaResposta[] = [];
      await efeitoDoOutbound(saida.enviar, { aoTratar: (d) => desfechos.push(d) })(bd, envelope(payload(linha)));
      assert.equal(saida.pedidos.length, 1);
      assert.deepEqual(desfechos, ["repetida"]);
    }
  });

  it("o reenvio é o último: falha, recusa ou repetida sem envio acabam ali, sem marcar", async () => {
    const casos: [Resultado, string, string | null][] = [
      [{ ok: false, motivo: "SEND_FAILED", codigo: 131000 }, "falhou:SEND_FAILED", null],
      [{ ok: false, motivo: "WINDOW_CLOSED", codigo: null }, "recusada:WINDOW_CLOSED", null],
      [REPETIDO, "repetida_sem_envio:queued", "queued"],
      [REPETIDO, "repetida_sem_envio:sem_linha", null],
    ];
    for (const [segundo, esperado, estadoDaDerivada] of casos) {
      const bd = new BaseFalsa();
      const linha = bd.nova();
      bd.envios.set(`${TENANT}|${linha.chave}`, "failed");
      if (estadoDaDerivada !== null) bd.envios.set(`${TENANT}|${chaveDoReenvio(linha.chave)}`, estadoDaDerivada);
      const saida = outboundEmSequencia(REPETIDO, segundo);
      const desfechos: string[] = [];
      await efeitoDoOutbound(saida.enviar, { aoTratar: (d, m) => desfechos.push(`${d}:${m}`) })(bd, envelope(payload(linha)));
      assert.deepEqual(desfechos, [esperado]);
      assert.equal(saida.pedidos.length, 2, "nunca uma terceira vez");
      assert.equal(linha.entregue_at, null);
    }
  });

  it("uma chave derivada que já saiu conta como repetida, e marca", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova();
    bd.envios.set(`${TENANT}|${linha.chave}`, "failed");
    bd.envios.set(`${TENANT}|${chaveDoReenvio(linha.chave)}`, "sent");
    const saida = outboundEmSequencia(REPETIDO, REPETIDO);
    const desfechos: DesfechoDaResposta[] = [];
    await efeitoDoOutbound(saida.enviar, { aoTratar: (d) => desfechos.push(d) })(bd, envelope(payload(linha)));
    assert.deepEqual(desfechos, ["repetida"]);
    assert.notEqual(linha.entregue_at, null);
  });

  it("uma falha que não saiu adia 60 s: o débito nosso, ou uma recusa da Meta com código", async () => {
    for (const [motivo, codigo] of [["SEND_FAILED", 131026], ["SEND_FAILED", 130429], ["RATE_LIMITED", null]] as const) {
      const bd = new BaseFalsa();
      const linha = bd.nova();
      const saida = outbound({ ok: false, motivo, codigo });
      const desfechos: string[] = [];
      await assert.rejects(
        efeitoDoOutbound(saida.enviar, { aoTratar: (d, m) => desfechos.push(`${d}:${m}`) })(bd, envelope(payload(linha))),
        (erro: unknown) => {
          assert.ok(erro instanceof ReenvioAdiadoError);
          assert.equal(erro.motivo, motivo);
          // Um `Adiar` do KAM-006, com a espera do minuto do *token bucket*.
          assert.ok(erro instanceof Adiar);
          assert.equal(erro.segundos, ESPERA_DO_REENVIO_S);
          assert.equal(ESPERA_DO_REENVIO_S, 60);
          // Sem chave nem texto na mensagem: só o motivo.
          assert.doesNotMatch(erro.message, /wamid|stock/);
          return true;
        },
      );
      assert.deepEqual(desfechos, []);
      assert.equal(saida.pedidos.length, 1);
      assert.equal(linha.entregue_at, null);
    }
  });

  it("KAM-680: uma recusa do que lá vai reenvia-se em segundos, e só a do tecto espera o minuto", async () => {
    const esperas: [number | null, number][] = [];
    for (const codigo of [100, 131008, 131009, 131051, 131052, 131053, 131026, 130429, null]) {
      const bd = new BaseFalsa();
      const motivo = codigo === null ? "RATE_LIMITED" : "SEND_FAILED";
      const saida = outbound({ ok: false, motivo, codigo });
      await assert.rejects(efeitoDoOutbound(saida.enviar)(bd, envelope(payload(bd.nova()))), (erro: unknown) => {
        assert.ok(erro instanceof ReenvioAdiadoError);
        esperas.push([codigo, erro.segundos]);
        return true;
      });
    }
    const curta = ESPERA_DA_RECUSA_DO_CONTEUDO_S;
    assert.ok(curta <= 5, "antes da volta dos 6 s das instruções de pagamento (`espera.py`)");
    assert.deepEqual(esperas, [
      [100, curta], [131008, curta], [131009, curta], [131051, curta], [131052, curta], [131053, curta],
      [131026, ESPERA_DO_REENVIO_S], [130429, ESPERA_DO_REENVIO_S], [null, ESPERA_DO_REENVIO_S],
    ]);
  });

  it("**uma falha ambígua não se reenvia**: timeout, rede, 200 sem wamid ou erro interno da Meta são falhou", async () => {
    for (const codigo of [-1, 1, 2]) {
      const bd = new BaseFalsa();
      const linha = bd.nova();
      const saida = outboundEmSequencia({ ok: false, motivo: "SEND_FAILED", codigo }, ENVIADO);
      const desfechos: string[] = [];
      await efeitoDoOutbound(saida.enviar, { aoTratar: (d, m) => desfechos.push(`${d}:${m}`) })(bd, envelope(payload(linha)));
      assert.deepEqual(desfechos, ["falhou:SEND_FAILED"]);
      assert.equal(saida.pedidos.length, 1);
      assert.equal(linha.entregue_at, null);
    }
  });

  it("**uma linha com wamid nunca se reenvia**, nem failed: a Meta aceitou-a; nem um failed ambíguo", async () => {
    const casos: [Record<string, unknown>, string][] = [
      [{ state: "failed", wamid: "wamid.ACEITE", error_code: 131026 }, "repetida_sem_envio:failed"],
      [{ state: "queued", wamid: "wamid.ACEITE", error_code: null }, "repetida_sem_envio:queued"],
      [{ state: "failed", wamid: null, error_code: -1 }, "repetida_sem_envio:failed_ambiguo"],
      [{ state: "failed", wamid: null, error_code: 2 }, "repetida_sem_envio:failed_ambiguo"],
    ];
    for (const [linhaDoOutbound, esperado] of casos) {
      const bd = new BaseFalsa();
      const linha = bd.nova();
      bd.envios.set(`${TENANT}|${linha.chave}`, linhaDoOutbound);
      const saida = outboundEmSequencia(REPETIDO, ENVIADO);
      const desfechos: string[] = [];
      await efeitoDoOutbound(saida.enviar, { aoTratar: (d, m) => desfechos.push(`${d}:${m}`) })(bd, envelope(payload(linha)));
      assert.deepEqual(desfechos, [esperado]);
      assert.equal(saida.pedidos.length, 1, "sem reenvio");
      assert.equal(linha.entregue_at, null);
    }
  });

  it("**uma recusa definitiva (10, 131030) não adia nem reenvia** (KAM-343, decisão 6A)", async () => {
    for (const codigo of [10, 131030]) {
      const bd = new BaseFalsa();
      const linha = bd.nova();
      const saida = outbound({ ok: false, motivo: "SEND_FAILED", codigo });
      const desfechos: string[] = [];
      await efeitoDoOutbound(saida.enviar, { aoTratar: (d, m) => desfechos.push(`${d}:${m}`) })(bd, envelope(payload(linha)));
      assert.equal(saida.pedidos.length, 1, String(codigo));
      assert.equal(desfechos.length, 1, String(codigo));
      assert.match(desfechos[0]!, /SEND_FAILED/);
      assert.equal(decidirEnvio({ state: "failed", wamid: null, error_code: codigo }).podeReenviar, false);
    }
  });

  it("decidirEnvio: o wamid manda sobre o estado, e um código ambíguo não deixa reenviar", () => {
    assert.deepEqual(decidirEnvio(undefined), { saiu: false, podeReenviar: true, estado: "sem_linha" });
    assert.deepEqual(decidirEnvio({ state: "queued", wamid: null }), { saiu: false, podeReenviar: true, estado: "queued" });
    assert.deepEqual(decidirEnvio({ state: "failed", wamid: null, error_code: 131026 }), {
      saiu: false,
      podeReenviar: true,
      estado: "failed",
    });
    assert.deepEqual(decidirEnvio({ state: "failed", wamid: null, error_code: null }).podeReenviar, true);
    assert.deepEqual(decidirEnvio({ state: "failed", wamid: null, error_code: -1 }).podeReenviar, false);
    assert.deepEqual(decidirEnvio({ state: "failed", wamid: "w", error_code: 131026 }).podeReenviar, false);
    for (const estado of ["sent", "delivered", "read"]) {
      assert.deepEqual(decidirEnvio({ state: estado, wamid: "w" }), { saiu: true, podeReenviar: false, estado });
    }
    assert.equal(decidirEnvio({ state: "suppressed_by_human", wamid: null }).podeReenviar, false);
  });

  it("a falha na primeira tentativa reenvia na segunda: a linha failed da chave do turno passa à derivada", async () => {
    // As duas tentativas do consumo, como a escada do KAM-006 as faz: a
    // primeira levanta, e a segunda vê a chave do turno `failed` no `Saida`.
    const bd = new BaseFalsa();
    const linha = bd.nova();
    const saida = outboundEmSequencia({ ok: false, motivo: "SEND_FAILED", codigo: 131000 }, REPETIDO, ENVIADO);
    const desfechos: DesfechoDaResposta[] = [];
    const efeito = efeitoDoOutbound(saida.enviar, { aoTratar: (d) => desfechos.push(d) });
    await assert.rejects(efeito(bd, envelope(payload(linha))), ReenvioAdiadoError);
    bd.envios.set(`${TENANT}|${linha.chave}`, "failed");
    await efeito(bd, envelope(payload(linha)));
    assert.deepEqual(
      saida.pedidos.map((p) => p.idempotencyKey),
      [linha.chave, linha.chave, chaveDoReenvio(linha.chave)],
    );
    assert.deepEqual(desfechos, ["reenviada"]);
    assert.notEqual(linha.entregue_at, null);
  });

  it("um canal sem credencial é desfecho com o motivo: não lança, não reenvia, não marca", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova();
    const saida = outboundEmSequencia(new CanalSemCredencialError("sem_segredo"));
    const desfechos: string[] = [];
    await efeitoDoOutbound(saida.enviar, { aoTratar: (d, m) => desfechos.push(`${d}:${m}`) })(bd, envelope(payload(linha)));
    assert.deepEqual(desfechos, ["sem_credencial:sem_segredo"]);
    assert.equal(saida.pedidos.length, 1);
    assert.equal(linha.entregue_at, null);
  });

  it("o reply_id de outra conversa do mesmo tenant não se lê", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova({ conversa: randomUUID() });
    const saida = outbound();
    await assert.rejects(
      efeitoDoOutbound(saida.enviar)(bd, envelope(payload(linha, { conversation_id: CONVERSA }))),
      RespostaInexistenteError,
    );
    assert.equal(saida.pedidos.length, 0);
  });

  it("um erro do envio sobe, para a escada do consumo repetir", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova();
    const enviar = async (): Promise<Resultado> => {
      throw new Error("base em baixo");
    };
    await assert.rejects(efeitoDoOutbound(enviar)(bd, envelope(payload(linha))), /base em baixo/);
    assert.equal(linha.entregue_at, null);
  });

  it("um evento de outro tipo ou com o contacto trocado não se aplica", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova();
    const saida = outbound();
    await assert.rejects(
      efeitoDoOutbound(saida.enviar)(bd, envelope(payload(linha), TENANT, "query.handoff")),
      RespostaInvalidaError,
    );
    const outroContacto = randomUUID();
    await assert.rejects(
      efeitoDoOutbound(saida.enviar)(
        bd,
        envelope(payload(linha, { contact_id: outroContacto, thread_id: `${TENANT}:${outroContacto}` })),
      ),
      RespostaInvalidaError,
    );
    assert.equal(saida.pedidos.length, 0);
  });
});

describe("efeitoDoPainel", () => {
  it("marca a resposta do painel entregue, uma vez", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova({ canal: "painel" });
    const desfechos: DesfechoDaResposta[] = [];
    const efeito = efeitoDoPainel({ aoTratar: (d) => desfechos.push(d) });
    await efeito(bd, envelope(payload(linha)));
    const primeira = linha.entregue_at;
    await efeito(bd, envelope(payload(linha)));
    assert.notEqual(primeira, null);
    assert.equal(linha.entregue_at, primeira);
    assert.deepEqual(desfechos, ["entregue_ao_painel", "ja_entregue"]);
  });

  it("ignora a resposta do WhatsApp sem tocar na base", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova();
    await efeitoDoPainel()(bd, envelope(payload(linha)));
    assert.deepEqual(bd.instrucoes, []);
    assert.equal(linha.entregue_at, null);
  });

  it("o reply_id de outra conversa do mesmo tenant não se marca", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova({ canal: "painel", conversa: randomUUID() });
    await assert.rejects(
      efeitoDoPainel()(bd, envelope(payload(linha, { conversation_id: CONVERSA }))),
      RespostaInexistenteError,
    );
    assert.equal(linha.entregue_at, null);
  });

  it("sem linha deste tenant, lança", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova({ canal: "painel", tenant: OUTRO });
    await assert.rejects(
      efeitoDoPainel()(bd, envelope(payload(linha, { thread_id: `${TENANT}:${CONTACTO}` }))),
      RespostaInexistenteError,
    );
  });

  it("recusa um canal desconhecido", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova({ canal: "painel" });
    await assert.rejects(efeitoDoPainel()(bd, envelope(payload(linha, { canal: "email" }))), RespostaInvalidaError);
  });
});

/** O canal que o envio lê desde o KAM-441. */
const CANAL_ACTIVO = { estado: "ativo", motivo_restricao: null, avisos_meta: {} };

describe("envioPeloSaida", () => {
  /**
   * Uma ligação que responde ao que o `Saida` pergunta com «sem janela», e guarda
   * as instruções e a transacção em que cada uma correu.
   */
  class LigacaoFalsa {
    readonly instrucoes: string[] = [];
    falharNo: RegExp | null = null;
    async query<T = Record<string, unknown>>(sql: string): Promise<{ readonly rows: readonly T[] }> {
      this.instrucoes.push(sql);
      if (this.falharNo !== null && this.falharNo.test(sql)) throw new Error("ligacao caiu");
      return { rows: (sql === SQL_ESTADO_PARA_ENVIO ? [CANAL_ACTIVO] : []) as T[] };
    }
  }

  const pedido: Pedido = {
    tenantId: TENANT,
    channelId: CANAL,
    contactId: CONTACTO,
    conversationId: CONVERSA,
    phoneNumberId: "109876543210987",
    idempotencyKey: "wamid.ensaio:0",
    corpo: { tipo: "texto", texto: "ola" },
    doBot: true,
    turnoIniciadoEm: new Date(),
  };

  function montar(ligacao: LigacaoFalsa) {
    const devolvidas: unknown[] = [];
    let chamadas = 0;
    const enviar = envioPeloSaida({
      tomar: async () => ligacao,
      devolver: (_l, erro) => {
        devolvidas.push(erro ?? "limpa");
      },
      meta: async () => ({
        enviar: async () => {
          chamadas += 1;
          return { ok: true, wamid: "w1" };
        },
      }),
      destinatario: async () => ({ bsuid: "AO.ENSAIOENSAIOENSAIO0001", telefone: null }),
    });
    return { enviar, devolvidas, chamadas: () => chamadas };
  }

  it("cada instrução do Saida corre numa transacção sua, com o tenant local, e nunca de sessão", async () => {
    const ligacao = new LigacaoFalsa();
    const { enviar, devolvidas, chamadas } = montar(ligacao);
    const resultado = await enviar(pedido);
    // Sem janela na base falsa: o Saida recusa antes da rede.
    assert.deepEqual(resultado, { ok: false, motivo: "WINDOW_CLOSED", codigo: null });
    assert.equal(chamadas(), 0);
    assert.deepEqual(devolvidas, ["limpa"]);
    const doSaida = ligacao.instrucoes.filter(
      (s) => !/^(BEGIN|COMMIT|ROLLBACK)$/i.test(s.trim()) && !/set_config\('app\.tenant_id'/.test(s),
    );
    assert.ok(doSaida.length > 0, "o Saida perguntou pela janela");
    for (const sql of doSaida) {
      const i = ligacao.instrucoes.indexOf(sql);
      assert.match(ligacao.instrucoes[i - 1] ?? "", /set_config\('app\.tenant_id', \$1, true\)/);
      assert.match(ligacao.instrucoes[i - 2] ?? "", /^BEGIN$/i);
      assert.match(ligacao.instrucoes[i + 1] ?? "", /^COMMIT$/i);
    }
    assert.equal(ligacao.instrucoes.some((s) => /, false\)/.test(s)), false);
  });

  it("o tenant de cada instrução é o do pedido", async () => {
    const vistos: unknown[] = [];
    const ligacao = new LigacaoFalsa();
    const original = ligacao.query.bind(ligacao);
    ligacao.query = (async (sql: string, valores?: readonly unknown[]) => {
      if (/set_config/.test(sql)) vistos.push(valores?.[0]);
      return original(sql);
    }) as LigacaoFalsa["query"];
    await montar(ligacao).enviar(pedido);
    assert.ok(vistos.length > 0);
    assert.deepEqual(new Set(vistos), new Set([TENANT]));
  });

  it("o cliente do canal lê-se com a ligação e o canal do pedido, antes do Saida", async () => {
    const ligacao = new LigacaoFalsa();
    const vistos: unknown[] = [];
    const devolvidas: unknown[] = [];
    const enviar = envioPeloSaida({
      tomar: async () => ligacao,
      devolver: (_l, erro) => {
        devolvidas.push(erro ?? "limpa");
      },
      meta: async (l, canal) => {
        vistos.push(l, canal.tenantId, canal.channelId, canal.phoneNumberId, ligacao.instrucoes.length);
        throw new CanalSemCredencialError("nao_abre");
      },
      destinatario: async () => ({ bsuid: null, telefone: null }),
    });
    await assert.rejects(enviar(pedido), CanalSemCredencialError);
    assert.deepEqual(vistos, [ligacao, TENANT, CANAL, pedido.phoneNumberId, 0]);
    // Sem credencial, o Saida não chega a perguntar nada: a linha não nasce.
    assert.deepEqual(ligacao.instrucoes, []);
    // E a ligação volta limpa: a credencial em falta é do canal, não dela.
    assert.deepEqual(devolvidas, ["limpa"]);
  });

  it("o destinatário lê-se antes do Saida: a identidade em baixo sobe sem linha do Outbound", async () => {
    const ligacao = new LigacaoFalsa();
    const devolvidas: unknown[] = [];
    const enviar = envioPeloSaida({
      tomar: async () => ligacao,
      devolver: (_l, erro) => {
        devolvidas.push(erro ?? "limpa");
      },
      meta: async () => ({ enviar: async () => ({ ok: true, wamid: "w1" }) }),
      destinatario: async () => {
        throw new Error("identidade em baixo");
      },
    });
    await assert.rejects(enviar(pedido), /identidade em baixo/);
    assert.deepEqual(ligacao.instrucoes, [], "o Saida não gravou linha nenhuma");
    assert.equal(devolvidas.length, 1);
    assert.ok(devolvidas[0] instanceof Error);
  });

  it("uma ligação que falha volta com o erro, e o erro sobe", async () => {
    const ligacao = new LigacaoFalsa();
    ligacao.falharNo = /^BEGIN$/i;
    const { enviar, devolvidas } = montar(ligacao);
    await assert.rejects(enviar(pedido), /ligacao caiu/);
    assert.equal(devolvidas.length, 1);
    assert.ok(devolvidas[0] instanceof Error);
  });
});

describe("o template `retomar_conversa` na janela fechada (KAM-354)", () => {
  const FIM = new Date("2026-12-20T10:00:00.000Z");

  /** Uma base com a janela fechada, o template aprovado e a unicidade da chave. */
  class BaseDaRetoma {
    readonly chaves = new Set<string>();
    aprovado = true;
    async query<T = Record<string, unknown>>(sql: string, valores: readonly unknown[] = []) {
      const linhas = (rows: unknown[]) => ({ rows: rows as T[] });
      if (sql === SQL_ESTADO_PARA_ENVIO) return linhas([CANAL_ACTIVO]);
      if (sql === SQL_JANELA) return linhas([{ window_expires_at: FIM, mode: "bot" }]);
      if (sql === SQL_CONVERSA_PARA_MODO) return linhas([{ mode: "bot", last_human_activity_at: null }]);
      if (sql === SQL_TEMPLATE) {
        return linhas(
          this.aprovado
            ? [{ name: valores[1], lang: valores[2], category: "utility", status: "approved", quality: null, bloqueado_em: null }]
            : [],
        );
      }
      if (sql === SQL_ENFILEIRAR) {
        const chave = String(valores[4]);
        if (this.chaves.has(chave)) return linhas([]);
        this.chaves.add(chave);
        return linhas([{ id: `o-${this.chaves.size}` }]);
      }
      return linhas([]);
    }
  }

  const pedido: Pedido = {
    tenantId: TENANT,
    channelId: CANAL,
    contactId: CONTACTO,
    conversationId: CONVERSA,
    phoneNumberId: "109876543210987",
    idempotencyKey: "wamid.ensaio:1",
    corpo: { tipo: "texto", texto: "ola" },
    doBot: true,
    turnoIniciadoEm: new Date(),
  };

  function montar(base: BaseDaRetoma, flag: string | undefined) {
    const corpos: unknown[] = [];
    const enviar = envioPeloSaida({
      tomar: async () => base,
      devolver: () => {},
      meta: async () => ({
        enviar: async (_pnid: string, _para: unknown, corpo: unknown) => {
          corpos.push(corpo);
          return { ok: true, wamid: `w${corpos.length}` };
        },
      }),
      destinatario: async () => ({ bsuid: "AO.ENSAIOENSAIOENSAIO0001", telefone: null }),
      ambiente: { [VARIAVEL_DO_TEMPLATE_DE_RETOMA]: flag },
    });
    return { enviar, corpos };
  }

  it("a flag: `<nome>:<idioma>`, e tudo o resto desliga", () => {
    assert.deepEqual(templateDeRetoma({ KAMBA_TEMPLATE_RETOMAR: " retomar_conversa:pt_PT " }), {
      nome: "retomar_conversa",
      idioma: "pt_PT",
    });
    for (const v of [undefined, "", "retomar_conversa", ":pt_PT", "retomar_conversa:", "a:b:c"]) {
      assert.equal(templateDeRetoma({ KAMBA_TEMPLATE_RETOMAR: v }), null, String(v));
    }
  });

  it("o WINDOW_CLOSED envia o template uma vez, e nao o repete na mesma janela fechada", async () => {
    const base = new BaseDaRetoma();
    const { enviar, corpos } = montar(base, "retomar_conversa:pt_PT");
    // Quem chama recebe a recusa como antes; o template e um efeito ao lado.
    assert.deepEqual(await enviar(pedido), { ok: false, motivo: "WINDOW_CLOSED", codigo: null });
    assert.deepEqual(await enviar({ ...pedido, idempotencyKey: "outra:chave" }), {
      ok: false,
      motivo: "WINDOW_CLOSED",
      codigo: null,
    });
    assert.equal(corpos.length, 1);
    assert.deepEqual(corpos[0], {
      tipo: "template",
      nome: "retomar_conversa",
      idioma: "pt_PT",
      parametros: [],
      botoes: ["continuar"],
    });
    // O que vai à Graph: o payload do botão de resposta rápida, sem componente de corpo.
    assert.deepEqual(
      corpoDaMeta({ bsuid: "AO.ENSAIOENSAIOENSAIO0001", telefone: null }, corpos[0] as CorpoDeTemplate)["template"],
      {
        name: "retomar_conversa",
        language: { code: "pt_PT" },
        components: [
          { type: "button", sub_type: "quick_reply", index: "0", parameters: [{ type: "payload", payload: "continuar" }] },
        ],
      },
    );
    assert.deepEqual([...base.chaves], [`retomar:${CONVERSA}:${FIM.toISOString()}`]);
  });

  it("sem a flag, ou sem o template aprovado na base, nao sai nada", async () => {
    const semFlag = montar(new BaseDaRetoma(), undefined);
    await semFlag.enviar(pedido);
    assert.equal(semFlag.corpos.length, 0);
    const base = new BaseDaRetoma();
    base.aprovado = false;
    const semAprovacao = montar(base, "retomar_conversa:pt_PT");
    assert.deepEqual(await semAprovacao.enviar(pedido), { ok: false, motivo: "WINDOW_CLOSED", codigo: null });
    assert.equal(semAprovacao.corpos.length, 0);
  });

  it("um texto da plataforma ou do HND (`doBot: false`) nao leva o template", async () => {
    const { enviar, corpos } = montar(new BaseDaRetoma(), "retomar_conversa:pt_PT");
    await enviar({ ...pedido, doBot: false });
    assert.equal(corpos.length, 0);
  });

  it("uma falha da retoma nao troca a recusa por um erro", async () => {
    const base = new BaseDaRetoma();
    const original = base.query.bind(base);
    let leiturasDaJanela = 0;
    // A segunda leitura da janela é a da retoma (a primeira é a do `Saida`): essa falha.
    base.query = (async (sql: string, valores?: readonly unknown[]) => {
      if (sql === SQL_JANELA && ++leiturasDaJanela === 2) throw new Error("base em baixo");
      return original(sql, valores);
    }) as BaseDaRetoma["query"];
    const { enviar, corpos } = montar(base, "retomar_conversa:pt_PT");
    assert.deepEqual(await enviar(pedido), { ok: false, motivo: "WINDOW_CLOSED", codigo: null });
    assert.equal(leiturasDaJanela, 2);
    assert.equal(corpos.length, 0);
  });
});

describe("a arte como imagem, antes do texto (KAM-246)", () => {
  const ARTE = `t/${TENANT}/arte/2026/11/0b1c2d3e-4f50-4617-8a9b-0c1d2e3f4a5b`;
  const JPEG = new Uint8Array([0xff, 0xd8, 0xff, 0xe0, 1, 2, 3]);

  /** O leitor da arte, que conta as leituras e devolve o JPEG. */
  function leitor(bytes: Uint8Array = JPEG) {
    const lidas: string[] = [];
    return {
      lidas,
      lerArte: async (_tenant: string, chave: string) => {
        lidas.push(chave);
        return bytes;
      },
    };
  }

  it("a imagem sai primeiro, com a chave da imagem e os bytes do STO; o texto depois, com a do turno", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova({ media_ref: ARTE, botoes: [{ id: "confirm:a1", titulo: "Aprovar" }] });
    const saida = outbound();
    const arte = leitor();
    const desfechos: string[] = [];
    await efeitoDoOutbound(saida.enviar, { lerArte: arte.lerArte, aoTratar: (d) => desfechos.push(d) })(
      bd,
      envelope(payload(linha)),
    );
    assert.equal(saida.pedidos.length, 2);
    const [imagem, texto] = saida.pedidos;
    assert.equal(imagem!.idempotencyKey, chaveDaImagem(linha.chave));
    assert.deepEqual(imagem!.corpo, { tipo: "imagem", jpeg: JPEG });
    assert.equal(imagem!.doBot, true);
    assert.equal(texto!.idempotencyKey, linha.chave);
    assert.equal(texto!.corpo.tipo, "botoes");
    assert.deepEqual(arte.lidas, [ARTE]);
    assert.notEqual(linha.entregue_at, null);
    assert.deepEqual(desfechos, ["imagem_enviada", "enviada"]);
  });

  it("sem media_ref, nada muda: uma mensagem e nenhuma leitura do STO", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova();
    const saida = outbound();
    const arte = leitor();
    await efeitoDoOutbound(saida.enviar, { lerArte: arte.lerArte })(bd, envelope(payload(linha)));
    assert.equal(saida.pedidos.length, 1);
    assert.deepEqual(arte.lidas, []);
  });

  it("uma chave de outro tenant, de outra classe ou forjada: 0 leituras, 0 envios, e a resposta não se marca", async () => {
    const chaves = [
      `t/${OUTRO}/arte/2026/11/0b1c2d3e-4f50-4617-8a9b-0c1d2e3f4a5b`,
      `t/${TENANT}/foto/2026/11/0b1c2d3e-4f50-4617-8a9b-0c1d2e3f4a5b`,
      `t/${TENANT}/arte/2026/11/../../${OUTRO}`,
      "https://exemplo.invalid/arte.jpg",
    ];
    for (const media_ref of chaves) {
      const bd = new BaseFalsa();
      const linha = bd.nova({ media_ref });
      const saida = outbound();
      const arte = leitor();
      const desfechos: string[] = [];
      await efeitoDoOutbound(saida.enviar, { lerArte: arte.lerArte, aoTratar: (d, m) => desfechos.push(`${d}:${m}`) })(
        bd,
        envelope(payload(linha)),
      );
      assert.equal(saida.pedidos.length, 0, media_ref);
      assert.deepEqual(arte.lidas, [], media_ref);
      assert.equal(linha.entregue_at, null);
      assert.match(desfechos[0]!, /^arte_recusada:de_outr[ao]_/);
    }
  });

  it("o leitor recusa um objecto que não é JPEG: 0 envios", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova({ media_ref: ARTE });
    const saida = outbound();
    const desfechos: string[] = [];
    const lerArte = async () => exigirJpeg(new Uint8Array([0x89, 0x50, 0x4e, 0x47]));
    await efeitoDoOutbound(saida.enviar, { lerArte, aoTratar: (d, m) => desfechos.push(`${d}:${m}`) })(
      bd,
      envelope(payload(linha)),
    );
    assert.equal(saida.pedidos.length, 0);
    assert.deepEqual(desfechos, ["arte_recusada:nao_e_jpeg"]);
  });

  it("um objecto que a retenção já apagou não prende o texto: sai a legenda, sem a imagem", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova({ media_ref: ARTE });
    const saida = outbound();
    const desfechos: string[] = [];
    const lerArte = async (): Promise<Uint8Array> => {
      throw new ObjectoInexistenteError();
    };
    await efeitoDoOutbound(saida.enviar, { lerArte, aoTratar: (d, m) => desfechos.push(`${d}:${m}`) })(
      bd,
      envelope(payload(linha)),
    );
    assert.equal(saida.pedidos.length, 1);
    assert.notEqual(saida.pedidos[0]?.corpo.tipo, "imagem");
    assert.equal(desfechos[0], "imagem_nao_enviada:arte_inexistente");
    assert.notEqual(linha.entregue_at, null, "o texto saiu, e marca a resposta");
  });

  it("o STO em baixo recua pela escada, e nada sai", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova({ media_ref: ARTE });
    const saida = outbound();
    const lerArte = async (): Promise<Uint8Array> => {
      throw new Error("sto em baixo");
    };
    await assert.rejects(efeitoDoOutbound(saida.enviar, { lerArte })(bd, envelope(payload(linha))), /sto em baixo/);
    assert.equal(saida.pedidos.length, 0);
  });

  it("sem leitor da arte, recua pela escada e nada sai", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova({ media_ref: ARTE });
    const saida = outbound();
    await assert.rejects(efeitoDoOutbound(saida.enviar)(bd, envelope(payload(linha))), ArteSemLeitorError);
    assert.equal(saida.pedidos.length, 0);
  });

  it("uma imagem com template é uma linha sem forma, e nada sai", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova({ media_ref: ARTE, template_nome: "orcamento_pronto", template_parametros: ["x"] });
    const saida = outbound();
    await assert.rejects(
      efeitoDoOutbound(saida.enviar, { lerArte: leitor().lerArte })(bd, envelope(payload(linha))),
      RespostaInvalidaError,
    );
    assert.equal(saida.pedidos.length, 0);
  });

  it("a imagem que se sabe não ter saído adia a resposta inteira: o texto não sai antes dela", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova({ media_ref: ARTE });
    const saida = outbound({ ok: false, motivo: "RATE_LIMITED", codigo: null });
    await assert.rejects(
      efeitoDoOutbound(saida.enviar, { lerArte: leitor().lerArte })(bd, envelope(payload(linha))),
      ReenvioAdiadoError,
    );
    assert.equal(saida.pedidos.length, 1);
    assert.equal(saida.pedidos[0]!.corpo.tipo, "imagem");
    assert.equal(linha.entregue_at, null);
  });

  it("na volta seguinte, a imagem que não saiu reenvia-se pela chave derivada, e o texto sai", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova({ media_ref: ARTE });
    // A primeira volta deixou a linha da imagem `failed` com o código do carregamento, que não é ambíguo.
    bd.envios.set(`${TENANT}|${chaveDaImagem(linha.chave)}`, { state: "failed", wamid: null, error_code: -2 });
    const saida = outboundEmSequencia(REPETIDO, ENVIADO, ENVIADO);
    const desfechos: string[] = [];
    await efeitoDoOutbound(saida.enviar, { lerArte: leitor().lerArte, aoTratar: (d, m) => desfechos.push(`${d}:${m}`) })(
      bd,
      envelope(payload(linha)),
    );
    assert.deepEqual(
      saida.pedidos.map((p) => p.idempotencyKey),
      [chaveDaImagem(linha.chave), chaveDoReenvio(chaveDaImagem(linha.chave)), linha.chave],
    );
    assert.deepEqual(desfechos, ["imagem_enviada:reenviada", "enviada:undefined"]);
    assert.notEqual(linha.entregue_at, null);
  });

  it("entregar duas vezes envia uma imagem: a que já saiu não se lê nem se envia outra vez", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova({ media_ref: ARTE });
    bd.envios.set(`${TENANT}|${chaveDaImagem(linha.chave)}`, { state: "sent", wamid: "w0", error_code: null });
    const saida = outbound();
    const arte = leitor();
    const desfechos: string[] = [];
    await efeitoDoOutbound(saida.enviar, { lerArte: arte.lerArte, aoTratar: (d) => desfechos.push(d) })(
      bd,
      envelope(payload(linha)),
    );
    assert.deepEqual(arte.lidas, []);
    assert.deepEqual(
      saida.pedidos.map((p) => p.corpo.tipo),
      ["texto"],
    );
    assert.deepEqual(desfechos, ["imagem_enviada", "enviada"]);
  });

  it("uma imagem que não sai por decisão (a janela) fica registada, e o texto segue para o Saida decidir", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova({ media_ref: ARTE });
    const saida = outboundEmSequencia({ ok: false, motivo: "WINDOW_CLOSED", codigo: null });
    const desfechos: string[] = [];
    await efeitoDoOutbound(saida.enviar, { lerArte: leitor().lerArte, aoTratar: (d, m) => desfechos.push(`${d}:${m}`) })(
      bd,
      envelope(payload(linha)),
    );
    assert.deepEqual(desfechos, ["imagem_nao_enviada:recusada:WINDOW_CLOSED", "recusada:WINDOW_CLOSED"]);
    assert.equal(linha.entregue_at, null, "fora da janela, nada se marca entregue");
  });

  it("a resposta já entregue não lê a arte nem envia nada", async () => {
    const bd = new BaseFalsa();
    const linha = bd.nova({ media_ref: ARTE, entregue_at: new Date() });
    const saida = outbound();
    const arte = leitor();
    await efeitoDoOutbound(saida.enviar, { lerArte: arte.lerArte })(bd, envelope(payload(linha)));
    assert.equal(saida.pedidos.length, 0);
    assert.deepEqual(arte.lidas, []);
  });
});

describe("a fotografia de um produto (KAM-362)", () => {
  const FOTO = `t/${TENANT}/produto/2026/12/0b1c2d3e-4f50-4617-8a9b-0c1d2e3f4a5b`;
  const TEXTO_DA_FOTO = "Vestido Azul - 9 500 Kz";
  const JPEG = new Uint8Array([0xff, 0xd8, 0xff, 0xe0, 1]);
  const BOTOES = [{ id: "art:comprar:SKU-1", titulo: "Comprar" }];
  const NO_CABECALHO = { tipo: "botoes", texto: TEXTO_DA_FOTO, botoes: BOTOES, imagem: JPEG };

  async function correr(
    linhaExtra: Partial<Linha>,
    saida: ReturnType<typeof outbound>,
    lerArte: () => Promise<Uint8Array> = async () => JPEG,
    preparar: (bd: BaseFalsa, linha: Linha) => void = () => {},
  ) {
    const bd = new BaseFalsa();
    const linha = bd.nova({ media_ref: FOTO, texto: TEXTO_DA_FOTO, botoes: BOTOES, ...linhaExtra });
    preparar(bd, linha);
    const desfechos: string[] = [];
    await efeitoDoOutbound(saida.enviar, {
      lerArte,
      esperaPelaFotoMs: 20,
      aoTratar: (d, m) => desfechos.push(m === undefined ? d : `${d}:${m}`),
    })(bd, envelope(payload(linha)));
    return { linha, desfechos };
  }

  it("com botões, vai no cabeçalho de uma só mensagem, com a chave do turno", async () => {
    const saida = outbound();
    const { linha, desfechos } = await correr({}, saida);
    assert.deepEqual(saida.pedidos.map((p) => p.corpo), [NO_CABECALHO]);
    assert.equal(saida.pedidos[0]!.idempotencyKey, linha.chave);
    assert.deepEqual(desfechos, ["imagem_enviada:cabecalho", "enviada"]);
    assert.notEqual(linha.entregue_at, null);
  });

  it("uma fotografia que não se lê nunca prende a resposta: sai a mesma mensagem sem ela", { timeout: 10_000 }, async () => {
    const falhas: [string, Partial<Linha>, () => Promise<Uint8Array>][] = [
      ["arte_inexistente", {}, async () => { throw new ObjectoInexistenteError(); }],
      ["Error", {}, async () => { throw new Error("sto em baixo"); }],
      ["nao_e_jpeg", {}, async () => exigirJpeg(new Uint8Array([1, 2, 3]))],
      ["FotoAtrasadaError", {}, () => new Promise<Uint8Array>(() => {})],
      ["de_outro_tenant", { media_ref: FOTO.replace(TENANT, OUTRO) }, async () => JPEG],
    ];
    for (const [motivo, extra, ler] of falhas) {
      for (const botoes of [BOTOES, []]) {
        const saida = outbound();
        const { linha, desfechos } = await correr({ ...extra, botoes }, saida, ler);
        assert.equal(saida.pedidos.length, 1, motivo);
        assert.equal((saida.pedidos[0]!.corpo as { imagem?: unknown }).imagem, undefined);
        assert.deepEqual(desfechos, [`imagem_nao_enviada:${motivo}`, "enviada"]);
        assert.notEqual(linha.entregue_at, null);
      }
    }
  });

  it("a Meta não quis a imagem: a resposta conta como entregue, e a imagem como não enviada", async () => {
    const saida = outbound({ ...ENVIADO, semImagem: true } as Resultado);
    const { desfechos } = await correr({}, saida);
    assert.deepEqual(desfechos, ["imagem_nao_enviada:cabecalho", "enviada"]);
  });

  it("o reenvio pela chave derivada, que é o último, vai sem a imagem", async () => {
    const saida = outboundEmSequencia(REPETIDO, ENVIADO);
    const { desfechos } = await correr({}, saida, undefined, (bd, linha) => {
      bd.envios.set(`${TENANT}|${linha.chave}`, { state: "failed", wamid: null, error_code: -2 });
    });
    assert.deepEqual(saida.pedidos.map((p) => p.corpo), [
      NO_CABECALHO,
      { tipo: "botoes", texto: TEXTO_DA_FOTO, botoes: BOTOES },
    ]);
    assert.deepEqual(desfechos, ["imagem_nao_enviada:cabecalho", "reenviada"]);
  });

  it("sem botões, sai antes do texto, com a chave da imagem", async () => {
    const saida = outbound();
    const { linha, desfechos } = await correr({ botoes: [] }, saida);
    assert.deepEqual(
      saida.pedidos.map((p) => [p.idempotencyKey, p.corpo.tipo]),
      [[chaveDaImagem(linha.chave), "imagem"], [linha.chave, "texto"]],
    );
    assert.deepEqual(desfechos, ["imagem_enviada:enviada", "enviada"]);
  });

  it("uma falha da base não passa por falta da fotografia", async () => {
    const saida = outbound();
    await assert.rejects(
      correr({ botoes: [] }, saida, undefined, (bd) => {
        const query = bd.query.bind(bd);
        bd.query = async (sql: string, p?: readonly unknown[]) => {
          if (sql === SQL_ESTADO_DO_ENVIO) throw new Error("base em baixo");
          return query(sql, p);
        };
      }),
      /base em baixo/,
    );
    assert.equal(saida.pedidos.length, 0);
  });
});

describe("arteDoSto e chaveDaArte (KAM-246)", () => {
  const CHAVE = `t/${TENANT}/arte/2026/11/0b1c2d3e-4f50-4617-8a9b-0c1d2e3f4a5b`;
  const PRAZO = new Date("2027-01-01T00:00:00Z");

  it("a chave é do tenant e da classe arte, ou recusa com o motivo", () => {
    assert.equal(chaveDaArte(TENANT, CHAVE), CHAVE);
    assert.throws(() => chaveDaArte(OUTRO, CHAVE), (e: unknown) => e instanceof ArteRecusadaError && e.motivo === "de_outro_tenant");
    assert.throws(
      () => chaveDaArte(TENANT, CHAVE.replace("/arte/", "/catalogo/")),
      (e: unknown) => e instanceof ArteRecusadaError && e.motivo === "de_outra_classe",
    );
    for (const ma of ["", "arte.jpg", `${CHAVE}/x`, CHAVE.toUpperCase()]) {
      assert.throws(() => chaveDaArte(TENANT, ma), ArteRecusadaError);
    }
  });

  it("lê o JPEG do STO do tenant, tal e qual (sem o recodificar)", async () => {
    const { storage: sto } = criarStorageFake();
    const jpeg = new Uint8Array([0xff, 0xd8, 0xff, 0xe1, 9, 8, 7, 6]);
    await sto.put({ tenantId: TENANT }, CHAVE, jpeg, { contentType: "image/jpeg", classe: "arte", retainUntil: PRAZO });
    const lidos = await arteDoSto(sto)(TENANT, CHAVE);
    assert.deepEqual([...lidos], [...jpeg]);
    // KAM-362: e a fotografia de um produto, da classe dela.
    const foto = CHAVE.replace("/arte/", "/produto/");
    await sto.put({ tenantId: TENANT }, foto, jpeg, { contentType: "image/jpeg", classe: "produto", retainUntil: PRAZO });
    assert.deepEqual([...(await arteDoSto(sto)(TENANT, foto))], [...jpeg]);
  });

  it("recusa outro tipo de conteúdo, um objecto acima do tecto e bytes que não são JPEG", async () => {
    const { storage: sto } = criarStorageFake();
    const ctx = { tenantId: TENANT };
    const outra = (fim: string) => CHAVE.replace(/[0-9a-f]{12}$/, fim);
    await sto.put(ctx, outra("000000000001"), new Uint8Array([0x89, 0x50]), { contentType: "image/png", classe: "arte", retainUntil: PRAZO });
    await assert.rejects(
      arteDoSto(sto)(TENANT, outra("000000000001")),
      (e: unknown) => e instanceof ArteRecusadaError && e.motivo === "nao_e_jpeg",
    );
    await sto.put(ctx, outra("000000000002"), new Uint8Array(MAXIMO_DA_IMAGEM + 1).fill(0xff), {
      contentType: "image/jpeg",
      classe: "arte",
      retainUntil: PRAZO,
    });
    await assert.rejects(
      arteDoSto(sto)(TENANT, outra("000000000002")),
      (e: unknown) => e instanceof ArteRecusadaError && e.motivo === "fora_do_tamanho",
    );
    await sto.put(ctx, outra("000000000003"), new Uint8Array([1, 2, 3]), { contentType: "image/jpeg", classe: "arte", retainUntil: PRAZO });
    await assert.rejects(
      arteDoSto(sto)(TENANT, outra("000000000003")),
      (e: unknown) => e instanceof ArteRecusadaError && e.motivo === "nao_e_jpeg",
    );
  });

  it("uma chave de outro tenant não chega ao STO", async () => {
    let tocou = false;
    const { storage: sto } = criarStorageFake();
    const espiao = {
      ...sto,
      head: async (...a: Parameters<typeof sto.head>) => {
        tocou = true;
        return sto.head(...a);
      },
    };
    await assert.rejects(arteDoSto(espiao)(OUTRO, CHAVE), ArteRecusadaError);
    assert.equal(tocou, false);
  });
});
