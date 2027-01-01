/** A entrada na página dos gestores (KAM-652): só uma chave inscrita, que não se copia, e uma vez por desafio. */

import assert from "node:assert/strict";
import { createHash, generateKeyPairSync, sign, type KeyObject } from "node:crypto";
import { test } from "node:test";

import { criarGestao } from "../src/gestao/app.ts";
import { ListaInvalidaError, chaveDe, lerPessoas } from "../src/gestao/chaves.ts";
import { ANONIMAS_POR_MINUTO, COOKIE, Entrada, type Facto, sitioDe } from "../src/gestao/entrada.ts";
import { NOME_DO_COOKIE_DO_PAINEL, cookieDoPainel } from "../src/painel/sessao.ts";

const ORIGEM = "https://gestao.exemplo.test";
const SITIO = sitioDe(ORIGEM);
const b64 = (b: Buffer): string => b.toString("base64url");
const PRESENTE = 1, PROVOU = 4, COPIA_SE = 8, COPIADA = 16;

interface Chave { readonly credencial: string; readonly privada: KeyObject; readonly alg: string; readonly spki: string }
function chave(tipo: "ec" | "rsa" = "ec", semente = Math.random().toString()): Chave {
  const par = tipo === "ec" ? generateKeyPairSync("ec", { namedCurve: "prime256v1" }) : generateKeyPairSync("rsa", { modulusLength: 2048 });
  return {
    credencial: b64(createHash("sha256").update(semente).digest()), privada: par.privateKey, alg: tipo === "ec" ? "-7" : "-257",
    spki: b64(par.publicKey.export({ format: "der", type: "spki" })),
  };
}
const linha = (pessoa: string, c: Chave, perfil = "pagamentos"): string => `${pessoa} ${perfil} ${c.credencial} ${c.alg} ${c.spki}`;

function autenticador(marcas: number, contador: number, nome = SITIO.nome, credencial?: string): Buffer {
  const fim = Buffer.alloc(5);
  fim[0] = marcas;
  fim.writeUInt32BE(contador, 1);
  const partes = [createHash("sha256").update(nome).digest(), fim];
  if (credencial !== undefined) {
    const id = Buffer.from(credencial, "base64url"), tamanho = Buffer.alloc(18);
    tamanho.writeUInt16BE(id.length, 16);
    partes.push(tamanho, id, Buffer.from([0xa0]));
  }
  return Buffer.concat(partes);
}

interface Pedido { marcas?: number; contador?: number; nome?: string; origem?: string; tipo?: string; crossOrigin?: boolean; desafio?: string; assina?: Chave }

function ambiente(textoInicial: string) {
  let texto = textoInicial, agora = Date.UTC(2027, 0, 2, 9), baseEmBaixo = false;
  const factos: [Facto, string | null, boolean][] = [], recusas: string[] = [];
  const entrada = new Entrada({
    sitio: SITIO, pessoas: async () => lerPessoas(texto), agora: () => agora, recusou: (r) => recusas.push(r),
    registar: async (facto, pessoa, sessao) => {
      if (baseEmBaixo) throw new Error("sem base");
      factos.push([facto, pessoa, sessao !== null]);
    },
  });
  const app = criarGestao({ ler: async () => [], entrada });
  const enviar = (caminho: string, campos: Record<string, string>, cabecalhos: Record<string, string> = {}) =>
    app.request(ORIGEM + caminho, {
      method: "POST", body: new URLSearchParams(campos).toString(),
      headers: { origin: ORIGEM, "content-type": "application/x-www-form-urlencoded", ...cabecalhos },
    });
  const desafio = async (pagina = "/entrar") => /data-desafio="([^"]+)"/.exec(await (await app.request(pagina)).text())?.[1] as string;
  const responder = async (c: Chave, p: Pedido = {}) => {
    const cliente = Buffer.from(JSON.stringify({
      type: p.tipo ?? "webauthn.get", challenge: p.desafio ?? (await desafio()), origin: p.origem ?? ORIGEM, crossOrigin: p.crossOrigin ?? false }));
    const dados = autenticador(p.marcas ?? PRESENTE | PROVOU, p.contador ?? 0, p.nome);
    return { credencial: c.credencial, cliente: b64(cliente), autenticador: b64(dados),
      assinatura: b64(sign("sha256", Buffer.concat([dados, createHash("sha256").update(cliente).digest()]), (p.assina ?? c).privada)) };
  };
  const entrar = async (c: Chave, p: Pedido = {}) => {
    const r = await enviar("/entrar", await responder(c, p));
    return { estado: r.status, cookie: r.headers.get("set-cookie")?.split(";")[0] ?? "", tudo: r.headers.get("set-cookie") ?? "" };
  };
  const ver = async (cookie: string) => (await app.request("/", { headers: { cookie } })).status;
  return { app, entrada, enviar, desafio, responder, entrar, ver, factos, recusas,
    lista: (t: string) => (texto = t), passar: (ms: number) => (agora += ms), cortar: (v: boolean) => (baseEmBaixo = v) };
}

