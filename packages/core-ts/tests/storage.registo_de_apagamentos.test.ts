/** O registo dos apagamentos guardado fora do servidor (KAM-576). */

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { ObjectoInexistenteError } from "../src/storage/port.ts";
import type { Motor } from "../src/storage/motor.ts";
import { registoForaDoServidor, registoNoMotor, RegistoDeForaIndisponivelError, RegistoIlegivelError, type ApagamentoRegistado } from "../src/storage/registo_de_apagamentos.ts";

const PEDIDO: ApagamentoRegistado = {
  dsarId: "00000000-0000-4000-8000-0000000000d1",
  tenantId: "00000000-0000-4000-8000-0000000000a1",
  contactId: "00000000-0000-4000-8000-0000000000c1",
  fichas: ["00000000-0000-4000-8000-0000000000c1", "00000000-0000-4000-8000-0000000000c2"],
  papel: "subcontratada",
  recebidoEm: new Date("2027-01-01T10:00:00Z"),
  prazoDias: 30,
  prazoEm: new Date("2027-01-31T10:00:00Z"),
  comecouEm: new Date("2027-01-01T10:15:00Z"),
};

function motor(truncada = false) {
  const guardados = new Map<string, Uint8Array>();
  const falso = {
    put: async (chave: string, corpo: AsyncIterable<Uint8Array>) => {
      const pedacos: Uint8Array[] = [];
      for await (const p of corpo) pedacos.push(p);
      guardados.set(chave, Buffer.concat(pedacos));
    },
    get: async (chave: string) => { if (!guardados.has(chave)) throw new ObjectoInexistenteError(); return (async function* () { yield guardados.get(chave)!; })(); },
    list: async (prefixo: string) => ({ itens: [...guardados.keys()].filter((c) => c.startsWith(prefixo)).map((chave) => ({ chave })), truncada }),
  } as unknown as Pick<Motor, "put" | "get" | "list">;
  return { falso, guardados };
}

describe("o registo dos apagamentos (KAM-576)", () => {
  it("lê o que guardou, e guardar duas vezes é um só", async () => {
    const { falso, guardados } = motor();
    const registo = registoNoMotor(falso);
    await registo.guardar(PEDIDO);
    await registo.guardar(PEDIDO);
    assert.deepEqual(await registo.ler(), [PEDIDO]);
    assert.deepEqual([...guardados.keys()], [`apagamentos/${PEDIDO.dsarId}.json`]);
    const campos = Object.keys(JSON.parse(Buffer.from([...guardados.values()][0]!).toString("utf8")) as object).sort();
    assert.deepEqual(campos, ["comecouEm", "contactId", "dsarId", "fichas", "formato", "papel", "prazoDias", "prazoEm", "recebidoEm", "tenantId"], "só identificadores e datas");
  });

  it("uma ficha que a base reposta não tem fica no registo", async () => {
    const registo = registoNoMotor(motor().falso);
    await registo.guardar(PEDIDO);
    await registo.guardar({ ...PEDIDO, fichas: [PEDIDO.contactId] });
    assert.deepEqual((await registo.ler())[0]?.fichas, PEDIDO.fichas);
  });

  it("o destino que recusa tem nome próprio, a escrever e a ler", async () => {
    const recusa = async () => { throw new Error("500"); };
    const { falso } = motor();
    await assert.rejects(registoNoMotor({ ...falso, put: recusa } as never).guardar(PEDIDO), RegistoDeForaIndisponivelError);
    await assert.rejects(registoNoMotor({ ...falso, get: recusa } as never).guardar(PEDIDO), RegistoDeForaIndisponivelError);
    await assert.rejects(registoNoMotor({ ...falso, list: recusa } as never).ler(), RegistoDeForaIndisponivelError);
  });

  it("uma lista cortada ou um registo estragado levantam: calados, traziam alguém de volta", async () => {
    await assert.rejects(registoNoMotor(motor(true).falso).ler(), RegistoIlegivelError);
    for (const texto of ["{", "{}", JSON.stringify({ formato: 1, ...PEDIDO, comecouEm: "ontem" }), JSON.stringify({ formato: 2, ...PEDIDO }), JSON.stringify({ formato: 1, ...PEDIDO, fichas: [] })]) {
      const { falso, guardados } = motor();
      guardados.set("apagamentos/x.json", Buffer.from(texto));
      await assert.rejects(registoNoMotor(falso).ler(), RegistoIlegivelError, texto);
    }
  });

  it("sem endereço não há registo; com o endereço e o resto em falta, levanta", () => {
    const secrets = { get: async () => "x" };
    assert.equal(registoForaDoServidor({ ambiente: "prod", env: {}, secrets }), null);
    assert.equal(registoForaDoServidor({ ambiente: "prod", env: { KAMBA_COPIA_STORAGE_ENDPOINT: " " }, secrets }), null);
    assert.throws(() => registoForaDoServidor({ ambiente: "prod", env: { KAMBA_COPIA_STORAGE_ENDPOINT: "https://copia.ensaio" }, secrets }));
  });
});
