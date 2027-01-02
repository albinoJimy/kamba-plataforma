/** A página dos gestores (KAM-651): os textos cobrem o que a consola conhece, e sem identidade ou auditoria não se lê nada. */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { MARCAS as MARCAS_DO_KYC } from "@kamba/core-ts/kyc";

import { criarGestao } from "../src/gestao/app.ts";
import { emMinor } from "../src/gestao/contas.ts";
import { type Consultavel, type Gestor, SQL_ABRIR, SQL_LINHAS, leiturasDaBase } from "../src/gestao/leituras.ts";
import { SQL_ENCADEAR_LEITURAS, encadearLeituras } from "../src/lote/gestao.ts";
import { ANOMALIAS, CAUSAS_DO_TESTE, ESPECIES, type Leitura, LISTAS, type Linha, type Lista, MARCAS, casosDaLista, dinheiro, idade, revisorDe } from "../src/gestao/textos.ts";

const CONSOLA = readFileSync(new URL("../../../infra/modules/host-base/kamba_breakglass.py", import.meta.url), "utf8");
const MIGRACAO = readFileSync(new URL("../../../db/migrations/versions/0224_leituras_dos_gestores.py", import.meta.url), "utf8");
const DOS_DOCUMENTOS = readFileSync(new URL("../../../db/migrations/versions/0232_documentos_na_pagina.py", import.meta.url), "utf8");
const DAS_MENSALIDADES = readFileSync(new URL("../../../db/migrations/versions/0233_mensalidades_na_pagina.py", import.meta.url), "utf8");
const LOJA = "11111111-1111-4111-8111-111111111111";
const ID = "22222222-2222-4222-8222-222222222222";
const ANA: Gestor = { pessoa: "ana", perfil: "pagamentos+documentos", sessao: "0".repeat(32) };

/** As chaves de um dicionário da consola, lidas do ficheiro dela: `NOME = {` até à chaveta que fecha a linha. */
function chavesDaConsola(nome: string): string[] {
  const bloco = new RegExp(`^${nome} = \\{\\n([\\s\\S]*?)^\\}`, "m").exec(CONSOLA)?.[1];
  assert.ok(bloco, `a consola deixou de ter o ${nome}`);
  return [...bloco.matchAll(/(?:^ {4}|, )"([a-z_-]+)":/gm)].map((m) => m[1] as string).sort();
}

const linha = (mais: Linha = {}): Linha => ({ id: ID, loja: LOJA, nome: "Loja Mares", segundos: 7200, ...mais });
const DA_LISTA: Record<Lista, Linha> = {
  casos: linha({ entrega: null, especie: "teste_falhado", causa: "sem_entrega", tipo: "onboarding", versao: "v", prazo: null, conta: null }),
  retidos: linha({ numero: "Q7M2K9TD", metodo: "manual", valor_minor: 2_400_000, moeda: "AOA", razao: "limite_diario", aprovou: ["rui (vi no extracto)"], aprovou_em: "2027-01-01T10:00:00Z", parte_paga: false }),
  paradas: linha({ pessoa: null, parou: "rui (o dono perdeu o telefone)", aprovou: null, aprovou_em: null }),
  anomalias: linha({ tipo: "pagamento_duplicado", gravidade: 4, cobranca: ID, numero: "Q7M2K9TD", metodo: "manual", valor_minor: 150, moeda: "AOA", ultima: 60, pessoa: null }),
  limitacoes: linha({ origem: "recurso", limitada_ha: 90_000, sinais: { nao_entrega: 3 } }),
  nomes: linha({ produto: "Faca de cozinha", categoria: null, regras: ["armas"] }),
  documentos: linha({ tipo: "kyc", recurso: false, categoria: "moda", razoes: "marcas=nif_divergente;score=40", duas_pessoas: false, espera_pelo_dono: false,
    aprovacoes: 0, aprovaram: null, decidiram: null, documentos: [{ id: ID, tipo: "bi", marcas: ["ilegivel"], segundos: 60 }] }),
  "por-nascer": linha({ passo: "chave_llm", causa: "TimeoutError" }),
  mensalidades: linha({ tipo: "mes", estado: "ativa", parada: false, valor_minor: 4_500_000, moeda: "AOA", inicio: "2027-01-01", fim: "2027-01-31", aprovou: null,
    declarou: { referencia: "FT-2027/001", segura: true, recusou: null }, avisos: null, idades: { parada: null, declarou: 3600 } }),
};
const mudanca = (em: string, mais: Linha = {}): Linha => ({
  em, confirmada: false, fonte: "conta", com_codigo: false, por_sms: false, banco: null, depois: null, banco_antes: null, antes: null,
  titular_mudou: null, dono_novo: false, ...mais });
const conta = (mudancas: Linha[], n = 1): Linha => ({
  mudancas, agora: { banco: "BIC", fim: "4321", instrucoes: false }, resposta: null, a_suspender: null, nif: "8877", pagas: { n, minor: 4_500_000 }, por_pagar: { n: 1, minor: 1_250_000 } });