const ANA = chave(), RUI = chave("rsa");
const LISTA = `# as pessoas\n${linha("ana", ANA)}\n\n${linha("rui", RUI, "nomes")} # segunda\n`;
const MIN = 60_000;

test("quem tem a chave inscrita entra, vê e sai, e fica tudo escrito", async () => {
  for (const [quem, c] of [["ana", ANA], ["rui", RUI]] as const) {
    const a = ambiente(LISTA);
    const { estado, cookie, tudo } = await a.entrar(c);
    assert.equal(estado, 303);
    assert.match(tudo, /^__Host-kamba_gestao=[\w-]{43}; Path=\/; Secure; HttpOnly; SameSite=Strict$/);
    assert.equal(await a.ver(cookie), 200);
    assert.equal((await a.enviar("/sair", {}, { cookie })).status, 303);
    assert.equal(await a.ver(cookie), 403);
    assert.deepEqual(a.factos, [["entrou", quem, true], ["saiu", quem, true]]);
  }
});

test("uma resposta que não serve não entra, e a falha fica escrita com a pessoa só se a assinatura for dela", async () => {
  const casos: [string, Pedido, string | null][] = [
    ["origem", { origem: "https://gestao.exemplo.test.mau.test" }, null],
    ["origem", { crossOrigin: true }, null],
    ["tipo", { tipo: "webauthn.create" }, null],
    ["desafio", { desafio: b64(Buffer.alloc(56)) }, null],
    ["desafio", { desafio: "" }, null],
    ["assinatura", { assina: RUI }, null],
    ["nome_da_pagina", { nome: "exemplo.test" }, "ana"],
    ["copia_se", { marcas: PRESENTE | PROVOU | COPIA_SE }, "ana"],
    ["copia_se", { marcas: PRESENTE | PROVOU | COPIA_SE | COPIADA }, "ana"],
    ["copia_se", { marcas: PRESENTE | PROVOU | COPIADA }, "ana"],
    ["sem_pessoa", { marcas: PRESENTE }, "ana"],
    ["sem_pessoa", { marcas: PROVOU }, "ana"],
  ];
  for (const [recusa, pedido, pessoa] of casos) {
    const a = ambiente(LISTA);
    const r = await a.entrar(ANA, pedido);
    assert.deepEqual([r.estado, r.cookie, a.recusas, a.factos], [403, "", [recusa], [["falhou", pessoa, false]]], JSON.stringify(pedido));
  }
  const a = ambiente(LISTA);
  assert.equal((await a.entrar(chave())).estado, 403);
  assert.deepEqual([a.recusas, a.factos], [["desconhecida"], [["falhou", null, false]]]);
  // Os dados mexidos depois de assinados.
  const r = await a.responder(ANA, { marcas: PRESENTE | PROVOU | COPIA_SE });
  const limpo = Buffer.from(r.autenticador, "base64url");
  limpo[32] = PRESENTE | PROVOU;
  assert.equal((await a.enviar("/entrar", { ...r, autenticador: b64(limpo) })).status, 403);
  assert.equal(a.recusas.at(-1), "assinatura");
});

