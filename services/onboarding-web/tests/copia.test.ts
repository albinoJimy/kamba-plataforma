/**
 * A página da cópia dos dados de um cliente e a rota interna que a lê (KAM-576), sem base.
 * O que a cópia traz, e o que não pode trazer: `db/tests_lote/test_copia_dos_dados.py`.
 */

import assert from "node:assert/strict";
import { test } from "node:test";
import vm from "node:vm";

import { ContadoresEmMemoria } from "@kamba/core-ts/inscricao";
import { CAMINHO_DA_COPIA } from "@kamba/core-ts/resposta";

import { rotasDaCopia, type OpcoesDaCopia } from "../src/copia/rotas.ts";
import { ClienteDoLote, LoteIndisponivelError } from "../src/guia_pelo_lote.ts";
import { CAMINHO_DA_PAGINA, type CopiaDosDados, type LerCopia } from "../src/copia/contrato.ts";
import { NAO_INCLUIDO } from "../src/lote/copia_dos_dados.ts";
import { CABECALHO_DO_LOTE, CAMINHO_DA_COPIA_INTERNA, criarAppInterna } from "../src/lote/interno.ts";

const CHAVE = "a".repeat(43);
const EM = "2026-12-29T10:00:00.000Z";
const MAU = `<script>alert("x")</script>`;
const COPIA: CopiaDosDados = {
  formato: 1,
  loja: `Loja ${MAU}`,
  escrita_em: EM,
  contactos: {
    telefones: ["+244999000601"],
    dados: [{ campo: "nome", valor: MAU, dado_em: EM }, { campo: "nif", valor: "5417032198", dado_em: EM }],
    moradas: [{ bairro: MAU, referencia: null, localizacao: { latitude: -8.8, longitude: 13.2 }, dada_em: EM }],
  },
  encomendas: [{
    numero: "QWGMV4GK", criado_at: EM, estado: "paga", total_minor: "1250000", artigos: [{ sku: "A", nome: MAU, qty: 2 }],
    pagamentos: [{ metodo: "manual", estado: "paga", valor_minor: 1250000 }], entregas: [{ estado: "entregue" }],
  }],
  carrinhos: [{ criado_at: EM, artigos: [{ sku: "B", qty: 1 }], total_minor: "100" }],
  orcamentos: [{ criado_at: EM, artigo: MAU, estado: "aberto", valor_minor: null }],
  marcacoes: [{ inicio_at: EM, servico: MAU, estado: "confirmada" }],
  autorizacoes: [{ para: "marketing", aceite: false, ocorrido_em: EM }],
  ficheiros: [{ tipo: "media_imagem", criado_at: EM }],
  mensagens: [{ em: EM, de: "cliente", texto: MAU }],
  mensagens_cortadas: true,
  nao_incluido: NAO_INCLUIDO,
};

function montar(ler: LerCopia = async (c) => (c === CHAVE ? COPIA : null), contadores: OpcoesDaCopia["contadores"] = new ContadoresEmMemoria()) {
  const linhas: unknown[] = [];
  const log = { info: (l: unknown) => linhas.push(l), warn: (l: unknown) => linhas.push(l) } as never;
  const app = rotasDaCopia({ ler, pepper: Buffer.alloc(32, 0x5a), contadores, proxiesDeConfianca: 1, log });
  const abrir = (campos: Record<string, string>) =>
    app.request("/os-meus-dados", { method: "POST", headers: { "content-type": "application/x-www-form-urlencoded" }, body: new URLSearchParams(campos).toString() });
  return { app, abrir, linhas };
}

test("KAM-576: abrir o endereço não lê nada; o guião passa a chave para o botão e tira-a do endereço", async () => {
  const { app, linhas } = montar(async () => assert.fail("leu os dados sem o botão"));
  const r = await app.request("/os-meus-dados");
  const corpo = await r.text();
  assert.equal(r.status, 200);
  assert.equal(r.headers.get("cache-control"), "no-store");
  assert.equal(r.headers.get("referrer-policy"), "no-referrer");
  assert.match(r.headers.get("content-security-policy") ?? "", /default-src 'none'/u);
  const guiao = /<script nonce="[0-9a-f]+">([\s\S]*?)<\/script>/u.exec(corpo)?.[1] ?? "";
  for (const hash of [`#${CHAVE}`, ""]) {
    const elementos: Record<string, { hidden: boolean; elements: { chave: { value: string } } }> = {};
    for (const id of ["abrir", "sem"]) elementos[id] = { hidden: id === "abrir", elements: { chave: { value: "" } } };
    const trocas: unknown[] = [];
    vm.runInNewContext(guiao, {
      document: { getElementById: (id: string) => elementos[id] },
      location: { hash, pathname: "/os-meus-dados" },
      history: { replaceState: (...a: unknown[]) => trocas.push(a[2]) },
    });
    assert.deepEqual(trocas, ["/os-meus-dados"]);
    assert.deepEqual([elementos["abrir"]?.hidden, elementos["sem"]?.hidden], [hash === "", hash !== ""]);
    assert.equal(elementos["abrir"]?.elements.chave.value, hash.slice(1));
  }
  assert.deepEqual(linhas, []);
});

