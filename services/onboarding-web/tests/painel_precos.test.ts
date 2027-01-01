/** O painel aceita os preços como os mostra, e diz a verdade enquanto grava (KAM-644). */

import assert from "node:assert/strict";
import { test } from "node:test";
import vm from "node:vm";

import { GUIAO_DOS_PRODUTOS, kz } from "../src/painel/pagina.ts";
import { lerKz } from "../src/painel/validacao.ts";
import { lerZona } from "../src/painel/zonas.ts";

test("lê-se um valor como o painel o mostra, e recusa-se o que podia ser outra quantia", () => {
  for (const escrito of ["1500", "1 500", "1\u00a0500", "1.500", "1.500,00", "1500,00", " 1 500 Kz ", kz(150000n)]) {
    assert.deepEqual(lerKz(escrito), { kz: "1500", centimos: "00" }, escrito);
  }
  assert.deepEqual(lerKz("12.345.678"), { kz: "12345678", centimos: "00" });
  assert.deepEqual(lerKz("1.500,50"), { kz: "1500", centimos: "50" });
  for (const ambiguo of ["", "1.5", "1,5", "1,500", "15.00", "1 50", "1.500 000", "15 00", "1500.000", "1500 USD", "-1", "1e3"]) {
    assert.equal(lerKz(ambiguo), null, ambiguo);
  }
});

test("uma zona grava o preço escrito com separadores, e diz que não o percebeu", () => {
  const zona = { id: null, versao: 0, nome: "Zango", provincia: "Luanda", municipio: "Viana", bairros: [], activa: true };
  const gravada = lerZona({ ...zona, preco_kz: "1.500,00" }, 10_000n);
  assert.ok(typeof gravada !== "string" && gravada.precoMinor === 150000n);
  assert.equal(lerZona({ ...zona, preco_kz: "1,500" }, 10_000n), "ilegivel");
  assert.equal(lerZona({ ...zona, preco_kz: "15 000" }, 10_000n), "preco");
});

interface Resposta { readonly status: number; readonly corpo?: unknown; readonly cai?: boolean }

/** A página do produto com um preço de 1000 Kz, e o que o servidor responde a cada `PATCH`. */
function pagina(respostas: Resposta[], cimoDaBase = "1 500 Kz · 5 em stock") {
  const saida = { textContent: "Gravado." };
  const cimo = { textContent: "1 000 Kz · 5 em stock" };
  const botao = { disabled: false };
  const elements = { preco_tipo: { value: "fixo" }, preco_kz: { value: "1000" }, stock: { value: "5" } };
  const enviados: { corpo: Record<string, unknown>; durante: string; preso: boolean }[] = [];
  let submeter: (ev: unknown) => Promise<void> = async () => {};
  const f = {
    elements,
    dataset: { sku: "s", versao: "1", tipo: "fixo", kz: "1000", stock: "5" } as Record<string, string>,
    querySelector: (q: string) => (q === ".saida" ? saida : q === ".agora" ? cimo : botao),
    addEventListener: (_: string, o: typeof submeter) => { submeter = o; },
  };
  vm.runInNewContext(GUIAO_DOS_PRODUTOS, {
    document: { querySelectorAll: () => [f] },
    window: { confirm: () => true, location: { href: "/painel/produtos/s" } },
    crypto: { randomUUID: () => "x" },
    DOMParser: class { parseFromString(t: string) { return { querySelector: () => ({ textContent: t }) }; } },
    fetch: async (_: string, o: { method?: string; body?: string }) => {
      if (o.method !== "PATCH") return { ok: true, text: async () => cimoDaBase };
      enviados.push({ corpo: JSON.parse(o.body!), durante: saida.textContent, preso: botao.disabled });
      const r = respostas.shift()!;
      if (r.cai) throw new Error("rede");
      return { ok: r.status === 200, status: r.status, json: async () => r.corpo ?? {} };
    },
  });
  return { saida, cimo, botao, elements, enviados, f, gravar: () => submeter({ preventDefault() {} }) };
}

test("enquanto grava não fica o «Gravado.» anterior, e no fim o preço de cima é o da base", async () => {
  const p = pagina([{ status: 200, corpo: { versao: "2" } }]);
  p.elements.preco_kz.value = "1.500,00";
  await p.gravar();
  assert.deepEqual(p.enviados, [{ corpo: { versao: "1", preco_tipo: "fixo", preco_minor: "150000" }, durante: "A gravar...", preso: true }]);
  assert.deepEqual([p.saida.textContent, p.cimo.textContent, p.botao.disabled], ["Gravado.", "1 500 Kz · 5 em stock", false]);
  // O mesmo valor, escrito de outra forma, não é uma alteração.
  p.elements.preco_kz.value = "1 500";
  await p.gravar();
  assert.deepEqual([p.enviados.length, p.saida.textContent], [1, "Sem alterações."]);
});

test("um conflito, uma reserva e uma falha da rede dizem o que aconteceu", async () => {
  const conflito = pagina([{ status: 409, corpo: { erro: "conflito" } }], "2 000 Kz · 5 em stock");
  conflito.elements.preco_kz.value = "1500";
  await conflito.gravar();
  assert.match(conflito.saida.textContent, /nada do que escreveu se gravou/);
  assert.equal(conflito.cimo.textContent, "2 000 Kz · 5 em stock");
  // A versão fica a antiga: sem recarregar, uma segunda gravação volta a ser recusada.
  assert.equal(conflito.f.dataset["versao"], "1");

  const reservado = pagina([{ status: 409, corpo: { erro: "stock_reservado", minimo: 3 } }]);
  reservado.elements.stock.value = "0";
  await reservado.gravar();
  assert.match(reservado.saida.textContent, /^Há 3 reservadas .* Se esgotou, escreva 3: /);

  const semRede = pagina([{ status: 0, cai: true }]);
  semRede.elements.stock.value = "4";
  await semRede.gravar();
  assert.match(semRede.saida.textContent, /Não se sabe se ficou gravado/);
  assert.equal(semRede.botao.disabled, false);
});

test("um preço que não se percebe, e o de 0 Kz, não saem da página", async () => {
  const p = pagina([]);
  for (const [escrito, texto] of [["1,500", /Não se percebe o preço/], ["1500,50", /Não se percebe o preço/], ["0", /maior do que zero/], ["000", /maior do que zero/]] as const) {
    p.elements.preco_kz.value = escrito;
    await p.gravar();
    assert.match(p.saida.textContent, texto, escrito);
  }
  assert.equal(p.enviados.length, 0);
});
