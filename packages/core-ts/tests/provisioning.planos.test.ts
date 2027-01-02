/** As cópias que a criação de lojas faz de ficheiros que não vão na imagem (KAM-530). */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";

import { DURACAO_DO_ORCAMENTO, MODELOS_DA_CHAVE } from "../src/offboarding/litellm.ts";
import { DIREITOS_DO_PLANO, FRACCAO_DO_ORCAMENTO, PLANO_INICIAL, orcamentoDoPlano } from "../src/provisioning/planos.ts";

const ler = (caminho: string) => readFileSync(new URL(`../../../${caminho}`, import.meta.url), "utf8");

describe("KAM-530 — as cópias batem com o original", () => {
  for (const plano of [PLANO_INICIAL, "vendedor"]) it(`os direitos do plano ${plano} são os do registry/plans.yaml`, () => {
    const inicio = `\n  ${plano}:\n`;
    const resto = ler("registry/plans.yaml").split(inicio)[1] ?? "";
    const lidos: Record<string, Record<string, number>> = {};
    let modulo = "";
    // O bloco do plano acaba na primeira linha que recue para o nível dos planos.
    for (const linha of resto.split(/\n {0,2}\S/)[0]!.split("\n")) {
      const doModulo = /^ {6}- modulo: (\w+)$/.exec(linha);
      const limite = /^ {10}(\w+): (\d+)$/.exec(linha);
      if (doModulo !== null) lidos[(modulo = doModulo[1]!)] = {};
      else if (limite !== null) lidos[modulo]![limite[1]!] = Number(limite[2]);
    }
    assert.ok(Object.keys(lidos).length > 0, "o ficheiro mudou de forma");
    assert.deepEqual(DIREITOS_DO_PLANO[plano], lidos);
  });

  it("os modelos, o ciclo e a fracção da chave são os do infra/llm/chaves.py", () => {
    const python = ler("infra/llm/chaves.py");
    const de = (nome: string) => new RegExp(`^${nome}: Final = (.+)$`, "m").exec(python)?.[1];
    assert.equal(de("MODELOS_DA_CHAVE"), `(${MODELOS_DA_CHAVE.map((m) => `"${m}"`).join(", ")})`);
    assert.equal(de("DURACAO"), `"${DURACAO_DO_ORCAMENTO}"`);
    assert.equal(Number(de("FRACCAO_DO_ORCAMENTO")), FRACCAO_DO_ORCAMENTO);
  });

  it("o orçamento é a fracção da mensalidade, e sem uma mensalidade positiva não há", () => {
    const de = (valor?: string) => orcamentoDoPlano({ KAMBA_LLM_MENSALIDADE_USD_FREE: valor }, "free");
    assert.equal(de("49"), 7.35);
    for (const mau of [undefined, "", " ", "0", "-3", "45 000", "Infinity"]) assert.equal(de(mau), null, String(mau));
  });
});