test("KAM-576: com a chave vê-se tudo, sem código de ninguém, e a chave não vai a registo nenhum", async () => {
  const { abrir, linhas } = montar();
  const r = await abrir({ chave: CHAVE });
  const corpo = await r.text();
  assert.equal(r.status, 200);
  assert.equal(r.headers.get("cache-control"), "no-store");
  assert.equal(corpo.includes(MAU), false, "o que a base traz sai escapado");
  assert.equal(corpo.includes("undefined") || corpo.includes("[object"), false);
  for (const visto of [
    "+244999000601", "NIF: 5417032198", "Pedido QWGMV4GK, de 29", "2 x &lt;script&gt;", "12 500", "com a localização",
    "O que mudou depois neste pedido está no ficheiro", "por transferência: pago", "Promoções e novidades. Recusou", "Imagem", "O que não está aqui", ...NAO_INCLUIDO, "Só estão aqui as mensagens mais recentes",
  ]) assert.ok(corpo.replaceAll(/[\u00a0\u202f]/gu, " ").includes(visto), visto);
  assert.deepEqual(linhas, [{ outcome: "copia_dos_dados_aberta" }]);
});

test("KAM-576: o ficheiro traz tudo, com nome, e não se guarda pelo caminho", async () => {
  const r = await montar().abrir({ chave: CHAVE, formato: "ficheiro" });
  assert.equal(r.headers.get("content-type"), "application/json; charset=utf-8");
  assert.equal(r.headers.get("content-disposition"), 'attachment; filename="os-meus-dados.json"');
  assert.equal(r.headers.get("cache-control"), "no-store");
  assert.deepEqual(await r.json(), COPIA);
});

test("KAM-576: uma chave que não abre dá sempre a mesma página, e uma sem forma nem chega ao lote", async () => {
  const pedidas: string[] = [];
  const { abrir } = montar(async (c) => (pedidas.push(c), null));
  const paginas = [];
  for (const chave of ["", "curta", `${CHAVE}x`, "b".repeat(43)]) {
    const r = await abrir({ chave });
    assert.equal(r.status, 404);
    paginas.push((await r.text()).replaceAll(/[0-9a-f]{24}/gu, ""));
  }
  assert.equal(new Set(paginas).size, 1);
  assert.match(paginas[0] ?? "", /só dura 5 minutos/u);
  assert.deepEqual(pedidas, ["b".repeat(43)]);
});

test("KAM-576: com o lote em baixo diz-se, e o tecto da rede pára antes de ler", async () => {
  const emBaixo = montar(async () => Promise.reject(new LoteIndisponivelError("copia", "http_500")));
  assert.equal((await emBaixo.abrir({ chave: CHAVE })).status, 503);
  assert.deepEqual(emBaixo.linhas, [{ outcome: "copia_dos_dados_indisponivel", error_code: "LoteIndisponivelError" }]);
  const cheio = montar(async () => assert.fail("leu depois do tecto"), { anotar: async () => 1_000_000 });
  assert.equal((await cheio.abrir({ chave: CHAVE })).status, 429);
});

test("KAM-576: a rota interna pede a credencial, e o cliente distingue o que não abre do que falhou", async () => {
  const nenhuma = async (): Promise<never> => assert.fail("fora deste caso");
  const interna = (copia?: LerCopia) =>
    criarAppInterna({
      lista: { reserve: nenhuma, release: nenhuma, posicao: nenhuma, validarConvite: nenhuma, recusar: nenhuma, desistir: nenhuma },
      gates: { marcar: nenhuma }, revisao: { abrir: nenhuma }, credencial: "ensaio-kam-576-credencial-do-lote",
      ...(copia === undefined ? {} : { copia }),
    });
  const cliente = (app: ReturnType<typeof interna>, credencial = "ensaio-kam-576-credencial-do-lote") =>
    new ClienteDoLote({
      base: "http://lote.invalid", credencial: async () => credencial,
      buscar: (async (url: string | URL | Request, init?: RequestInit) => app.request(new URL(String(url)).pathname, init)) as typeof fetch,
    }).lerCopia;
  const certa = interna(async (c) => (c === CHAVE ? COPIA : null));
  assert.deepEqual(await cliente(certa)(CHAVE), COPIA);
  assert.equal(await cliente(certa)("b".repeat(43)), null);
  await assert.rejects(cliente(certa, "outra")(CHAVE), /http_401/u);
  await assert.rejects(cliente(interna())(CHAVE), /http_503/u);
  const r = await certa.request(CAMINHO_DA_COPIA_INTERNA, { method: "POST", headers: { [CABECALHO_DO_LOTE]: "ensaio-kam-576-credencial-do-lote" }, body: "{}" });
  assert.equal(r.status, 400);
});

test("a página está no endereço que o envio escreve", () => assert.equal(CAMINHO_DA_PAGINA, CAMINHO_DA_COPIA));
