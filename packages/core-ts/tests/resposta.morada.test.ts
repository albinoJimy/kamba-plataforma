/** A marca da morada no resumo do pedido (KAM-398). Com a cifra e a base: `tests_bd/resposta.bd.test.ts`. */

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { MARCA_DA_MORADA_NO_RESUMO, MAXIMO_DA_MORADA_ENVIADA, comAMorada, moradaNumaLinha } from "../src/resposta/index.ts";

const RESUMO = `Total: 15 500 Kz\nEntrega ao domicílio: ${MARCA_DA_MORADA_NO_RESUMO}\nSe desistir, basta não pagar.`;
const PIN = { latitude: -8.83, longitude: 13.23 };

describe("moradaNumaLinha", () => {
  it("junta o que há, sem quebras de linha e sem graus", () => {
    const [bairro, referencia] = ["Cassenda", "Rua 21,\n casa azul"];
    assert.equal(moradaNumaLinha({ bairro, referencia, pin: PIN }), "Cassenda, Rua 21, casa azul, localização enviada");
    assert.equal(moradaNumaLinha({ bairro: null, referencia, pin: null }), "Rua 21, casa azul");
    assert.equal(moradaNumaLinha({ bairro: null, referencia: null, pin: PIN }), "localização enviada");
    assert.equal(moradaNumaLinha({ bairro: null, referencia: " \n ", pin: null }), null);
  });

  it("uma comprida corta-se pelo meio, e ficam a rua e a correcção do fim", () => {
    const saiu = moradaNumaLinha({ bairro: null, referencia: `Rua 21 ${"𝓐".repeat(300)} / é a casa 7`, pin: null }) ?? "";
    assert.equal([...saiu].length, MAXIMO_DA_MORADA_ENVIADA);
    assert.match(saiu, /^Rua 21 𝓐+ … 𝓐+ \/ é a casa 7$/u);
  });
});

describe("comAMorada", () => {
  it("troca a marca, ou tira a linha se não há morada", async () => {
    const corpo = { tipo: "texto", texto: RESUMO } as const;
    assert.deepEqual(await comAMorada(corpo, async () => "Rua $& 21"), {
      tipo: "texto",
      texto: RESUMO.replace(MARCA_DA_MORADA_NO_RESUMO, () => "Rua $& 21"),
    });
    assert.deepEqual(await comAMorada(corpo, async () => null), {
      tipo: "texto",
      texto: "Total: 15 500 Kz\nSe desistir, basta não pagar.",
    });
  });

  it("sem a marca não se lê a morada", async () => {
    const corpo = { tipo: "texto", texto: "Olá" } as const;
    assert.equal(await comAMorada(corpo, async () => assert.fail("leu a morada sem precisar")), corpo);
  });
});
