/**
 * A localização do cliente, do webhook à morada em recolha (KAM-395).
 *
 * O CHR guarda-a antes de entregar o turno, e só a de um cliente que o AGR vai atender. As
 * coordenadas não aparecem em mais lado nenhum: nem na invocação, nem no registo, nem na
 * quarentena.
 */

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { Chr, type ClienteDoChr, MetricasDoChr, type PinDoCliente, ResolvedorDeCanal } from "../src/chr/index.ts";
import { explodir } from "../src/entrada/explosao.ts";
import { linhaDeCanal } from "./apoio/chr-base-falsa.ts";

const TENANT = "11111111-1111-4111-8111-111111111111";
const CANAL = "22222222-2222-4222-8222-222222222222";
const CONTACTO = "33333333-3333-4333-8333-333333333333";
const CONVERSA = "44444444-4444-4444-8444-444444444444";
const PNID = "999000000000001";
const PIN = { latitude: -8.838333, longitude: 13.234444 };

function evento(mensagem: Readonly<Record<string, unknown>> = { type: "location", location: PIN }) {
  const { eventos } = explodir(
    {
      object: "whatsapp_business_account",
      entry: [
        {
          id: "999000000000002",
          changes: [
            {
              field: "messages",
              value: {
                metadata: { phone_number_id: PNID },
                messages: [{ id: "wamid.PIN999", from: "244 999 000 001", from_user_id: "AO.BSUID.999", ...mensagem }],
              },
            },
          ],
        },
      ],
    },
    "a".repeat(64),
  );
  return eventos[0]!;
}

function chr(opcoes: { modo?: string; papel?: string; estado?: string; pnid?: string; falha?: boolean; sem?: boolean } = {}) {
  const pedidos: Parameters<PinDoCliente>[0][] = [];
  /** Tudo o que o CHR deixou sair, menos o que deu a quem guarda o pin. */
  const visto: unknown[] = [];
  /** A ordem: o pin guarda-se antes de o AGR saber da mensagem. */
  const ordem: string[] = [];
  const base: ClienteDoChr = {
    query: async (sql: string, parametros: readonly unknown[] = []) => {
      visto.push(parametros);
      if (sql.includes("INSERT INTO platform.conversations")) return { rows: [{ id: CONVERSA, mode: opcoes.modo ?? "bot" }] };
      if (sql.includes("FROM platform.contacts")) return { rows: [{ papel: opcoes.papel ?? "cliente" }] };
      return { rows: [] };
    },
  };
  const instancia = new Chr({
    resolvedor: new ResolvedorDeCanal({
      query: async (_sql, parametros = []) =>
        parametros[0] === (opcoes.pnid ?? PNID)
          ? { rows: [linhaDeCanal({ tenant_id: TENANT, channel_id: CANAL, ...(opcoes.estado ? { estado_tenant: opcoes.estado } : {}) })] }
          : { rows: [] },
    }),
    contacto: async () => ({ contactId: CONTACTO }),
    entrega: {
      agr: async (i) => {
        ordem.push("agr");
        visto.push(i);
      },
      dono: async (i) => {
        visto.push(i);
      },
    },
    quarentena: async (e, motivo) => {
      visto.push(e, motivo);
    },
    metricas: new MetricasDoChr(),
    registar: (campos) => visto.push(campos),
    comTenant: async (_tenant, trabalho) => trabalho(base),
    ...(opcoes.sem === true
      ? {}
      : {
          pin: async (pedido) => {
            if (opcoes.falha === true) throw new Error("base em baixo");
            ordem.push("pin");
            pedidos.push(pedido);
          },
        }),
  });
  return { instancia, pedidos, visto, ordem };
}

/** Sem os instantes: `00:38:38.834Z` tem um `8.83`, e o ensaio falhava conforme a hora (KAM-516). */
const semCoordenadas = (visto: unknown) =>
  assert.doesNotMatch(JSON.stringify(visto).replace(/\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z/g, ""), /8\.83|13\.23/);

describe("o pin do cliente (KAM-395)", () => {
  it("a procura das coordenadas não confunde uma hora com uma coordenada, e apanha-as também cortadas", () => {
    semCoordenadas([{ em: new Date("2026-12-27T00:38:38.834Z") }, "2026-12-27T00:13:13.234Z"]);
    for (const fuga of [PIN, { t: "2026-12-27T00:38:38.834Z", lat: -8.83 }, "13.23", "geo:-8.838333,13.234444"]) {
      assert.throws(() => semCoordenadas([fuga]));
    }
  });

  it("guarda-se com o tenant e o contacto, antes de o turno ir ao AGR, que não leva coordenadas", async () => {
    const { instancia, pedidos, visto, ordem } = chr();
    assert.equal((await instancia.tratar(evento())).desfecho, "encaminhado");
    assert.deepEqual(pedidos, [{ tenantId: TENANT, contactId: CONTACTO, pin: PIN }]);
    assert.deepEqual(ordem, ["pin", "agr"]);
    semCoordenadas(visto);
  });

  it("não se guarda o do dono, o de uma conversa com um colega, nem o de uma loja parada", async () => {
    for (const opcoes of [{ papel: "dono" }, { modo: "humano" }, { modo: "pausada" }, { estado: "suspenso" }]) {
      const { instancia, pedidos, visto } = chr(opcoes);
      await instancia.tratar(evento());
      assert.equal(pedidos.length, 0, JSON.stringify(opcoes));
      semCoordenadas(visto);
    }
  });

  it("um número que ninguém conhece vai à quarentena sem as coordenadas", async () => {
    const { instancia, pedidos, visto } = chr({ pnid: "999000000000009" });
    await instancia.tratar(evento());
    assert.equal(pedidos.length, 0);
    assert.ok(visto.length > 0);
    semCoordenadas(visto);
  });

  it("se não se consegue guardar, o turno não vai, e o job repete", async () => {
    const { instancia, ordem } = chr({ falha: true });
    await assert.rejects(instancia.tratar(evento()));
    assert.deepEqual(ordem, []);
  });

  it("um sítio fora de Angola, ou a flag desligada, chega ao AGR sem se guardar", async () => {
    const fora = chr();
    await fora.instancia.tratar(evento({ type: "location", location: { latitude: 38.7, longitude: -9.1 } }));
    assert.deepEqual(fora.ordem, ["agr"]);
    const desligada = chr({ sem: true });
    await desligada.instancia.tratar(evento());
    assert.deepEqual(desligada.ordem, ["agr"]);
  });
});