const ler = (dados: Partial<Record<Leitura, Linha[]>>, pedidas: string[] = []) => async (lista: Leitura): Promise<readonly Linha[]> => {
  pedidas.push(lista);
  return dados[lista] ?? [];
};
const abrir = async (caminho: string, dados: Partial<Record<Leitura, Linha[]>>, gestor: Gestor | null = ANA) => {
  const pedidas: string[] = [];
  const r = await criarGestao({ ler: ler(dados, pedidas), quemE: async () => gestor }).request(caminho);
  return { estado: r.status, texto: await r.text(), cabecalhos: r.headers, pedidas };
};

test("a página conhece cada tipo de caso, de anomalia e de causa que a consola conhece, e nenhum a mais", () => {
  assert.deepEqual(Object.keys(ESPECIES).sort(), chavesDaConsola("CASOS"));
  assert.deepEqual(Object.keys(ANOMALIAS).sort(), chavesDaConsola("O_QUE_E_A_ANOMALIA"));
  assert.deepEqual(Object.keys(CAUSAS_DO_TESTE).sort(), chavesDaConsola("CAUSAS_DO_TESTE"));
});

test("as respostas de cada tipo de caso são as da consola, e cada comando existe lá", () => {
  const comandos = [...chavesDaConsola("ACCOES_DE_PAGAMENTOS"), ...chavesDaConsola("ACCOES_DE_NOMES"), ...chavesDaConsola("ACCOES_DE_DOCUMENTOS")];
  for (const lista of LISTAS) {
    for (const r of casosDaLista(lista, [DA_LISTA[lista]])[0]?.respostas ?? []) assert.ok(comandos.includes(r.comando), r.comando);
  }
  const bloco = /^CASOS = \{\n([\s\S]*?)^\}/m.exec(CONSOLA)?.[1] ?? "";
  const daConta = [.../^_DA_CONTA = \(\n([\s\S]*?)^\)/m.exec(CONSOLA)?.[1]?.matchAll(/\(\(?"([a-z-]+)", /g) ?? []].map((m) => m[1]);
  for (const parte of bloco.split(/^ {4}(?=")/m).filter((p) => p !== "")) {
    const especie = /^"([a-z_]+)"/.exec(parte)?.[1] as string;
    const esperados = parte.includes("*_DA_CONTA") ? daConta : [...parte.slice(especie.length + 4).matchAll(/\(\(?"([a-z]+(?:-[a-z]+)*)", "/g)].map((m) => m[1]);
    assert.deepEqual((ESPECIES[especie]?.respostas ?? []).map((r) => r.comando).sort(), esperados.sort(), especie);
  }
});

test("as respostas de cada lista são estas, e pedem as pessoas que a consola pede", () => {
  const das = (lista: Lista, mais: Linha = {}) => casosDaLista(lista, [{ ...DA_LISTA[lista], ...mais }])[0]?.respostas ?? [];
  const esperadas: Record<string, string[]> = {
    retidos: ["libertar", "recusar", "parar"], paradas: ["retomar"], anomalias: ["anomalia-vista", "parar"], limitacoes: ["nao-limitar", "limitar"],
    nomes: ["aprovar-nome", "recusar-nome"], "por-nascer": ["repetir-loja", "desfazer-loja"], documentos: ["aprovar-caso", "recusar-caso", "pedir-documento"],
    mensalidades: ["aprovar-mes", "nao-encontrada"],
  };
  for (const [lista, comandos] of Object.entries(esperadas)) assert.deepEqual(das(lista as Lista).map((r) => r.comando), comandos);
  const quantas = (t: string) => /duas pessoas|outra pessoa|uma pessoa/i.exec(t)?.[0].toLowerCase();
  for (const r of [...LISTAS.flatMap((l) => das(l, { aprovou: null })), ...Object.values(ESPECIES).flatMap((e) => e.respostas)]) {
    const naConsola = new RegExp(`^ {4}"${r.comando}": "${r.comando} (.*)"`, "m").exec(CONSOLA)?.[1] ?? "";
    // O pedido de um documento é de quem estiver, e a consola não o diz na ajuda.
    if (r.comando === "pedir-documento") continue;
    assert.ok(quantas(naConsola), r.comando);
    assert.equal(quantas(r.quem), quantas(naConsola), r.comando);
  }
  // Quem limitou não decide o recurso, e no caso sem recurso ainda ninguém limitou.
  for (const r of das("limitacoes")) assert.match(r.quem, /Não pode ser quem limitou/);
  for (const r of das("limitacoes", { origem: "entregas" })) assert.doesNotMatch(r.quem, /quem limitou/);
});

test("as linhas destes ensaios têm as chaves que a base dá", () => {
  const daBase = JSON.parse(readFileSync(new URL("../../../db/tests/chaves_da_gestao.json", import.meta.url), "utf8")) as Record<string, string[]>;
  for (const lista of LISTAS) assert.deepEqual(Object.keys(DA_LISTA[lista]).sort(), daBase[lista], lista);
});

test("só conta como à espera o que pede alguém, e uma avaria pede", async () => {
  const pagina = async (especie: string) => (await abrir("/", { casos: [linha({ especie, tipo: "trust", causa: "x" })] })).texto;
  assert.match(await pagina("por_aplicar"), /<h1>1 caso à espera<[\s\S]*Ver primeiro/);
  assert.match(await pagina("continua_parada"), /<h1>1 caso à espera</);
  assert.match(await pagina("loja_suspensa"), /<h1>Nada à espera<[\s\S]*já respondido/);
  assert.match(await pagina("adormecido"), /<h1>Nada à espera<[\s\S]*nada a responder/);
});

test("o que muda com o caso diz-se: dinheiro ou transferência, uma pessoa parada ou a loja toda", () => {
  const de = (lista: Lista, mais: Linha) => JSON.stringify(casosDaLista(lista, [{ ...DA_LISTA[lista], ...mais }])[0]);
  assert.match(de("retidos", { metodo: "cod" }), /não há extracto/);
  assert.doesNotMatch(de("retidos", {}), /não há extracto/);
  assert.match(de("retidos", {}), /falta ainda a segunda pessoa da loja/);
  assert.match(de("paradas", {}), /não se prova por ele/);
  assert.doesNotMatch(de("paradas", {}), /lista de contactos da KAMBÁ/);
  assert.match(de("paradas", { pessoa: ID }), /O dono continua a confirmar[\s\S]*Esta pessoa volta/);
});

test("as listas são as que a base deixa abrir", () => {
  const naBase = /CHECK \(lista IN \(([^)]+)\)/.exec(MIGRACAO)?.[1]?.match(/[a-z-]+/g);
  assert.match(DOS_DOCUMENTOS, /_listas\(f"\{AS_DE_ANTES\}, 'documentos'"\)/);
  assert.match(DAS_MENSALIDADES, /_listas\(f"\{AS_DE_ANTES\}, 'mensalidades', 'custos'"\)/);
  assert.deepEqual([...LISTAS].sort(), [...(naBase ?? []), "documentos", "mensalidades"].sort());
});

test("cada caso diz o que aconteceu, e ou o que se decide ou o que fazer", () => {
  const todos = [...LISTAS.flatMap((l) => casosDaLista(l, [DA_LISTA[l]])), ...Object.values(ESPECIES)];
  for (const c of todos) {
    assert.ok(c.titulo && c.que, c.titulo);
    assert.equal(c.respostas.length > 0, c.semResposta === undefined, c.titulo);
    // Quem tem de decidir lê o que custa esperar e o que ver antes.
    if (c.respostas.length > 0) assert.ok(c.espera && c.antes.length > 0, c.titulo);
  }
});

test("as mudanças da conta da mesma loja lêem-se num só caso, com a grave à frente", () => {
  const grave = linha({ id: "grave", especie: "conta_por_confirmar", segundos: 60, conta: conta([mudanca("2026-12-30T09:12:00Z")]), prazo: "2027-01-02T11:00:00Z" });
  const confirmada = linha({ id: "confirmada", especie: "conta_confirmada", segundos: 9000, prazo: "2027-01-03T11:00:00Z",
    conta: conta([mudanca("2026-12-25T10:05:00Z", { confirmada: true, com_codigo: true, banco_antes: "BAI", antes: "9876", banco: "BFA", depois: "1234", titular_mudou: true })], 3) });
  const [caso, ...resto] = casosDaLista("casos", [confirmada, grave]);
  assert.equal(resto.length, 0);
  assert.equal(caso?.id, "grave");
  assert.equal(caso?.urgente, true);
  assert.equal(caso?.segundos, 60, "a hora de suspender conta-se da mudança sem prova, e não de uma confirmada mais antiga (KAM-664)");
  const factos = JSON.stringify(caso?.factos);
  assert.match(factos, /30\/12\/2026, 10:12: mudou a conta\. Sem código do dono/);
  assert.match(factos, /de «BAI», acaba em 9876, para «BFA», acaba em 1234\. O titular também mudou\. Confirmada/);
  assert.match(factos, /3 encomendas, 45 000 Kz/);
  assert.match(factos, /\["Responder até","02\/01\/2027, 12:00"\]/);

  assert.match(factos, /conta desta loja","nenhuma"/);

  const com = (mais: Linha) => casosDaLista("casos", [{ ...grave, conta: { ...conta([mudanca("2026-12-30T09:12:00Z")]), ...mais } }])[0];
  const mandada = com({ a_suspender: "2026-12-30T10:00:00Z", resposta: { em: "2026-12-30T10:00:00Z", decisao: "rejeitar", instancia: "primeira" } });
  assert.equal(mandada?.urgente, false);
  assert.match(mandada?.espera ?? "", /já mandou suspender esta loja, a 30\/12\/2026, 11:00/);
  assert.deepEqual(mandada?.respostas.map((r) => r.comando), ["nao-suspender", "parar"]);
  assert.match(JSON.stringify(mandada?.factos), /conta desta loja","suspender, a 30/);
  assert.match(JSON.stringify(com({ agora: { banco: null, fim: null, instrucoes: true } })?.factos), /não há IBAN escrito no painel\. Os clientes recebem instruções/);
  // Os fins dos números das instruções escritas à mão, e nunca o texto (KAM-688).
  const escritas = (mais: Linha) => JSON.stringify(com({ agora: { banco: null, fim: null, instrucoes: true, ...mais } })?.factos);
  assert.match(escritas({ fins: [] }), /sem número que se reconheça/);
  assert.match(escritas({}), /Não se conseguiram ler os números/);
  assert.match(escritas({ fins: ["0661"] }), /um número que acaba em 0661\. Peça ao dono os quatro últimos/);
  assert.match(escritas({ fins: ["0661", "4321"] }), /números que acabam em 0661, 4321/);
  const comIban = escritas({ banco: "BAI", fim: "1234", fins: ["0661"] });
  assert.match(comIban, /os clientes não recebem enquanto houver IBAN/);
  assert.doesNotMatch(comIban, /0661/);
  assert.match(JSON.stringify(com({ agora: null })?.factos), /não há conta escrita no painel"/);

  const suspensa = casosDaLista("casos", [grave, linha({ id: "s", especie: "loja_suspensa", causa: "a conta" })]);
  const dela = suspensa.find((c) => c.id === "grave");
  assert.equal(dela?.urgente, false);
  assert.deepEqual(dela?.respostas.map((r) => r.comando), ["nao-suspender", "parar"]);
});

test("um tipo que a página não conhece mostra-se, e manda não decidir por ela", async () => {
  for (const especie of ["inventado", "constructor", "__proto__"]) {
    const { estado, texto } = await abrir(`/caso/casos/${ID}`, { casos: [linha({ especie, tipo: "novo", causa: "x" })] });
    assert.equal(estado, 200);
    assert.match(texto, /Não decida por esta página/);
    assert.ok(texto.includes(especie));
  }
  assert.match((await abrir(`/caso/anomalias/${ID}`, { anomalias: [{ ...DA_LISTA.anomalias, tipo: "inventada" }] })).texto, /inventada/);
});

test("a segunda pessoa vê que há uma primeira, e não a prova dela", async () => {
  const { texto } = await abrir(`/caso/retidos/${ID}`, { retidos: [DA_LISTA.retidos] });
  assert.match(texto, /rui, a 01\/01\/2027, 11:00\. Falta outra pessoa/);
  assert.doesNotMatch(texto, /vi no extracto/);
  assert.match(texto, /24 000 Kz/);
});

test("o que a loja escreve não entra na página como código", async () => {
  const ataque = `"><script>alert(1)</script><img src=x onerror='x'>`;
  const comConta = linha({ especie: "conta_confirmada", prazo: null, conta: {
    ...conta([mudanca("2026-12-25T10:05:00Z", { com_codigo: true, banco_antes: ataque, antes: ataque, banco: ataque, depois: ataque })]),
    agora: { banco: ataque, fim: ataque }, nif: ataque } });
  const { texto: daConta } = await abrir(`/caso/casos/${ID}`, { casos: [comConta] });
  assert.doesNotMatch(daConta, /<script|<img/);
  assert.equal(daConta.split("&lt;script&gt;").length - 1, 7);
  for (const lista of LISTAS) {
    const suja = Object.fromEntries(Object.entries(DA_LISTA[lista]).map(([k, v]) => [k, typeof v === "string" && !["id", "especie", "origem", "moeda", lista === "mensalidades" ? "tipo" : ""].includes(k) ? ataque : v]));
    for (const caminho of ["/", `/caso/${lista}/${ID}`]) {
      const { estado, texto } = await abrir(caminho, { [lista]: [suja] });
      assert.equal(estado, 200);
      assert.doesNotMatch(texto, /<script|<img/, lista);
      assert.ok(texto.includes("&lt;script&gt;"), lista);
    }
  }
});

test("nada de fora, sem guiões, e nada fica em cache", async () => {
  const { texto, cabecalhos } = await abrir("/", DA_LISTA_TODA);
  assert.match(cabecalhos.get("content-security-policy") ?? "", /^default-src 'none'; style-src 'nonce-[0-9a-f]{32}'; form-action 'self'; frame-ancestors 'none'/);
  assert.equal(cabecalhos.get("cache-control"), "no-store");
  assert.doesNotMatch(texto, /https?:|<script|src=/);
});
const DA_LISTA_TODA = Object.fromEntries(LISTAS.map((l) => [l, [DA_LISTA[l]]]));

test("sem identidade não se lê nada, em rota nenhuma", async () => {
  for (const caminho of ["/", `/caso/casos/${ID}`, "/caso/retidos/x", "/mensalidades", "/custos", "/inventada"]) {
    const pedidas: string[] = [];
    const semPorta = await criarGestao({ ler: ler(DA_LISTA_TODA, pedidas) }).request(caminho);
    assert.equal(semPorta.status, 403);
    for (const gestor of [null, { ...ANA, perfil: "operacao" }, { ...ANA, perfil: "toString" }]) {
      const r = await abrir(caminho, DA_LISTA_TODA, gestor);
      assert.equal(r.estado, 403);
      assert.deepEqual(r.pedidas, []);
    }
    assert.deepEqual(pedidas, []);
  }
});

test("quem só tem nomes só lê nomes", async () => {
  const nomes = { ...ANA, perfil: "nomes" };
  assert.deepEqual((await abrir("/", DA_LISTA_TODA, nomes)).pedidas, ["nomes"]);
  const r = await abrir(`/caso/retidos/${ID}`, DA_LISTA_TODA, nomes);
  assert.equal(r.estado, 404);
  assert.deepEqual(r.pedidas, []);
});

test("só o perfil dos documentos lê os registos, e ele não lê mais nada", async () => {
  const com = (perfil: string) => ({ ...ANA, perfil });
  assert.deepEqual((await abrir("/", DA_LISTA_TODA, com("documentos"))).pedidas, ["documentos"]);
  assert.equal((await abrir("/", DA_LISTA_TODA, com("pagamentos"))).pedidas.includes("documentos"), false);
  for (const perfil of ["pagamentos", "nomes"]) {
    const r = await abrir(`/caso/documentos/${ID}`, DA_LISTA_TODA, com(perfil));
    assert.deepEqual([r.estado, r.pedidas], [404, []], perfil);
  }
  assert.deepEqual((await abrir("/", DA_LISTA_TODA, ANA)).pedidas, [...LISTAS]);
});

test("um registo diz porque veio, o que comparar, e quem o pode decidir", () => {
  const de = (mais: Linha, pessoa = "ana") => casosDaLista("documentos", [{ ...DA_LISTA.documentos, ...mais }], pessoa)[0];
  const t = JSON.stringify(de({}));
  assert.match(t, /o NIF do documento não é o do registo/);
  assert.match(t, /Bilhete de identidade, há 1 minuto\. Aviso: não se conseguiu ler/);
  assert.match(t, /pode ter sido engano a escrever[\s\S]*Se a loja é sua/);
  // A mesma conta que a base faz com o código de cada pessoa.
  assert.equal(revisorDe("ana"), "4474c432-ebcb-6cf2-60a2-2715d997685d");
  const [ana, rui] = [revisorDe("ana"), revisorDe("rui")];
  const comandos = (c: ReturnType<typeof de>) => c?.respostas.map((r) => r.comando);
  const dela = de({ duas_pessoas: true, aprovacoes: 1, aprovaram: [ana] });
  assert.deepEqual([dela?.nota, comandos(dela)], ["já aprovou, falta outra pessoa", ["recusar-caso", "pedir-documento"]]);
  const doutra = de({ duas_pessoas: true, aprovacoes: 1, aprovaram: [rui] });
  assert.equal(doutra?.nota, "");
  assert.match(doutra?.respostas[0]?.quem ?? "", /^Outra pessoa já aprovou\. Se aprovar também, fecha/);
  assert.match(de({ duas_pessoas: true })?.respostas[0]?.quem ?? "", /duas pessoas/);
  // O recurso decide-o outra pessoa, não pede documentos, e quem decidiu antes nem os abre.
  const recurso = { recurso: true, decidiram: [rui] };
  assert.deepEqual(comandos(de(recurso)), ["aprovar-caso", "recusar-caso"]);
  const dele = de(recurso, "rui");
  assert.deepEqual([dele?.nota, comandos(dele), dele?.documentos.length], ["tem de ser outra pessoa", [], 0]);
  assert.match(dele?.semResposta ?? "", /O recurso decide-o outra pessoa/);
  assert.deepEqual(comandos(de({ tipo: "categoria", razoes: "regras=armas;origem=regras" })), ["aprovar-caso", "recusar-caso"]);
  assert.equal(de({ espera_pelo_dono: true })?.nota, "espera pelo dono");
  assert.deepEqual(de({ documentos: null })?.documentos, []);
});

const DA_LOJA = linha({ tipo: "loja", id: LOJA, segundos: null, estado: "ativa", parada: false, valor_minor: null, moeda: null, por_avisar: true,
  proximo: "2027-02-01", proximo_minor: 4_800_000, idades: { parada: null },
  itens: [{ id: ID, tipo: "acordo", modulo: null, valor_minor: 300_000, de: "2027-01-01", ate: null, por: "ana", motivo: "acordo de ensaio" }] });
const DA_CONTA: Linha = { tipo: "conta", id: ID, estado: "proposta", banco: "BAI", titular: "KAMBA", fim: "4321", propos: "ana", confirmou: null, segundos: 7200 };

test("um mês só conta como à espera quando alguém o pode resolver", () => {
  const de = (mais: Linha, pessoa = "ana") => casosDaLista("mensalidades", [{ ...DA_LISTA.mensalidades, ...mais }], pessoa)[0];
  const comandos = (c: ReturnType<typeof de>) => c?.respostas.map((r) => r.comando);
  assert.match(JSON.stringify(de({})), /transferiu","há 1 hora, com a referência FT-2027\/001"[\s\S]*não pára enquanto ninguém responder/);
  assert.equal(de({})?.nota, "");
  // A que a página do dono lhe pede para pôr na transferência (`painel/mensalidade.ts`).
  assert.match(JSON.stringify(de({ id: "abcdef12-2222-4222-8222-222222222222" })?.factos), /"A descrição que se pede na transferência","ABCDEF12"/);
  const calado = de({ declarou: null });
  assert.deepEqual([calado?.nota, comandos(calado)], ["espera pelo dono", ["aprovar-mes"]]);
  const recusada = de({ declarou: { referencia: "FT-2027/001", segura: true, recusou: "rui" } });
  assert.deepEqual([recusada?.nota, comandos(recusada)], ["espera pelo dono", ["aprovar-mes"]]);
  assert.match(JSON.stringify(recusada?.factos), /rui não encontrou o dinheiro/);
  const porDar = de({ declarou: null, avisos: [{ id: ID, passo: "aviso" }] });
  assert.deepEqual([porDar?.nota, comandos(porDar)], ["", ["aprovar-mes", "avisado"]]);
  // Quem já viu o dinheiro ganha a quem não o encontrou, e não conta duas vezes.
  const dela = de({ aprovou: ["ana"] });
  assert.deepEqual([dela?.nota, comandos(dela)], ["já aprovou, falta outra pessoa", []]);
  assert.match(de({ aprovou: ["rui"] })?.respostas[0]?.quem ?? "", /Se aprovar também, fecha/);
  const fechado = de({ aprovou: ["ana", "rui"] });
  assert.deepEqual([fechado?.nota, comandos(fechado)], ["já decidido", []]);
  const parada = de({ parada: true, idades: { parada: 7200, declarou: 60 } });
  assert.match(parada?.espera ?? "", /continua parado/);
  assert.match(parada?.respostas[1]?.efeito ?? "", /não recebe SMS\. O assistente continua parado/);
  assert.match(de({})?.respostas[1]?.efeito ?? "", /recebe o último aviso outra vez/);
  // O que acontece se ninguém decidir, como a régua o faz.
  assert.match(de({ declarou: null, aprovou: ["rui"] })?.espera ?? "", /não pára enquanto se espera pela segunda/);
  assert.match(de({ estado: "suspensa" })?.espera ?? "", /suspensa, e enquanto o estiver não recebe avisos/);
  assert.match(de({ declarou: { referencia: "FT-1", segura: false, recusou: null } })?.espera ?? "", /não segura o assistente/);
  assert.match(de({ declarou: null })?.espera ?? "", /se não pagar o assistente da loja pára/);
  assert.match(dela?.semResposta ?? "", /Já aprovou\. Falta outra pessoa/);
  assert.deepEqual([dela?.antes, fechado?.antes], [[], []]);
  // Só o último aviso promete a paragem, e quem o der de viva voz tem de o dizer, com os dias da régua.
  const regua = /aviso: (\d+), paragem: (\d+)/.exec(readFileSync(new URL("../../../packages/core-ts/src/pagamentos/regua.ts", import.meta.url), "utf8"));
  assert.equal(Number(regua?.[2]) - Number(regua?.[1]), 3);
  assert.match(porDar?.respostas[1]?.efeito ?? "", /pode parar três dias depois/);
  assert.match(JSON.stringify(porDar), /Não chegou ao dono","o último aviso"[\s\S]*número dele na lista de contactos da KAMBÁ/);
  assert.doesNotMatch(de({ avisos: [{ id: ID, passo: "pedido" }] })?.respostas[2]?.efeito ?? "", /três dias/);
});

test("das outras linhas das mensalidades, só é caso a loja que não sabe o valor novo", () => {
  const casos = casosDaLista("mensalidades", [DA_LOJA, { ...DA_LOJA, id: ID, por_avisar: false }, { ...DA_LOJA, proximo_minor: null }, { ...DA_LOJA, estado: "suspensa" }, DA_CONTA]);
  assert.deepEqual(casos.map((c) => [c.id, c.respostas.map((r) => r.comando)]), [[LOJA, ["avisado"]]]);
  assert.match(JSON.stringify(casos[0]?.factos), /01\/02\/2027[\s\S]*48 000 Kz/);
});

test("a página das mensalidades mostra todas as lojas, o que devem e a conta, e não muda a conta", async () => {
  const { estado, texto, pedidas } = await abrir("/mensalidades", { mensalidades: [DA_LISTA.mensalidades, DA_LOJA, DA_CONTA] });
  assert.deepEqual([estado, pedidas], [200, ["mensalidades"]]);
  for (const o of [/Por pagar: 45 000 Kz, de 01\/01\/2027 a 31\/01\/2027, pedido há 2 horas/, new RegExp(`/caso/mensalidades/${ID}`), /a 01\/02\/2027: 48 000 Kz/,
    /ainda não sabe o valor novo/, /Acordo de mais 3 000 Kz, desde 01\/01\/2027\. ana: «acordo de ensaio»/, /acaba em 4321/, /Falta outra pessoa, e ainda não se usa/]) assert.match(texto, o);
  // Sair é o único botão.
  assert.deepEqual(texto.match(/<form[^>]*>/g)?.map((f) => /action="([^"]+)"/.exec(f)?.[1]), ["/sair"]);
  const vazia = (await abrir("/mensalidades", { mensalidades: [{ ...DA_LOJA, proximo_minor: null, por_avisar: false }] })).texto;
  assert.match(vazia, /sem preço, e por isso não se abre[\s\S]*Não há conta, e por isso nenhum mês se abre/);
  assert.match(vazia, /Em dia/);
  assert.doesNotMatch(vazia, /Dizer-lho/);
  const com = async (l: Linha, m: Linha = {}) => (await abrir("/mensalidades", { mensalidades: [{ ...DA_LISTA.mensalidades, ...l, ...m }, { ...DA_LOJA, ...l }, { ...DA_CONTA, estado: "activa", confirmou: "rui" }] })).texto;
  assert.match(await com({ estado: "em_atraso" }), /<span>Em atraso</);
  assert.match(await com({ estado: "suspensa" }), /<span>Suspensa: não se cobra</);
  assert.match(await com({ estado: "em_atraso", parada: true, idades: { parada: 7200 } }), /<span>O assistente está parado há 2 horas</);
  assert.match(await com({}, { aprovou: ["ana"], avisos: [{ id: ID, passo: "lembrete" }], declarou: { referencia: "FT-1", segura: false, recusou: null } }),
    /referência FT-1\. Desta vez isso não segura o assistente\. Não lhe chegou: o lembrete\. Já viu o dinheiro: ana\./);
  assert.match(await com({}), /Em uso\. Proposta por ana e confirmada por rui/);
  // Quem deve há mais tempo lê-se primeiro, e quem não deve no fim.
  const de = (id: string, nome: string, segundos: number): Linha[] => [{ ...DA_LISTA.mensalidades, loja: id, nome, segundos }, { ...DA_LOJA, id, loja: id, nome }];
  const ordem = (await abrir("/mensalidades", { mensalidades: [{ ...DA_LOJA, id: "c", loja: "c", nome: "Em dia" }, ...de("a", "Recente", 60), ...de("b", "Antiga", 9000)] })).texto;
  assert.deepEqual([...ordem.matchAll(/<strong>([^<]+)</g)].map((m) => m[1]), ["Antiga", "Recente", "Em dia"]);
});

test("as contas dos custos não passam por vírgula flutuante, e o que não se sabe diz-se", async () => {
  // 0,000935 USD a 981 Kz são 0,917235 Kz. Metade de um cêntimo arredonda para cima.
  assert.deepEqual(["0", "0.000935", "1", "0.5", "470"].map(emMinor), [0n, 92n, 98_100n, 49_050n, 46_107_000n]);
  assert.equal(emMinor("90071992547409.93"), 8_836_062_468_900_914_133n);
  for (const mau of [null, "", "-1", "1e-7", "x"]) assert.throws(() => emMinor(mau), /custo_ilegivel/);
  const loja = { loja: LOJA, nome: "Loja Mares", chamadas: 2, modelo_usd: "0.5", sem_preco: 1, imagens_usd: "0.01", sms: 2, sms_incertos: 1, meta_usd: "0.004", meta_sem_preco: 0,
    cobrado_minor: 4_500_000, pago_minor: 0, teste_ate: null };
  const { texto, pedidas } = await abrir("/custos", { custos: [{ mes: "2027-01-01", base_minor: 4_500_000, lojas: [{ ...loja, cobrado_minor: null, teste_ate: "2027-01-20" }] },
    { mes: "2026-12-01", base_minor: 4_500_000, lojas: [loja] }] });
  assert.deepEqual(pedidas, ["custos"]);
  // 490,50 + 9,81 + 56.
  for (const o of [/01\/2027, que ainda não acabou/, /Custou-nos 556,31 Kz: modelo 490,50 Kz \(2 chamadas\), 2 SMS 56 Kz, imagens 9,81 Kz/, /está em teste até 20\/01\/2027/,
    /Cobrou-se 45 000 Kz, e pagou 0 Kz/, /Deixou -556,31 Kz/, /1 chamada sem preço conhecido/, /1 SMS sem resposta do fornecedor\. Não se sabe se saiu/, /Deixou -556,31 Kz[\s\S]*a Meta: 3,92 Kz/, /461 070 Kz a 716 130 Kz/, /pagam-no 11 a 17 lojas/]) assert.match(texto, o);
  const ordem = (await abrir("/custos", { custos: [{ mes: "2027-01-01", base_minor: null, lojas: [{ ...loja, nome: "Deixa mais", pago_minor: 4_500_000, meta_sem_preco: 1 }, { ...loja, nome: "Deixa menos", cobrado_minor: null, teste_ate: "2026-12-20" }] }] })).texto;
  assert.deepEqual([...ordem.matchAll(/<strong>([^<]+)</g)].map((m) => m[1]), ["Deixa menos", "Deixa mais"]);
  assert.match(ordem, /Há 1 mensagem sem preço/);
  assert.doesNotMatch(ordem, /está em teste/);
  const sem = (await abrir("/custos", { custos: [{ mes: "2027-01-01", base_minor: null, lojas: [] }, { mes: "2026-12-01", base_minor: null, lojas: [] }] })).texto;
  assert.match(sem, /Nenhuma loja custou nem pagou nada[\s\S]*não tem preço de base/);
});

test("as contas só as abre quem decide pagamentos, e o resto nem sabe que existem", async () => {
  for (const perfil of ["nomes", "documentos"]) {
    for (const caminho of ["/mensalidades", "/custos"]) {
      const r = await abrir(caminho, {}, { ...ANA, perfil });
      assert.deepEqual([r.estado, r.pedidas], [404, []], `${perfil} ${caminho}`);
    }
    assert.doesNotMatch((await abrir("/", {}, { ...ANA, perfil })).texto, /href="\/(mensalidades|custos)"/);
  }
  assert.match((await abrir("/", {}, { ...ANA, perfil: "pagamentos" })).texto, /href="\/mensalidades"[\s\S]*href="\/custos"[\s\S]*<code>convidar<\/code>/);
  const ataque = `"><script>alert(1)</script>`;
  const suja = (l: Linha): Linha => Object.fromEntries(Object.entries(l).map(([k, v]) => [k, typeof v === "string" && !["tipo", "loja", "id"].includes(k) ? ataque : v]));
  const sujas = { mensalidades: [suja(DA_LISTA.mensalidades), { ...suja(DA_LOJA), itens: [suja((DA_LOJA["itens"] as Linha[])[0] as Linha)] }, suja(DA_CONTA)],
    custos: [{ mes: "2027-01-01", base_minor: 1, lojas: [{ nome: ataque, modelo_usd: "0", imagens_usd: "0", meta_usd: "0", sms: 0, cobrado_minor: null, pago_minor: 0, teste_ate: ataque }] }] };
  for (const caminho of ["/mensalidades", "/custos"]) {
    const { estado, texto } = await abrir(caminho, sujas);
    assert.equal(estado, 200);
    assert.ok(texto.includes("&lt;script&gt;") && !texto.includes("<script"), caminho);
  }
});

test("a página explica todas as marcas que o sistema põe num documento", () => {
  assert.deepEqual(Object.keys(MARCAS).sort(), [...MARCAS_DO_KYC].sort());
});

test("se uma lista falhar não se mostra nenhuma, e a causa não sai", async () => {
  const falhas: string[] = [];
  const r = await criarGestao({
    quemE: async () => ANA, falhou: (nome) => falhas.push(nome),
    ler: async (lista) => { if (lista === "nomes") throw new TypeError("segredo"); return [DA_LISTA[lista as Lista]]; },
  }).request("/");
  const texto = await r.text();
  assert.equal(r.status, 503);
  assert.doesNotMatch(texto, /segredo|Loja Mares/);
  assert.deepEqual(falhas, ["TypeError"]);
});

test("a página só lê", async () => {
  const app = criarGestao({ ler: ler({}), quemE: async () => ANA });
  assert.deepEqual([...new Set(app.routes.map((r) => r.method))], ["GET"]);
});

test("abre a leitura antes de ler, e sem abertura não lê", async () => {
  const pedidos: [string, readonly unknown[]][] = [];
  const base = (falha?: string): Consultavel => ({
    query: async (sql, valores) => {
      pedidos.push([sql, valores]);
      if (sql === falha) throw new Error("caiu");
      return { rows: [sql === SQL_ABRIR ? { chave: "k" } : { linhas: [linha()] }] };
    },
  });
  assert.equal((await leiturasDaBase(base())("nomes", ANA)).length, 1);
  assert.deepEqual(pedidos, [[SQL_ABRIR, ["ana", "nomes", ANA.sessao]], [SQL_LINHAS, ["nomes", "k"]]]);
  pedidos.length = 0;
  await assert.rejects(leiturasDaBase(base(SQL_ABRIR))("nomes", ANA));
  assert.equal(pedidos.length, 1);
});

test("o lote passa as leituras para a auditoria em cada volta, e uma falha não o derruba", async () => {
  const pedidos: string[] = [];
  const ditos: unknown[] = [];
  const log = { error: (campos: unknown) => void ditos.push(campos) } as never;
  await encadearLeituras({ query: async (sql: string) => (pedidos.push(sql), { rows: [] }) } as never, log);
  assert.deepEqual([pedidos, ditos], [[SQL_ENCADEAR_LEITURAS], []]);
  await encadearLeituras({ query: async () => { throw Object.assign(new Error("x"), { code: "57P01" }); } } as never, log);
  assert.match(JSON.stringify(ditos), /leituras_da_gestao_por_encadear/);
  // Corre na volta que lê a espera, e não só existe.
  assert.match(readFileSync(new URL("../src/lote.ts", import.meta.url), "utf8"), /void encadearLeituras\(lote, log\);/);
});

test("dinheiro e tempo lêem-se como se dizem", () => {
  assert.equal(dinheiro(2_400_000), "24 000 Kz");
  assert.equal(dinheiro(150), "1,50 Kz");
  assert.equal(dinheiro("900719925474099300"), "9 007 199 254 740 993 Kz");
  assert.deepEqual([5, 120, 3600, 7200, 86_400, 200_000].map(idade), ["há 1 minuto", "há 2 minutos", "há 1 hora", "há 2 horas", "há 1 dia", "há 2 dias"]);
});

test("KAM-676: de quem diz que não recebeu vê-se a encomenda, o que a loja tem por entregar, e se já devolveu", () => {
  const entrega = (estado: string, loja: Linha): Linha => ({
    numero: "ABCD2345", minor: 4_500_000, estado, paga_em: "2027-01-01T09:00:00Z", entregue_em: "2027-01-01T12:00:00Z", respondeu_em: "2027-01-02T09:00:00Z", loja });
  const factos = (estado: string, loja: Linha) =>
    JSON.stringify(casosDaLista("casos", [linha({ especie: "nao_recebeu", entrega: entrega(estado, loja) })])[0]);
  const ligado = factos("entregue", { preso: 4_500_000, limite: 25_000_000, parada: true });
  for (const trecho of ["ABCD2345", "de um limite de", "Já só vende a quem paga ao receber"]) assert.ok(ligado.includes(trecho), trecho);
  assert.doesNotMatch(ligado, /Devolução/);
  // Com o limite desligado, a loja não está parada, e não se diz que está.
  assert.doesNotMatch(factos("entregue", { preso: 4_500_000, limite: null, parada: true }), /Já só vende|de um limite de/);
  assert.match(factos("reembolso_pendente", {}), /ainda não registou que o fez/);
  assert.match(factos("reembolsada", {}), /já devolveu o dinheiro/);
});