test("um desafio serve uma vez, durante dois minutos, e só para o que foi pedido", async () => {
  const a = ambiente(LISTA);
  const r = await a.responder(ANA);
  assert.equal((await a.enviar("/entrar", r)).status, 303);
  assert.equal((await a.enviar("/entrar", r)).status, 403);
  // O mesmo desafio escrito de outra forma continua gasto.
  const desafio = (JSON.parse(Buffer.from(r.cliente, "base64url").toString()) as { challenge: string }).challenge;
  for (const outra of [`${desafio}=`, `${desafio}.`]) assert.equal((await a.entrar(ANA, { desafio: outra })).estado, 403);
  // Dois pedidos iguais ao mesmo tempo: só um entra.
  const juntos = await a.responder(ANA);
  assert.deepEqual((await Promise.all([1, 2].map(async () => (await a.enviar("/entrar", juntos)).status))).sort(), [303, 403]);
  const cedo = await a.responder(ANA), tarde = await a.responder(ANA);
  a.passar(2 * MIN);
  assert.equal((await a.enviar("/entrar", cedo)).status, 303);
  a.passar(1);
  assert.equal((await a.enviar("/entrar", tarde)).status, 403);
  assert.equal((await a.entrar(ANA, { desafio: await a.desafio("/inscrever") })).estado, 403);
  assert.deepEqual(a.recusas, Array(6).fill("desafio"));
});

test("um contador que não anda recusa-se, e uma chave sem contador serve", async () => {
  const a = ambiente(LISTA);
  const estados = [];
  for (const contador of [5, 6, 6, 3, 0, 7]) estados.push((await a.entrar(ANA, { contador })).estado);
  assert.deepEqual(estados, [303, 303, 403, 403, 403, 303]);
  for (const contador of [0, 0]) assert.equal((await a.entrar(RUI, { contador })).estado, 303);
});

test("a sessão acaba aos 15 minutos sem uso e às 4 horas, e com a chave retirada no pedido seguinte", async () => {
  const a = ambiente(LISTA);
  let { cookie } = await a.entrar(ANA);
  a.passar(15 * MIN);
  assert.equal(await a.ver(cookie), 200);
  a.passar(15 * MIN + 1);
  assert.equal(await a.ver(cookie), 403);
  ({ cookie } = await a.entrar(ANA));
  for (let i = 0; i < 16; i += 1) (a.passar(15 * MIN), assert.equal(await a.ver(cookie), 200, `volta ${i}`));
  a.passar(1);
  assert.equal(await a.ver(cookie), 403);

  ({ cookie } = await a.entrar(ANA));
  a.lista(linha("rui", RUI));
  assert.equal(await a.ver(cookie), 403);
  a.lista(LISTA);
  assert.equal(await a.ver(cookie), 403, "voltar a pôr a chave não devolve a sessão");
  ({ cookie } = await a.entrar(ANA));
  a.lista(linha("rui", RUI));
  await a.entrar(RUI);
  a.lista(LISTA);
  assert.equal(await a.ver(cookie), 403, "basta que alguém leia a lista enquanto a chave está fora");
  ({ cookie } = await a.entrar(ANA));
  a.lista(linha("outra", ANA));
  assert.equal(await a.ver(cookie), 403, "a chave passou para outro código");
  a.lista(LISTA);
  ({ cookie } = await a.entrar(ANA));
  a.lista(`${LISTA}\numa linha partida`);
  assert.equal(await a.ver(cookie), 503);
  assert.equal((await a.enviar("/entrar", await a.responder(RUI))).status, 503);
});

test("cada chave tem no máximo três sessões, e a mais antiga acaba", async () => {
  const a = ambiente(LISTA);
  const cookies = [];
  // Entrar outra vez no mesmo navegador acaba a sessão que lá estava.
  const antes = (await a.entrar(ANA)).cookie;
  assert.equal((await a.enviar("/entrar", await a.responder(ANA), { cookie: antes })).status, 303);
  assert.equal(await a.ver(antes), 403);
  for (let i = 0; i < 4; i += 1) cookies.push((await a.entrar(ANA)).cookie);
  const doRui = (await a.entrar(RUI)).cookie;
  assert.deepEqual(await Promise.all([...cookies, doRui].map(a.ver)), [403, 200, 200, 200, 200]);
});

test("quem não tem chave não gasta a auditoria, nem apaga a falha de quem a tem", async () => {
  const a = ambiente(LISTA);
  for (let i = 0; i < ANONIMAS_POR_MINUTO + 5; i += 1) assert.equal((await a.enviar("/entrar", { lixo: "x" })).status, 403);
  assert.equal(a.factos.length, ANONIMAS_POR_MINUTO);
  assert.deepEqual([a.recusas.length, a.recusas.at(-1)], [ANONIMAS_POR_MINUTO + 1, "anonimas_a_mais"]);
  assert.equal((await a.entrar(ANA, { marcas: PRESENTE })).estado, 403);
  assert.deepEqual(a.factos.at(-1), ["falhou", "ana", false]);
  assert.equal((await a.entrar(ANA)).estado, 303);
  a.passar(MIN);
  await a.enviar("/entrar", {}, { origin: "https://mau.test" });
  assert.deepEqual([a.factos.at(-1), a.recusas.at(-1)], [["falhou", null, false], "origem"]);
});

