/** Os textos que os guiões do painel mostram ao dono levam acentos (achado da volta no telefone de 2026-12-26). */

import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { test } from "node:test";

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

test("o código recusado na entrada diz que pode ter passado o prazo", () => {
  const pagina = readFileSync(new URL("pagina.ts", PASTA), "utf8");
  assert.equal(pagina.match(/O código não está certo, ou já passou o prazo\./g)?.length, 2);
});
