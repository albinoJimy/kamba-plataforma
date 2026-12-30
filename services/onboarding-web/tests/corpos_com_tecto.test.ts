/**
 * KAM-588: nenhuma rota que se alcança da Internet guarda um corpo sem o contar.
 *
 * O primeiro ensaio lê o código: um `POST` novo que leia o corpo a seco avermelha aqui, sem ninguém o pôr numa lista.
 * O segundo mede as duas portas por onde todos passam.
 */

import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { join, relative } from "node:path";
import { describe, it } from "node:test";

import { lerAte, lerJsonAte } from "@kamba/core-ts";

const SERVICOS = join(import.meta.dirname, "../..");
/** Os processos que a borda alcança. O lote e o dos alertas só ouvem dentro da rede da pilha. */
const PUBLICOS = ["pay/src", "gwy/src", "onboarding-web/src"];
const DE_DENTRO = ["onboarding-web/src/lote/", "onboarding-web/src/alertas/"];

/**
 * Ler o corpo de um pedido, e não o de uma resposta de outro serviço: `c.req.json()`, `c.req.json<T>()`, `pedido.text()`.
 * E o `c.req.raw`, que só pode ir para uma das funções com tecto, ou para os cabeçalhos: guardado noutro nome, lia-se a seco.
 */
const A_SECO = new RegExp(
  [
    /\b(?:req\s*(?:\.\s*raw)?|pedido|request)\s*\.\s*(?:clone\(\)\s*\.\s*)?(?:json|text|arrayBuffer|formData|parseBody|blob|bytes)\s*(?:<[^()]*>)?\(/,
    /(?<!\b(?:lerAte|lerJsonAte|corpoJson)\()\bc\s*\.\s*req\s*\.\s*raw\b(?!\s*\.\s*headers\b)/,
    /\{[^{}=]*\braw\b[^{}=]*\}\s*=\s*c\s*\.\s*req\b/,
    /\breq\s*\[/,
    /\bvalidator\(/,
    /\benv\s*\.\s*incoming\s*(?:[,)]|\.\s*(?:on|pipe|read)\b)/,
  ].map((r) => r.source).join("|"),
  "g",
);
const ROTA = /\bapp\.(?:get|post|put|patch|delete|all|use)\(/g;

function* leiturasASeco(fonte: string): Generator<string> {
  const codigo = fonte.replace(/\/\*[\s\S]*?\*\//g, (t) => t.replace(/[^\n]/g, " ")).replace(/^\s*\/\/.*$/gm, "");
  for (const m of codigo.matchAll(A_SECO)) {
    const antes = codigo.slice(0, m.index);
    const rota = [...antes.matchAll(ROTA)].at(-1)?.index;
    // O `bodyLimit` tem de estar na rota que lê, e não noutra do ficheiro.
    if (rota === undefined || !/\bbodyLimit\(/.test(antes.slice(rota))) yield `${antes.split("\n").length}: ${m[0]}`;
  }
}

/** Um corpo que não acaba, e quantos octetos dele se pediram. */
function semFim(): { pedido: Request; pedidos: () => number } {
  let octetos = 0;
  const corpo = new ReadableStream<Uint8Array>({
    pull(c) {
      if (octetos > 32 * 1024 * 1024) return c.close();
      octetos += 16_384;
      c.enqueue(new Uint8Array(16_384).fill(0x20));
    },
  });
  return { pedido: new Request("http://borda/", { method: "POST", body: corpo, duplex: "half" }), pedidos: () => octetos };
}

describe("KAM-588: os corpos com tecto", () => {
  it("nenhuma rota pública lê um corpo a seco", () => {
    const achados: string[] = [];
    let ficheiros = 0;
    for (const raiz of PUBLICOS) {
      for (const nome of readdirSync(join(SERVICOS, raiz), { recursive: true, encoding: "utf8" })) {
        const caminho = relative(SERVICOS, join(SERVICOS, raiz, nome));
        if (!nome.endsWith(".ts") || DE_DENTRO.some((d) => caminho.startsWith(d))) continue;
        ficheiros += 1;
        for (const a of leiturasASeco(readFileSync(join(SERVICOS, caminho), "utf8"))) achados.push(`${caminho}:${a}`);
      }
    }
    assert.ok(ficheiros > 50, "a lista de ficheiros não pode ficar vazia calada");
    assert.deepEqual(achados, []);
  });

  it("a conferência morde: uma leitura a seco vê-se, e o `bodyLimit` de outra rota não a cobre", () => {
    const boa = 'app.post("/a", bodyLimit({ maxSize: 1 }), async (c) => { await c.req.json(); });\n';
    assert.deepEqual([...leiturasASeco(boa)], []);
    assert.equal([...leiturasASeco(`${boa}app.post("/b", async (c) => { await c.req.text(); });`)].length, 1);
    for (const forma of [
      "pedido.json()", "c.req.json<T>()", "c.req.bytes()", "c.req.raw.bytes()", "c.req\n  .json()", 'c.req["json"]()', "c.req.raw.clone().json()",
      "const r = c.req.raw;", "const { raw } = c.req;", "new Response(c.req.raw.body)", 'validator("json", ler)', "buffer(c.env.incoming)",
    ]) {
      assert.ok([...leiturasASeco(`async function ler() { ${forma} }`)].length > 0, forma);
    }
    assert.deepEqual([...leiturasASeco("await lerAte(c.req.raw, 1); await corpoJson(c.req.raw); c.req.raw.headers.get('a');")], []);
  });

  it("um corpo sem fim deixa de se ler no tecto, e um declarado grande demais nem se começa", async () => {
    for (const ler of [lerAte, lerJsonAte]) {
      const { pedido, pedidos } = semFim();
      assert.equal((await ler(pedido, 4096)) ?? null, null);
      assert.ok(pedidos() <= 4 * 16_384, `leu ${pedidos()} octetos`);
      const declarado = new Request("http://borda/", { method: "POST", body: "x".repeat(10), headers: { "content-length": "999999" } });
      assert.equal((await ler(declarado, 4096)) ?? null, null);
      assert.equal(declarado.bodyUsed, false);
    }
    assert.deepEqual(await lerJsonAte(new Request("http://borda/", { method: "POST", body: '{"a":"ção"}' }), 4096), { a: "ção" });
    assert.equal(await lerJsonAte(new Request("http://borda/", { method: "POST", body: "{" }), 4096), undefined);
    const cortado = new ReadableStream({ start: (c) => c.error(new Error("aborted")) });
    assert.equal(await lerJsonAte(new Request("http://borda/", { method: "POST", body: cortado, duplex: "half" }), 4096), undefined);
  });

  it("os octetos chegam inteiros e pela ordem, em pedaços de qualquer tamanho, até ao tecto e não mais", async () => {
    const tudo = Uint8Array.from({ length: 20_000 }, (_, i) => i % 251);
    for (const pedaco of [1, 3, 4096, 20_000]) {
      const emPedacos = () => {
        let i = 0;
        const corpo = new ReadableStream<Uint8Array>({
          pull: (c) => (i >= tudo.length ? c.close() : c.enqueue(tudo.slice(i, (i += pedaco)))),
        });
        return new Request("http://borda/", { method: "POST", body: corpo, duplex: "half" });
      };
      assert.deepEqual(await lerAte(emPedacos(), tudo.length), tudo, `pedaços de ${pedaco}`);
      assert.equal(await lerAte(emPedacos(), tudo.length - 1), null, `pedaços de ${pedaco}`);
    }
  });
});
