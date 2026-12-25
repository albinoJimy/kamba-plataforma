/**
 * A imagem do cliente, do webhook à invocação (KAM-384).
 *
 * Com a flag, a legenda é o texto da mensagem, e a imagem guarda-se pelo MED com a política do
 * cliente. Só depois do consentimento, e só quando o assistente é que responde. A legenda não vai
 * ao registo, à quarentena nem à invocação.
 */

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { Chr, type ClienteDoChr, type ConsentimentoDoChr, MetricasDoChr, ResolvedorDeCanal, SQL_TRANSFERENCIA_POR_PAGAR } from "../src/chr/index.ts";
import { explodir, TEXTO_MAXIMO } from "../src/entrada/explosao.ts";
import type { PedidoDeMidia, ResultadoDeMidia } from "../src/med/index.ts";
import { linhaDeCanal } from "./apoio/chr-base-falsa.ts";

const TENANT = "11111111-1111-4111-8111-111111111111";
const CANAL = "22222222-2222-4222-8222-222222222222";
const CONTACTO = "33333333-3333-4333-8333-333333333333";
const CONVERSA = "44444444-4444-4444-8444-444444444444";
const ASSET = "66666666-6666-4666-8666-666666666666";
const PNID = "999000000000001";
const MEDIA_DA_META = "999123456789";
const LEGENDA = "tem este em azul?";

function evento(imagem: unknown = { id: MEDIA_DA_META, mime_type: "image/jpeg", caption: LEGENDA }, resto = {}) {
  const mensagem = { id: "wamid.IMG999", from: "244 999 000 001", from_user_id: "AO.BSUID.999", type: "image", image: imagem, ...resto };
  const { eventos } = explodir(
    {
      object: "whatsapp_business_account",
      entry: [
        {
          id: "999000000000002",
          changes: [{ field: "messages", value: { metadata: { phone_number_id: PNID }, messages: [mensagem] } }],
        },
      ],
    },
    "a".repeat(64),
  );
  return eventos[0]!;
}

const ARMAZENADA: ResultadoDeMidia = { estado: "armazenado", assetId: ASSET, referencia: `media://${ASSET}`, repetido: false };

interface Opcoes {
  modo?: string;
  papel?: string;
  estado?: string;
  vertical?: string;
  pnid?: string;
  desligada?: boolean;
  resposta?: ResultadoDeMidia;
  consentimento?: ConsentimentoDoChr;
  /** KAM-402: a flag, e se o cliente tem uma transferencia por pagar. */
  comprovativos?: boolean;
  porPagar?: boolean;
}

function chr(opcoes: Opcoes = {}) {
  const pedidos: PedidoDeMidia[] = [];
  const textos: unknown[] = [];
  const aoAgr: unknown[] = [];
  const aoDono: { mensagem?: unknown }[] = [];
  /** O registo e a quarentena: onde a legenda nunca entra. */
  const visto: unknown[] = [];
  const base: ClienteDoChr = {
    query: async (sql: string, parametros: readonly unknown[] = []) => {
      if (sql.includes("INSERT INTO platform.conversations")) return { rows: [{ id: CONVERSA, mode: opcoes.modo ?? "bot" }] };
      if (sql === SQL_TRANSFERENCIA_POR_PAGAR) return { rows: [{ por_pagar: opcoes.porPagar ?? false }] };
      if (sql.includes("FROM platform.contacts")) return { rows: [{ papel: opcoes.papel ?? "cliente" }] };
      if (sql.includes("INSERT INTO platform.agent_messages")) textos.push(parametros[4]);
      return { rows: [] };
    },
  };
  const instancia = new Chr({
    resolvedor: new ResolvedorDeCanal({
      query: async (_sql, parametros = []) =>
        parametros[0] === (opcoes.pnid ?? PNID)
          ? {
              rows: [
                linhaDeCanal({
                  tenant_id: TENANT,
                  channel_id: CANAL,
                  ...(opcoes.estado ? { estado_tenant: opcoes.estado } : {}),
                  ...(opcoes.vertical ? { vertical: opcoes.vertical } : {}),
                }),
              ],
            }
          : { rows: [] },
    }),
    contacto: async () => ({ contactId: CONTACTO }),
    entrega: {
      agr: async (i) => void aoAgr.push(i),
      dono: async (i) => void aoDono.push(i),
    },
    quarentena: async (e, motivo) => void visto.push(e, motivo),
    metricas: new MetricasDoChr(),
    registar: (campos) => visto.push(campos),
    comTenant: async (_tenant, trabalho) => trabalho(base),
    midia: async (pedido) => {
      pedidos.push(pedido);
      return opcoes.resposta ?? ARMAZENADA;
    },
    ...(opcoes.consentimento ? { consentimento: opcoes.consentimento } : {}),
    ...(opcoes.desligada ? {} : { imagemDoCliente: true }),
    comprovativos: opcoes.comprovativos ?? false,
  });
  return { instancia, pedidos, textos, aoAgr, aoDono, visto };
}

