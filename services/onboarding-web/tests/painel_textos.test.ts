/** Os textos que os guiões do painel mostram ao dono levam acentos (achado da volta no telefone de 2026-12-26). */

import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { test } from "node:test";

import { TTL_MINUTOS } from "@kamba/core-ts/inscricao";

import { paginaDosContratos } from "../src/contratos/pagina.ts";
import { paginaDeRecusa, paginaDeRegisto } from "../src/pagina.ts";
import { paginaDoCodigoDaLigacao, paginaSemSessao } from "../src/painel/pagina.ts";
import { VALIDADE_DO_CODIGO } from "../src/procurar_o_sms.ts";

const N = "0123456789abcdef0123456789abcdef";
const PASTA = new URL("../src/painel/", import.meta.url);
const SEM_ACENTO =
  /\b(nao|ha|ja|so|codigo|numero|telemovel|sessao|ligacao|pagina|preco|alteracao|alteracoes|possivel|varias|peca|esta certo)\b/i;

test("nenhum texto de um guião do painel perde os acentos", () => {
  let vistos = 0;
  const achados: string[] = [];
  for (const nome of readdirSync(PASTA).filter((n) => n.endsWith(".ts"))) {
    // Um texto ao dono tem um espaço e começa por maiúscula; os nomes de campos e de rotas não.
    for (const [, texto] of readFileSync(new URL(nome, PASTA), "utf8").matchAll(/'(\p{Lu}[^'\n]* [^'\n]*)'/gu)) {
      vistos += 1;
      if (SEM_ACENTO.test(texto!)) achados.push(`${nome}: ${texto}`);
    }
  }
  assert.ok(vistos > 40, `só se leram ${vistos} textos: a leitura deixou de os ver`);
  assert.deepEqual(achados, []);
});

test("a página pública do registo e a de recusa também não (KAM-511)", () => {
  const registo = paginaDeRegisto({ desafio: "d", dificuldade: 1, nonce: N, chave: "c", token: "", documentos: true });
  const guiao = /<script[^>]*>([^]*)<\/script>/.exec(registo)?.[1] ?? assert.fail("sem guião");
  // No HTML, o que fica entre etiquetas; no guião, os textos com um espaço que começam por maiúscula.
  const doHtml = [registo.replace(/<(style|script)[^]*?<\/\1>/g, ""), paginaDeRecusa(true)].flatMap((h) => h.replace(/<[^>]+>/g, "\n").split("\n"));
  const doGuiao = [...guiao.matchAll(/"(\p{Lu}[^"\n]* [^"\n]*)"/gu)].map(([, t]) => t!);
  assert.ok(doGuiao.length >= 12, `só se leram ${doGuiao.length} textos do guião`);
  // O SMS e o remetente dizem «KAMBA»; a página diz «KAMBÁ».
  const perdidos = /\b(nao|ja|so|codigo|codigos|negocio|negocios|servico|ligacao|valida|formalizacao|auditavel|juridico|possivel|verificacao|robo|robot)\b|(?<!«)\bKAMBA\b(?!»)/i;
  assert.deepEqual([...doHtml, ...doGuiao].filter((t) => perdidos.test(t)), []);
});

test("as duas entradas dizem quanto dura o código, pela constante que o faz expirar (KAM-511)", () => {
  assert.equal(VALIDADE_DO_CODIGO, `O código vale ${TTL_MINUTOS} minutos.`);
  const registo = paginaDeRegisto({ desafio: "d", dificuldade: 1, nonce: N, chave: "c", token: "" });
  for (const html of [registo, paginaSemSessao(N), paginaDoCodigoDaLigacao(N, "b"), paginaDosContratos(N)]) {
    assert.ok(html.includes(VALIDADE_DO_CODIGO));
  }
  // O número só se escreve na constante: numa página, escrito à mão, deixava de acompanhar.
  for (const f of ["pagina.ts", "painel/pagina.ts", "contratos/pagina.ts", "procurar_o_sms.ts"]) {
    assert.doesNotMatch(readFileSync(new URL(`../src/${f}`, import.meta.url), "utf8"), /[Vv]ale (?:cinco|\d+) minutos/, f);
  }
});

test("o código recusado na entrada diz que pode ter passado o prazo", () => {
  const pagina = readFileSync(new URL("pagina.ts", PASTA), "utf8");
  assert.equal(pagina.match(/O código não está certo, ou já passou o prazo\./g)?.length, 2);
});
