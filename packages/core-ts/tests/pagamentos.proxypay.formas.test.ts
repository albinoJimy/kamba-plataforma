/**
 * As formas que só a *sandbox* mostra (KAM-278): cada uma fica **tratada** ou
 * **recusada**, com ensaio, até a corrida com as chaves dizer qual é a real.
 *
 * ```text
 * valor e comissao como numero JSON   recusa: ja passaram por virgula flutuante
 * hora sem fuso                       recusa: UTC e Luanda distam uma hora
 * hora com +HH:MM ou +HHMM            trata: normaliza para UTC
 * entidade como numero (123)          trata: e a mesma que "00123" (G2)
 * validade so ao dia                  o PUT manda sempre o instante inteiro
 * ```
 *
 * Medido pelo KAM-267 contra um servidor local; a forma real fica no bloco do
 * KAM-278 depois da corrida na *sandbox*.
 */

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { mesmaEntidade, proxypay } from "../src/pagamentos/index.ts";
import { ProviderError } from "../src/pagamentos/tipos.ts";
import { type Ambiente, CONTA_A, _chave, ambiente } from "./pagamentos.proxypay.banco.ts";

const BOM = {
  id: "910000001",
  reference_id: "100000001",
  amount: "1500.00",
  fee: "15.00",
  datetime: "2026-12-02T10:00:00.000Z",
  custom_fields: { charge: "x" },
};

describe("proxypay/formas: o valor e a hora", () => {
  it("valor ou comissao como numero JSON: recusa", () => {
    assert.throws(() => proxypay.lerPagamentoRps({ ...BOM, amount: 1500 }), ProviderError);
    assert.throws(() => proxypay.lerPagamentoRps({ ...BOM, fee: 15 }), ProviderError);
  });

  it("hora sem fuso: recusa", () => {
    for (const datetime of ["2026-12-02T10:00:00", "2026-12-02T10:00:00.000", "2026-12-02 10:00:00Z"]) {
      assert.throws(() => proxypay.lerPagamentoRps({ ...BOM, datetime }), ProviderError, datetime);
    }
  });

  it("hora noutro fuso, com ou sem dois-pontos: normaliza para UTC", () => {
    for (const datetime of ["2026-12-02T11:00:00+01:00", "2026-12-02T11:00:00+0100", "2026-12-02T09:00:00-0100"]) {
      assert.equal(proxypay.lerPagamentoRps({ ...BOM, datetime }).ocorridoEm, "2026-12-02T10:00:00.000Z", datetime);
    }
  });
});

describe("proxypay/formas: a entidade (G2)", () => {
  it("com e sem zeros a esquerda e a mesma; um numero diferente nao", () => {
    assert.equal(mesmaEntidade("00123", "123"), true);
    assert.equal(mesmaEntidade("123", "00123"), true);
    assert.equal(mesmaEntidade("00123", "12300"), false);
    assert.equal(mesmaEntidade("00123", "00124"), false);
    assert.equal(mesmaEntidade("0", "00000"), true);
    assert.equal(mesmaEntidade("A0123", "0123"), false, "so algarismos se normalizam");
  });

  it("o entity_id como numero JSON le-se como texto", () => {
    assert.equal(proxypay.lerPagamentoRps({ ...BOM, entity_id: 123 }).entidade, "123");
  });
});

describe("proxypay/formas: a validade", () => {
  it("o PUT leva sempre o instante inteiro, e nunca so a data", async () => {
    const a: Ambiente = await ambiente();
    try {
      const pedido = a.pedido(CONTA_A);
      const r = await a.adaptador.createCharge(pedido);
      assert.equal(r.kind, "referencia");
      const ref = a.servidor.conta(_chave(CONTA_A.credenciaisRef)).referencias.get(r.kind === "referencia" ? r.referencia : "");
      assert.match(ref?.end_datetime ?? "", /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/);
    } finally {
      await a.fechar();
    }
  });
});
