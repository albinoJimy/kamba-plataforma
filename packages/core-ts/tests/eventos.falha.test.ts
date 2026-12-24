/** O que se guarda de um erro técnico, sem a mensagem (KAM-456). */

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { ERRO_TECNICO, erroSemMensagem } from "../src/eventos/falha.ts";

const TELEFONE = "923456789";

describe("erroSemMensagem", () => {
  it("diz a classe e o lugar, e nunca a mensagem", () => {
    const guardado = erroSemMensagem(new RangeError(`telefone ${TELEFONE}`));
    assert.match(guardado, /^erro_tecnico:RangeError em eventos\.falha\.test\.ts:\d+$/);
  });

  it("diz o SQLSTATE de um erro da base, e não o valor que a base recusou", () => {
    const erro = Object.assign(new Error(`invalid input syntax for type uuid: "${TELEFONE}"`), {
      code: "22P02",
    });
    assert.match(erroSemMensagem(erro), /^erro_tecnico:Error sqlstate=22P02 em /);
    assert.ok(!erroSemMensagem(erro).includes(TELEFONE));
  });

  it("o lugar é o nosso código, e não o condutor da base", () => {
    const erro = new Error("x");
    const pilha = (...linhas: string[]) => {
      erro.stack = ["Error: x", ...linhas].join("\n");
      return erroSemMensagem(erro);
    };
    const pg = "    at Client.query (/app/node_modules/.pnpm/pg@8.23.1/node_modules/pg/lib/client.js:694:17)";
    const node = "    at process.processTicksAndRejections (node:internal/process/task_queues.js:103:5)";
    const nosso = "    at async efeito (file:///app/packages/core-ts/src/storage/s3.ts:210:5)";
    assert.equal(pilha(pg, node, nosso), "erro_tecnico:Error em s3.ts:210");
    assert.equal(pilha(pg, node), "erro_tecnico:Error");
    const instalado = "    at efeito (/app/node_modules/@kamba/core-ts/dist/eventos/efeito.js:12:5)";
    assert.equal(pilha(pg, instalado), "erro_tecnico:Error em efeito.js:12");
  });

  it("um `code` do Node não passa por SQLSTATE", () => {
    for (const code of ["EPIPE", "E2BIG", "ECONNREFUSED"]) {
      assert.ok(!erroSemMensagem(Object.assign(new Error("x"), { code })).includes("sqlstate"), code);
    }
  });

  it("um `code` que não é um SQLSTATE cai", () => {
    const erro = Object.assign(new Error("x"), { code: `tel:${TELEFONE}` });
    assert.ok(!erroSemMensagem(erro).includes(TELEFONE));
  });

  it("o texto que o JSON.parse cita não passa", () => {
    let apanhado: unknown;
    try {
      JSON.parse(`${TELEFONE} quero a azul`);
    } catch (erro) {
      apanhado = erro;
    }
    const guardado = erroSemMensagem(apanhado);
    assert.match(guardado, /^erro_tecnico:SyntaxError/);
    assert.ok(!guardado.includes("azul") && !guardado.includes(TELEFONE));
  });

  it("uma mensagem que imita uma linha da pilha não passa por lugar", () => {
    const guardado = erroSemMensagem(new Error("x\n    at quero-a-azul.ts:92345:1"));
    assert.ok(!guardado.includes("azul"), guardado);
    const mudada = new Error("quero");
    mudada.stack = "Error: outra\n    at quero-a-azul.ts:92345:1";
    assert.equal(erroSemMensagem(mudada), "erro_tecnico:Error");
  });

  it("o que não é um Error fica só o código", () => {
    assert.equal(erroSemMensagem(TELEFONE), ERRO_TECNICO);
    assert.equal(erroSemMensagem(undefined), ERRO_TECNICO);
  });
});
