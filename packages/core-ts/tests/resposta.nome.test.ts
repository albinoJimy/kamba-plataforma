/** A marca do nome no resumo do pedido (KAM-398). Com a cifra e a base: `tests_bd/resposta.bd.test.ts`. */

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { CifraInvalidaError, ContactoApagadoError, DekDestruidaError } from "../src/identity/index.ts";
import { MARCA_DO_NOME, MAXIMO_DO_NOME_ENVIADO, comONome, nomePelaIdentidade } from "../src/resposta/index.ts";

const RESUMO = `Sou o assistente.\nNome: ${MARCA_DO_NOME}\nCamisa Azul\nTotal: 12 500 Kz`;
const SEM_A_LINHA = "Sou o assistente.\nCamisa Azul\nTotal: 12 500 Kz";
const BOTOES = [{ id: "confirm:a", titulo: "Confirmar" }];

describe("comONome", () => {
  const texto = async (nome: string | null, corpo: Parameters<typeof comONome>[0]): Promise<string> => {
    const saiu = await comONome(corpo, async () => nome);
    assert.ok("texto" in saiu);
    return saiu.texto;
  };

  it("troca a marca nos três corpos com texto, e não mexe no resto", async () => {
    const esperado = RESUMO.replace(MARCA_DO_NOME, "Zuleica Ndembo");
    assert.equal(await texto("Zuleica Ndembo", { tipo: "texto", texto: RESUMO }), esperado);
    assert.deepEqual(await comONome({ tipo: "botoes", texto: RESUMO, botoes: BOTOES }, async () => "Zuleica Ndembo"), {
      tipo: "botoes",
      texto: esperado,
      botoes: BOTOES,
    });
    assert.equal(await texto("Zuleica Ndembo", { tipo: "lista", texto: RESUMO, titulo: "Ver", linhas: BOTOES }), esperado);
  });

  it("sem nome sai a linha inteira", async () => {
    assert.equal(await texto(null, { tipo: "botoes", texto: RESUMO, botoes: BOTOES }), SEM_A_LINHA);
  });

  it("um nome com sinais de substituição sai como se escreveu", async () => {
    assert.match(await texto("Ana $& $1", { tipo: "texto", texto: RESUMO }), /^Nome: Ana \$& \$1$/m);
  });

  it("um nome comprido corta-se, por letras inteiras", async () => {
    const saiu = await texto("𝓐".repeat(120), { tipo: "texto", texto: `Nome: ${MARCA_DO_NOME}` });
    assert.equal(saiu, `Nome: ${"𝓐".repeat(MAXIMO_DO_NOME_ENVIADO - 1)}…`);
  });

  it("se com o nome não coubesse, sai sem a linha e a mensagem não se perde", async () => {
    const cheio = `Nome: ${MARCA_DO_NOME}\n${"x".repeat(1_010)}`;
    assert.equal(await texto("Zuleica Ndembo", { tipo: "botoes", texto: cheio, botoes: BOTOES }), "x".repeat(1_010));
    assert.match(await texto("Zuleica Ndembo", { tipo: "texto", texto: cheio }), /^Nome: Zuleica Ndembo\n/);
  });

  it("sem a marca não se lê o nome", async () => {
    const nunca = async (): Promise<string | null> => assert.fail("leu o nome sem precisar");
    const corpo = { tipo: "texto", texto: "Olá" } as const;
    assert.equal(await comONome(corpo, nunca), corpo);
    const modelo = { tipo: "template", nome: "a", idioma: "pt_PT", parametros: [MARCA_DO_NOME] } as const;
    assert.equal(await comONome(modelo, nunca), modelo);
  });
});

describe("nomePelaIdentidade", () => {
  function montar(comAbertura: () => Promise<never>) {
    const devolvidas: unknown[] = [];
    const registos: unknown[] = [];
    const ler = nomePelaIdentidade({
      identidade: { comAbertura },
      tomar: async () => ({ query: async () => ({ rows: [] }) }),
      devolver: (_l, erro) => {
        devolvidas.push(erro ?? "limpa");
      },
      log: { error: (r: unknown) => registos.push(r) } as never,
    });
    return { ler, devolvidas, registos };
  }

  it("um contacto apagado, ou uma cifra que não abre, não tem nome; e a cifra regista-se sem o valor", async () => {
    for (const erro of [new ContactoApagadoError(), new DekDestruidaError(), new CifraInvalidaError("de ensaio")]) {
      const m = montar(async () => Promise.reject(erro));
      assert.equal(await m.ler("t1", "c1"), null);
      assert.deepEqual(m.devolvidas, ["limpa"]);
      assert.deepEqual(
        m.registos,
        erro instanceof CifraInvalidaError ? [{ outcome: "nome_nao_abre", tenant_id: "t1" }] : [],
      );
    }
  });

  it("a base de identidade em baixo sobe, e a ligação volta com o erro", async () => {
    const erro = new Error("identidade em baixo");
    const m = montar(async () => Promise.reject(erro));
    await assert.rejects(m.ler("t1", "c1"), /identidade em baixo/);
    assert.deepEqual(m.devolvidas, [erro]);
  });
});