test("sair com a sessão já acabada não escreve uma saída com a hora errada", async () => {
  const a = ambiente(LISTA);
  const { cookie } = await a.entrar(ANA);
  a.passar(16 * MIN);
  assert.equal((await a.enviar("/sair", {}, { cookie })).status, 303);
  assert.deepEqual(a.factos, [["entrou", "ana", true]]);
});

test("sem se poder escrever na auditoria ninguém entra, e sair acaba a sessão na mesma", async () => {
  const a = ambiente(LISTA);
  const { cookie } = await a.entrar(ANA);
  a.cortar(true);
  assert.deepEqual(await a.entrar(ANA), { estado: 503, cookie: "", tudo: "" });
  const r = await a.enviar("/sair", {}, { cookie });
  assert.equal(r.status, 503);
  assert.match(r.headers.get("set-cookie") ?? "", /Max-Age=0/);
  assert.equal(await a.ver(cookie), 403);
});

test("um formulário de outro sítio, ou grande de mais, não entra, não sai e não inscreve", async () => {
  const a = ambiente(LISTA);
  const { cookie } = await a.entrar(ANA);
  const r = await a.responder(ANA);
  for (const origin of ["https://mau.test", "null"]) {
    assert.equal((await a.enviar("/entrar", r, { origin })).status, 403);
    assert.equal((await a.enviar("/sair", {}, { origin, cookie })).status, 403);
  }
  assert.equal((await a.enviar("/entrar", { ...r, lixo: "x".repeat(20_000) })).status, 403);
  assert.equal(await a.ver(cookie), 200);
  assert.equal((await a.enviar("/entrar", r)).status, 303, "nenhuma das recusas gastou o desafio");
});

test("o cookie da página não serve no painel das lojas, e o de lá não serve aqui", async () => {
  const a = ambiente(LISTA);
  const { cookie } = await a.entrar(ANA);
  const valor = cookie.slice(COOKIE.length + 1);
  for (const nome of [NOME_DO_COOKIE_DO_PAINEL, "kamba_registo", "kamba_gestao", "__Host-kamba_gestao2"]) assert.equal(await a.ver(`${nome}=${valor}`), 403);
  assert.equal(cookieDoPainel(cookie), null);
});

test("a lista recusa-se toda com uma linha que não serve, e com a mesma chave em dois sítios", () => {
  assert.equal(lerPessoas(LISTA).size, 2);
  assert.equal(lerPessoas("").size, 0);
  const outra = { ...chave(), spki: ANA.spki };
  const curta = b64(generateKeyPairSync("rsa", { modulusLength: 1024 }).publicKey.export({ format: "der", type: "spki" }));
  const p384 = b64(generateKeyPairSync("ec", { namedCurve: "secp384r1" }).publicKey.export({ format: "der", type: "spki" }));
  // A mesma chave, com o ponto comprimido: outros octetos, e a mesma pessoa a contar por duas.
  const { x = "", y = "" } = chaveDe("-7", ANA.spki)?.export({ format: "jwk" }) ?? {};
  const comprimida = b64(Buffer.concat([Buffer.from("3039301306072a8648ce3d020106082a8648ce3d030107032200", "hex"),
    Buffer.from([2 + ((Buffer.from(y, "base64url").at(-1) as number) & 1)]), Buffer.from(x, "base64url")]));
  assert.ok(chaveDe("-7", comprimida));
  const mas: [string, string][] = [
    [linha("rui", { ...chave(), spki: comprimida }), "chave_repetida"],
    [linha("ana", RUI, "nomes"), "perfil_diferente"],
    [linha("ana", ANA).replace(/ \S+$/, ""), "sem_cinco_campos"],
    [linha("Ana", ANA), "codigo_invalido"],
    [linha("ana", ANA, "tudo"), "perfil_desconhecido"],
    [linha("ana", ANA, "toString"), "perfil_desconhecido"],
    [linha("ana", { ...ANA, credencial: "abc" }), "credencial_invalida"],
    [linha("ana", { ...ANA, alg: "-257" }), "chave_publica_invalida"],
    [linha("ana", { ...ANA, alg: "-257", spki: curta }), "chave_publica_invalida"],
    [linha("ana", { ...ANA, spki: p384 }), "chave_publica_invalida"],
    [linha("rui", ANA), "chave_repetida"],
    [linha("rui", outra), "chave_repetida"],
  ];
  for (const [m, porque] of mas) {
    assert.throws(() => lerPessoas(`${linha("ana", ANA)}\n${m}`), (e: Error) =>
      e instanceof ListaInvalidaError && e.message === `lista_${porque}_linha_2` && !e.message.includes(ANA.spki.slice(0, 9)), m);
  }
});