type Invocada = { type: string; message_id?: string; asset_id?: string };

describe("a legenda na explosao (KAM-384)", () => {
  it("sai limpa e cortada como um texto, e so de uma `image`", () => {
    assert.equal(evento().legenda, LEGENDA);
    assert.equal(evento({ id: MEDIA_DA_META, caption: "  a\u0000b " }).legenda, "ab");
    assert.equal(Array.from(evento({ id: MEDIA_DA_META, caption: "é".repeat(5000) }).legenda ?? "").length, TEXTO_MAXIMO);
    for (const caption of [undefined, "", "   ", 7, null]) {
      assert.equal("legenda" in evento({ id: MEDIA_DA_META, caption }), false, String(caption));
    }
    assert.equal("legenda" in evento({ caption: LEGENDA }, { type: "video" }), false);
    assert.equal("legenda" in evento({ caption: LEGENDA }, { type: "document" }), false, "o tipo e que manda");
    assert.equal("texto" in evento(), false, "o CHR e que sabe se quem escreve e um cliente");
  });
});

describe("a imagem de um cliente (KAM-384)", () => {
  it("a legenda grava-se como texto, e a invocacao leva as duas referencias e mais nada", async () => {
    const { instancia, pedidos, textos, aoAgr, visto } = chr();
    assert.equal((await instancia.tratar(evento())).desfecho, "encaminhado");
    assert.deepEqual(textos, [LEGENDA]);
    assert.equal(pedidos.length, 1);
    assert.equal(pedidos[0]?.doCliente, true);
    const [invocada] = aoAgr as Invocada[];
    assert.equal(invocada?.type, "image");
    assert.equal(invocada?.asset_id, ASSET);
    assert.equal(typeof invocada?.message_id, "string");
    assert.doesNotMatch(JSON.stringify([aoAgr, visto]), /azul|999123456789/);
  });

  it("sem legenda vai a referencia, e nenhum texto", async () => {
    const { instancia, textos, aoAgr } = chr();
    await instancia.tratar(evento({ id: MEDIA_DA_META }));
    const [invocada] = aoAgr as Invocada[];
    assert.deepEqual([textos.length, invocada?.asset_id, invocada?.message_id], [0, ASSET, undefined]);
  });

  it("a que o MED nao guardou vai sem referencia, e a legenda le-se na mesma", async () => {
    const respostas: ResultadoDeMidia[] = [
      { estado: "falhou", assetId: ASSET, tentativas: 1 },
      { estado: "pendente", assetId: ASSET },
      { estado: "rejeitado", assetId: ASSET, motivo: "tipo_nao_permitido", resposta: "x" },
    ];
    for (const resposta of respostas) {
      const { instancia, textos, aoAgr } = chr({ resposta });
      await instancia.tratar(evento());
      assert.deepEqual([textos, (aoAgr as Invocada[])[0]?.asset_id], [[LEGENDA], undefined], resposta.estado);
    }
  });

  it("nao se guarda com um colega a responder, numa loja parada, nem fora do Vendedor", async () => {
    for (const opcoes of [{ modo: "humano" }, { modo: "pausada" }, { estado: "suspenso" }, { vertical: "servicos" }]) {
      const { instancia, pedidos } = chr(opcoes);
      await instancia.tratar(evento());
      assert.equal(pedidos.length, 0, JSON.stringify(opcoes));
    }
  });

  it("antes do consentimento guarda-se so a legenda, e o «PARAR» nela vale", async () => {
    const vistos: (string | null)[] = [];
    const consentimento: ConsentimentoDoChr = async ({ texto, modo }) => {
      vistos.push(texto);
      return { invocaAgr: false, modo };
    };
    const { instancia, pedidos, textos } = chr({ consentimento });
    assert.equal((await instancia.tratar(evento())).desfecho, "barrado_pelo_consentimento");
    assert.deepEqual([pedidos.length, textos], [0, [LEGENDA]]);
    const comColega = chr({ consentimento, modo: "humano" });
    await comColega.instancia.tratar(evento({ id: MEDIA_DA_META, caption: "PARAR" }));
    assert.deepEqual(vistos, [LEGENDA, "PARAR"]);
  });

  it("a legenda do dono fica como estava, e a foto dele guarda-se com a politica dele", async () => {
    const { instancia, pedidos, textos } = chr({ papel: "dono" });
    await instancia.tratar(evento());
    assert.deepEqual([textos, pedidos.length, pedidos[0]?.doCliente], [[], 1, undefined]);
  });

  it("um numero que ninguem conhece vai a quarentena sem a legenda", async () => {
    const { instancia, visto } = chr({ pnid: "999000000000009" });
    await instancia.tratar(evento());
    assert.ok(visto.length > 0);
    assert.doesNotMatch(JSON.stringify(visto), /azul/);
  });

  it("o colega que responde le a legenda", async () => {
    const { instancia, aoDono } = chr({ modo: "humano" });
    await instancia.tratar(evento());
    assert.deepEqual(aoDono[0]?.mensagem, { waType: "image", texto: LEGENDA });
  });

  it("com a flag desligada nada muda: nem se guarda, nem se le a legenda", async () => {
    const { instancia, pedidos, textos, aoAgr } = chr({ desligada: true });
    await instancia.tratar(evento());
    const [invocada] = aoAgr as Invocada[];
    assert.deepEqual([pedidos.length, textos.length, invocada?.asset_id, invocada?.message_id], [0, 0, undefined, undefined]);
  });
});

