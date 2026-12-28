/**
 * O catálogo das mensagens-modelo contra as regras da Meta que se podem conferir sem lhe perguntar (KAM-553).
 *
 * Os textos são os que o fundador aprovou: a tabela do ticket é o oráculo, e não o próprio catálogo.
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";

import { PAYLOAD_DE_UM_AVISO } from "../src/entrada/contrato.ts";
import {
  MODELOS_DA_META, MODELOS_DOS_AVISOS, TEXTOS_DOS_AVISOS, componentesDe, modeloDoAviso,
  resumoDe, resumoDosComponentes,
} from "../src/modelos_da_meta/index.ts";

const TICKET = readFileSync(new URL("../../../specs/tickets/KAM-553.md", import.meta.url), "utf8");

describe("os avisos do pedido fora das 24 horas (KAM-553)", () => {
  it("são os treze textos aprovados, com o botão de cada um", () => {
    const aprovados = [...TICKET.matchAll(/^\| `(\w+)` \| .+? \| «(.+?)» \| ([^|]+?) \|$/gm)].map((l) => [l[1], l[2], l[3]]);
    assert.equal(aprovados.length, 13);
    assert.deepEqual(MODELOS_DOS_AVISOS.map((m) => [m.nome, m.corpo, m.botoes.join()]), aprovados);
    assert.deepEqual(Object.keys(TEXTOS_DOS_AVISOS), aprovados.map(([nome]) => nome));
  });

  it("cumprem as regras da Meta: os valores em ordem, nenhum na ponta, um exemplo de cada e o botão curto", () => {
    for (const m of MODELOS_DOS_AVISOS) {
      const valores = [...m.corpo.matchAll(/\{\{(\d+)\}\}/g)].map((v) => Number(v[1]));
      assert.deepEqual(valores, m.exemplos.map((_, i) => i + 1), m.nome);
      assert.doesNotMatch(m.corpo, /^\s*\{\{|\}\}\W*$/, `${m.nome}: a Meta recusa um valor na ponta`);
      assert.doesNotMatch(m.corpo, /\}\}\s*\{\{|[\n\t]| {5}/, m.nome);
      assert.ok(m.corpo.length <= 1024 && m.botoes.every((b) => b.length <= 25), m.nome);
      assert.match(m.nome, /^[a-z0-9_]+$/);
      assert.ok(m.exemplos.every((e) => e !== ""), m.nome);
    }
  });

  it("o pedido leva os exemplos, e eles não mudam o resumo que se compara com o da Meta", () => {
    const m = modeloDoAviso("payment_reference_issued")!;
    const [corpo, botoes] = componentesDe(m);
    assert.deepEqual(corpo, { type: "BODY", text: m.corpo, example: { body_text: [[...m.exemplos]] } });
    assert.deepEqual(botoes, { type: "BUTTONS", buttons: [{ type: "QUICK_REPLY", text: "Pagar o pedido" }] });
    assert.equal(resumoDosComponentes([{ type: "BODY", text: m.corpo }, botoes]), resumoDe(m));
    assert.equal("example" in componentesDe(MODELOS_DA_META[0]!)[0]!, false);
  });

  it("cada botão responde com um toque que a entrada aceita", () => {
    for (const m of MODELOS_DOS_AVISOS) assert.match(m.payload("7K2M9QXR"), PAYLOAD_DE_UM_AVISO, m.nome);
    assert.equal(modeloDoAviso("retomar_conversa"), undefined);
  });

});