test("preparar uma chave dá a linha da lista, e recusa a que se copia ou não pede PIN", async () => {
  const a = ambiente("");
  const c = chave();
  const criar = async (marcas: number, mais: Record<string, string> = {}, credencial = c.credencial, fim = "/inscrever") => {
    const cliente = JSON.stringify({ type: "webauthn.create", challenge: await a.desafio(fim), origin: ORIGEM });
    const r = await a.enviar("/inscrever", { pessoa: "ana", perfil: "pagamentos", credencial: c.credencial, algoritmo: c.alg, publica: c.spki,
      cliente: b64(Buffer.from(cliente)), autenticador: b64(autenticador(marcas | 0x40, 0, SITIO.nome, credencial)), ...mais });
    return { estado: r.status, texto: await r.text() };
  };
  const certo = await criar(PRESENTE | PROVOU);
  assert.equal(certo.estado, 200);
  const dada = /<code>([^<]+)<\/code>/.exec(certo.texto)?.[1] as string;
  assert.equal(dada, linha("ana", c));
  assert.equal((await a.entrar(c)).estado, 403, "sem a linha na lista a chave não abre nada");
  a.lista(dada);
  assert.equal((await a.entrar(c)).estado, 303);

  const copia = await criar(PRESENTE | PROVOU | COPIA_SE);
  assert.equal(copia.estado, 403);
  assert.match(copia.texto, /pode ser copiada/);
  assert.match((await criar(PRESENTE)).texto, /não pediu PIN/);
  for (const r of [criar(PRESENTE | PROVOU, { pessoa: "ana\nrui" }), criar(PRESENTE | PROVOU, { pessoa: "ana pagamentos" }),
    criar(PRESENTE | PROVOU, { pessoa: `${linha("rui", RUI)} #` }), criar(PRESENTE | PROVOU, { perfil: "tudo" }),
    criar(PRESENTE | PROVOU, { algoritmo: "-257" }), criar(PRESENTE | PROVOU, {}, chave().credencial), criar(PRESENTE | PROVOU, {}, c.credencial, "/entrar")]) {
    assert.equal((await r).estado, 403);
  }
});

test("só as páginas da chave têm guião, e só o nosso", async () => {
  const a = ambiente(LISTA);
  for (const caminho of ["/entrar", "/inscrever"]) {
    const r = await a.app.request(caminho);
    const csp = r.headers.get("content-security-policy") ?? "", texto = await r.text();
    const nonce = /script-src 'nonce-([0-9a-f]{32})'/.exec(csp)?.[1];
    assert.ok(nonce && texto.includes(`<script nonce="${nonce}">`), caminho);
    assert.doesNotMatch(csp, /unsafe|connect-src|https:/);
    const script = /<script[^>]*>([\s\S]*)<\/script>/.exec(texto)?.[1] as string;
    assert.doesNotThrow(() => new Function(script));
    assert.doesNotMatch(script, /PEDIR\(\)/);
    for (const [, padrao] of texto.matchAll(/pattern="([^"]+)"/g)) assert.doesNotThrow(() => new RegExp(padrao as string, "v"));
    // Com `no-referrer` o navegador manda `Origin: null`, e ninguém entrava.
    assert.equal(r.headers.get("referrer-policy"), "same-origin");
  }
  const { cookie } = await a.entrar(ANA);
  const r = await a.app.request("/", { headers: { cookie } });
  assert.doesNotMatch(r.headers.get("content-security-policy") ?? "", /script-src/);
});

test("o endereço é a origem completa, em https", () => {
  for (const mau of ["http://gestao.exemplo.test", `${ORIGEM}/`, `${ORIGEM}/x`, "gestao", "https://10.0.0.1", "https://[::1]"]) assert.throws(() => sitioDe(mau), mau);
  assert.deepEqual(sitioDe("http://localhost:3019"), { origem: "http://localhost:3019", nome: "localhost" });
});