describe("o ficheiro que pode ser um comprovativo (KAM-402)", () => {
  const documento = () =>
    evento(undefined, {
      type: "document",
      document: { id: MEDIA_DA_META, mime_type: "application/pdf", caption: LEGENDA, filename: "conta-da-ana.pdf" },
    });

  it("o PDF de quem tem uma transferencia por pagar guarda-se, e a legenda le-se", async () => {
    const { instancia, pedidos, textos, aoAgr, visto } = chr({ comprovativos: true, porPagar: true });
    await instancia.tratar(documento());
    const [pedido] = pedidos;
    assert.deepEqual(
      [pedido?.waType, pedido?.contentTypeAnunciado, pedido?.doCliente, pedido?.insiste],
      ["document", "application/pdf", true, true],
    );
    // O contrato só leva `asset_id` numa `image`: o AGR encontra o PDF pelo `wamid`.
    const [invocada] = aoAgr as Invocada[];
    assert.deepEqual([textos, invocada?.type, invocada?.asset_id], [[LEGENDA], "document", undefined]);
    assert.doesNotMatch(JSON.stringify([aoAgr, visto, pedidos]), /conta-da-ana/);
  });

  it("sem transferencia por pagar o PDF nao se guarda, e a imagem guarda-se como dantes", async () => {
    const { instancia, pedidos, textos } = chr({ comprovativos: true });
    await instancia.tratar(documento());
    assert.deepEqual([pedidos.length, textos], [0, [LEGENDA]]);
    await instancia.tratar(evento());
    assert.deepEqual([pedidos.length, pedidos[0]?.insiste], [1, undefined]);
  });

  it("so de um cliente, no Vendedor, com o assistente a responder", async () => {
    for (const opcoes of [{ papel: "dono" }, { modo: "humano" }, { vertical: "servicos" }, { desligada: true }]) {
      const { instancia, pedidos } = chr({ comprovativos: true, porPagar: true, ...opcoes });
      await instancia.tratar(documento());
      assert.equal(pedidos.length, 0, JSON.stringify(opcoes));
    }
  });

  it("com a flag desligada nada muda: nem o PDF, nem a legenda dele, nem a insistencia", async () => {
    const { instancia, pedidos, textos } = chr({ porPagar: true });
    await instancia.tratar(documento());
    assert.deepEqual([pedidos.length, textos.length], [0, 0]);
    await instancia.tratar(evento());
    assert.equal(pedidos[0]?.insiste, undefined);
  });
});
