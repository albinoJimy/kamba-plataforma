/** Responder na página dos gestores (KAM-654, KAM-655): só vale o que a chave de uma pessoa assinou, uma vez, e sobre o que ela leu. */

import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, readdirSync } from "node:fs";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { test } from "node:test";

import { criarGestao } from "../src/gestao/app.ts";
import { lerPessoas } from "../src/gestao/chaves.ts";
import { DECIDE_SE_AQUI, DESFECHOS, type Pedido, desafioDo, desfechoDe, lerPedido, motivoServe, textoDoPedido, valorEscrito } from "../src/gestao/decisoes.ts";
import { type AbrirDocumento, documentosEm } from "../src/gestao/documentos.ts";
import { Entrada } from "../src/gestao/entrada.ts";
import { type Assinado, PRAZO_DO_NUMERO_MS, type Porteiro, SQL_DECIDIR, criarPorteiro } from "../src/gestao/porteiro.ts";
import { ESPECIES, type Leitura, type Linha, type Lista, revisorDe } from "../src/gestao/textos.ts";
import { COPIA_SE, type Chave, ORIGEM, type Pedido as DaChave, PRESENTE, PROVOU, SITIO, b64, chave, linha, responder } from "./chaves_de_ensaio.ts";

const CONSOLA = readFileSync(new URL("../../../infra/modules/host-base/kamba_breakglass.py", import.meta.url), "utf8");
const MIGRACOES = new URL("../../../db/migrations/versions/", import.meta.url);
const migracao = (nome: string) => readFileSync(new URL(readdirSync(MIGRACOES).find((n) => n.endsWith(nome)) ?? "", MIGRACOES), "utf8");
const MIGRACAO = migracao("_decisoes_dos_gestores.py"), DE_DUAS = migracao("_duas_pessoas_na_pagina.py"), DOS_DOCUMENTOS = migracao("_documentos_na_pagina.py"), DAS_MENSALIDADES = migracao("_mensalidades_na_pagina.py"),
  DA_ENTREGA = migracao("_dinheiro_por_entregar.py");
const LOJA = "11111111-1111-4111-8111-111111111111", ID = "22222222-2222-4222-8222-222222222222";
const ANA = chave(), RUI = chave(), EVA = chave(), LIA = chave();
const LISTA = `${linha("ana", ANA)}\n${linha("rui", RUI, "nomes")}\n${linha("eva", EVA)}\n${linha("lia", LIA, "documentos")}`;
const MOTIVO = "falei com a loja, e confirmou";
const RETIDO: Linha = { id: ID, loja: LOJA, nome: "Loja Mares", segundos: 7200, numero: "Q7M2K9TD", metodo: "manual", valor_minor: 2_400_000, moeda: "AOA",
  razao: "limite_diario", aprovou: null, vista: "a".repeat(64) };

function ambiente(linhas: Partial<Record<Lista, Linha[]>> = { retidos: [RETIDO] }, lista = LISTA, documentos?: AbrirDocumento) {
  let agora = Date.UTC(2027, 0, 2, 9), desfecho: string | Error = "recusado", emBaixo = false;
  const chamadas: (readonly unknown[])[] = [], ditos: string[] = [], falhas: string[] = [];
  const pessoas = async () => lerPessoas(lista);
  const porta = criarPorteiro({
    sitio: SITIO, pessoas, agora: () => agora, dizer: (que, codigo) => ditos.push(`${que}:${codigo}`),
    base: { query: async (sql, valores) => {
      assert.equal(sql, SQL_DECIDIR);
      chamadas.push(valores);
      if (desfecho instanceof Error) throw desfecho;
      return { rows: [{ desfecho }] };
    } },
  });
  const pedir = async (caminho: string, corpo?: unknown) => {
    if (emBaixo) throw new TypeError("fetch failed");
    const r = await porta.request(caminho, corpo === undefined ? {} : { method: "POST", body: typeof corpo === "string" ? corpo : JSON.stringify(corpo) });
    return { estado: r.status, corpo: (await r.json()) as Record<string, string> };
  };
  const porteiro: Porteiro = {
    numero: async () => (await pedir("/numero")).corpo["numero"] as string,
    decidir: async (a) => {
      const r = await pedir("/decidir", a);
      if (r.estado === 503) throw new Error("porteiro_503");
      return r.corpo as never;
    },
  };
  const app = criarGestao({
    ler: async (l: Leitura) => linhas[l as Lista] ?? [], porteiro, documentos, falhou: (n) => falhas.push(n),
    entrada: new Entrada({ sitio: SITIO, pessoas, escrever: async () => {}, agora: () => agora }),
  });
  const enviar = (caminho: string, campos: Record<string, string>, cookie: string, origin = ORIGEM) =>
    app.request(ORIGEM + caminho, { method: "POST", body: new URLSearchParams(campos).toString(), headers: { origin, cookie, "content-type": "application/x-www-form-urlencoded" } });
  const entrar = async (c: Chave) => {
    const d = /data-desafio="([^"]+)"/.exec(await (await app.request("/entrar")).text())?.[1] as string;
    return (await enviar("/entrar", responder(c, d), "")).headers.get("set-cookie")?.split(";")[0] as string;
  };
  const ver = async (caminho: string, cookie: string) => {
    const r = await app.request(caminho, { headers: { cookie } });
    return { estado: r.status, texto: await r.text() };
  };
  return { app, pedir, porteiro, enviar, entrar, ver, chamadas, ditos, falhas,
    passar: (ms: number) => (agora += ms), dar: (d: string | Error) => (desfecho = d), cortar: (v: boolean) => (emBaixo = v) };
}
type Ambiente = ReturnType<typeof ambiente>;

const desescapar = (t: string): string => t.replaceAll("&quot;", '"').replaceAll("&#39;", "'").replaceAll("&lt;", "<").replaceAll("&gt;", ">").replaceAll("&amp;", "&");
const valor = (html: string, nome: string): string => desescapar(new RegExp(`name="${nome}" value="([^"]*)"`).exec(html)?.[1] ?? "");
const RECUSAR = `/decidir/retidos/${ID}/recusar`;
/** Escreve o motivo e chega à página da chave. */
async function confirmar(a: Ambiente, cookie: string, mais: Record<string, string> = {}, caminho = RECUSAR) {
  const ficha = (await a.ver(caminho, cookie)).texto;
  const r = await a.enviar(caminho, { vista: valor(ficha, "vista"), lido: valor(ficha, "lido"), motivo: MOTIVO, verificado: "sim", ...mais }, cookie);
  const texto = await r.text();
  return { estado: r.status, texto, pedido: valor(texto, "pedido"), desafio: /data-desafio="([^"]+)"/.exec(texto)?.[1] ?? "", csp: r.headers.get("content-security-policy") ?? "" };
}

test("uma pessoa escreve o motivo, lê o que vai assinar, assina, e a base recebe só isso", async () => {
  const a = ambiente();
  const cookie = await a.entrar(ANA);
  const caso = (await a.ver(`/caso/retidos/${ID}`, cookie)).texto;
  assert.match(caso, new RegExp(`href="${RECUSAR}"`));
  assert.doesNotMatch(caso, /Na consola/);
  const ficha = await a.ver(RECUSAR, cookie);
  assert.equal(ficha.estado, 200);
  assert.match(ficha.texto, /maxlength="300"[\s\S]*name="verificado" value="sim" required/);
  const c = await confirmar(a, cookie);
  assert.equal(c.estado, 200);
  for (const o of [/Confirme antes de assinar/, /24 000 Kz/, /Loja Mares/, new RegExp(MOTIVO), /disse que as fez/, /O pedido volta a esperar pagamento/]) assert.match(c.texto, o);
  const pedido = JSON.parse(c.pedido) as Pedido;
  assert.deepEqual({ ...pedido, numero: "" }, { v: 3, numero: "", pessoa: "ana", lista: "retidos", caso: ID, vista: RETIDO["vista"], loja: LOJA, valor_minor: 2_400_000,
    moeda: "AOA", resposta: "recusar", verificado: true, valor_visto_minor: null, prova: null, documento: null, motivo: MOTIVO });
  assert.equal(c.desafio, desafioDo(c.pedido));
  assert.deepEqual(a.chamadas, [], "nada chega à base antes da chave");
  // O guião é o da chave, com o nonce, e sem a recarga que perdia o que se escreveu.
  const script = /<script nonce="([0-9a-f]{32})">([\s\S]*)<\/script>/.exec(c.texto);
  assert.ok(c.csp.includes(`script-src 'nonce-${script?.[1]}'`));
  assert.doesNotThrow(() => new Function(script?.[2] as string));
  assert.doesNotMatch(script?.[2] as string, /setTimeout|PEDIR\(\)/);

  const assinado = responder(ANA, c.desafio);
  const r = await a.enviar("/assinar", { pedido: c.pedido, ...assinado }, cookie);
  assert.equal(r.status, 200);
  assert.match(await r.text(), /<h1>Feito<[\s\S]*volta a esperar pagamento/);
  const de = (t: string) => Buffer.from(t, "base64url");
  assert.deepEqual(a.chamadas, [[c.pedido, ANA.credencial, de(ANA.spki), de(assinado.cliente), de(assinado.autenticador), de(assinado.assinatura)]]);
  assert.deepEqual(a.ditos, ["decidiu:recusado"]);
});

test("o porteiro recusa o que a chave daquela pessoa não assinou, e a base não chega a saber", async () => {
  const base = async (a: Ambiente, mais: Partial<Pedido> = {}): Promise<Pedido> => ({
    numero: await a.porteiro.numero(), pessoa: "ana", lista: "retidos", caso: ID, vista: "a".repeat(64), loja: LOJA, valor_minor: 2_400_000, moeda: "AOA",
    resposta: "recusar", verificado: true, valor_visto_minor: null, prova: null, documento: null, motivo: MOTIVO, ...mais });
  const mandar = async (mais: Partial<Pedido>, c: Chave, p: DaChave, mexer: (x: Assinado) => Assinado = (x) => x, antes: (a: Ambiente) => unknown = () => {}) => {
    const a = ambiente();
    const texto = textoDoPedido(await base(a, mais));
    antes(a);
    const r = await a.pedir("/decidir", mexer({ pedido: texto, ...responder(c, desafioDo(texto), p) }));
    return { ...r, chamadas: a.chamadas.length };
  };
  assert.deepEqual(await mandar({}, ANA, {}), { estado: 200, corpo: { desfecho: "recusado" }, chamadas: 1 });
  const casos: [string, Partial<Pedido>, Chave, DaChave, ((x: Assinado) => Assinado)?, ((a: Ambiente) => unknown)?][] = [
    // O texto trocado depois de assinado.
    ["desafio", {}, ANA, {}, (x) => ({ ...x, pedido: x.pedido.replace(ID, LOJA) })],
    ["desafio", {}, ANA, {}, (x) => ({ ...x, pedido: x.pedido.replace("falei", "calei") })],
    ["assinatura", {}, ANA, { assina: RUI }],
    ["assinatura", {}, ANA, {}, (x) => ({ ...x, credencial: RUI.credencial })],
    ["desconhecida", {}, chave(), {}],
    ["outra_pessoa", { pessoa: "rui" }, ANA, {}],
    ["perfil", { pessoa: "rui" }, RUI, {}],
    ["origem", {}, ANA, { origem: "https://mau.test" }],
    ["tipo", {}, ANA, { tipo: "webauthn.create" }],
    ["nome_da_pagina", {}, ANA, { nome: "exemplo.test" }],
    ["sem_pessoa", {}, ANA, { marcas: PRESENTE }],
    ["copia_se", {}, ANA, { marcas: PRESENTE | PROVOU | COPIA_SE }],
    ["prazo", {}, ANA, {}, (x) => x, (a) => a.passar(PRAZO_DO_NUMERO_MS + 1)],
    ["prazo", { numero: b64(Buffer.alloc(56)) }, ANA, {}],
    // Fora da lista fechada, ou sem o que a consola pede.
    ["pedido", { resposta: "descartar" }, ANA, {}],
    ["pedido", { resposta: "libertar" }, ANA, {}],
    ["pedido", { resposta: "libertar", valor_visto_minor: 0 }, ANA, {}],
    ["pedido", { resposta: "libertar", valor_visto_minor: 1, prova: "chamada" }, ANA, {}],
    ["pedido", { valor_visto_minor: 1 }, ANA, {}],
    ["pedido", { resposta: "retomar", lista: "paradas" }, ANA, {}],
    ["pedido", { resposta: "retomar", lista: "paradas", prova: "toString" }, ANA, {}],
    ["pedido", { resposta: "toString" }, ANA, {}],
    ["pedido", { lista: "casos" }, ANA, {}],
    ["pedido", { verificado: false }, ANA, {}],
    ["pedido", { motivo: "nada" }, ANA, {}],
    ["pedido", { caso: "x" }, ANA, {}],
    ["pedido", { vista: "" }, ANA, {}],
    ["pedido", { valor_minor: 1.5 }, ANA, {}],
  ];
  for (const [recusa, mais, c, p, mexer, antes] of casos) {
    assert.deepEqual(await mandar(mais, c, p, mexer, antes), { estado: 403, corpo: { recusa }, chamadas: 0 }, `${recusa} ${JSON.stringify(mais)}`);
  }
  const a = ambiente();
  for (const lixo of ["", "{", "null", "[]", JSON.stringify({ pedido: 1 }), "x".repeat(40_000)]) assert.deepEqual((await a.pedir("/decidir", lixo)).corpo, { recusa: "pedido" }, lixo.slice(0, 20));
  assert.equal(a.chamadas.length, 0);
});

test("o mesmo texto escreve-se de uma só maneira", () => {
  const p: Pedido = { numero: "n", pessoa: "ana", lista: "casos", caso: ID, vista: "a".repeat(64), loja: LOJA, valor_minor: null, moeda: null, resposta: "parar", verificado: false, valor_visto_minor: null, prova: null, documento: null, motivo: MOTIVO };
  const texto = textoDoPedido(p);
  assert.deepEqual({ ...lerPedido(texto) }, { v: 3, ...p });
  // A base lê o JSON por ela: uma chave repetida, a mais ou noutra ordem dava-lhe outra coisa.
  for (const outro of [` ${texto}`, texto.replace('"v":3', '"v":2'), texto.replace("}", ',"resposta":"recusar"}'), texto.replace("}", ',"a":1}'),
    texto.replace('"v":3,', "").replace("}", ',"v":3}'), texto.replace("falei", "\\u0066alei")]) assert.equal(lerPedido(outro), null, outro);
});

test("uma chave com contador não decide duas vezes com o mesmo, e a base em baixo não se disfarça", async () => {
  const a = ambiente();
  const decidir = async (contador: number) => {
    const texto = textoDoPedido({ numero: await a.porteiro.numero(), pessoa: "ana", lista: "retidos", caso: ID, vista: "a".repeat(64), loja: LOJA, valor_minor: null, moeda: null, resposta: "parar", verificado: false, valor_visto_minor: null, prova: null, documento: null, motivo: MOTIVO });
    return a.pedir("/decidir", { pedido: texto, ...responder(ANA, desafioDo(texto), { contador }) });
  };
  assert.deepEqual([(await decidir(4)).estado, (await decidir(4)).corpo, (await decidir(5)).estado], [200, { recusa: "contador" }, 200]);
  a.dar(Object.assign(new Error("x"), { code: "23505" }));
  assert.deepEqual((await decidir(6)).corpo, { desfecho: "assinatura_repetida" });
  a.dar(Object.assign(new Error("segredo"), { code: "57014" }));
  assert.deepEqual(await decidir(7), { estado: 503, corpo: {} });
  assert.equal(a.ditos.at(-1), "falhou:57014");
});

test("se o caso mudou enquanto a pessoa escrevia, mostra-se o que mudou e não se chega à chave", async () => {
  const linhas = { retidos: [RETIDO] };
  const a = ambiente(linhas);
  const cookie = await a.entrar(ANA);
  const ficha = (await a.ver(RECUSAR, cookie)).texto;
  const campos = { vista: valor(ficha, "vista"), lido: valor(ficha, "lido"), motivo: MOTIVO, verificado: "sim" };
  linhas.retidos = [{ ...RETIDO, numero: "ZZZ", vista: "b".repeat(64) }];
  const r = await (await a.enviar(RECUSAR, campos, cookie)).text();
  assert.match(r, /O caso mudou enquanto escrevia/);
  assert.match(r, /já não é assim[\s\S]*Q7M2K9TD[\s\S]*O que diz agora[\s\S]*ZZZ/);
  assert.doesNotMatch(r, /id="chave"|Como foi pago/);
  // O que vem do navegador não entra como código, nem parte a página.
  for (const lido of ['[["x","<script>alert(1)</script>"]]', "{", "[1]", '{"a":1}']) {
    const t = await a.enviar(RECUSAR, { ...campos, lido }, cookie);
    assert.equal(t.status, 200);
    assert.doesNotMatch(await t.text(), /<script/);
  }
  linhas.retidos = [];
  assert.equal((await a.enviar(RECUSAR, campos, cookie)).status, 404);
});

test("sem motivo ou sem as verificações volta-se ao formulário com o que já se escreveu", async () => {
  const a = ambiente();
  const cookie = await a.entrar(ANA);
  for (const [mais, erro] of [[{ motivo: "liguei ao 923 456 789" }, /sem números de telefone/], [{ motivo: " ab " }, /5 letras/], [{ verificado: "" }, /Faça primeiro as verificações/]] as const) {
    const r = await confirmar(a, cookie, mais);
    assert.match(r.texto, erro);
    assert.equal(r.pedido, "");
  }
  assert.match((await confirmar(a, cookie, { verificado: "", motivo: `"><script>x` })).texto, /value="&quot;&gt;&lt;script&gt;x"/);
  // Parar não espera por verificações, nem as dá por feitas.
  const parar = `/decidir/retidos/${ID}/parar`;
  assert.doesNotMatch((await a.ver(parar, cookie)).texto, /checkbox/);
  const r = await confirmar(a, cookie, { verificado: "" }, parar);
  assert.deepEqual([(JSON.parse(r.pedido) as Pedido).verificado, /disse que as fez/.test(r.texto)], [false, false]);
});

test("o que não se decide aqui, ou não é do perfil, não tem página", async () => {
  const a = ambiente({ retidos: [RETIDO], nomes: [{ ...RETIDO, produto: "Faca", regras: ["armas"] }] });
  const ana = await a.entrar(ANA), rui = await a.entrar(RUI);
  for (const c of [`/decidir/retidos/${ID}/visto`, `/decidir/retidos/${LOJA}/recusar`, `/decidir/mortos/${ID}/descartar`, `/decidir/retidos/${ID}/constructor`]) {
    assert.equal((await a.ver(c, ana)).estado, 404, c);
    assert.equal((await a.enviar(c, { motivo: MOTIVO }, ana)).status, 404, c);
  }
  assert.equal((await a.ver(RECUSAR, rui)).estado, 404);
  assert.equal((await a.ver(`/decidir/nomes/${ID}/recusar-nome`, rui)).estado, 200);
});

test("sem sessão, de outro sítio ou com um texto que não é nosso, não se entrega nada ao porteiro", async () => {
  const a = ambiente();
  const cookie = await a.entrar(ANA);
  const c = await confirmar(a, cookie);
  const tudo = { pedido: c.pedido, ...responder(ANA, c.desafio) };
  assert.equal((await a.enviar("/assinar", tudo, "")).status, 403);
  for (const origem of ["https://mau.test", "null"]) {
    assert.equal((await a.enviar("/assinar", tudo, cookie, origem)).status, 403);
    assert.match(await (await a.enviar(RECUSAR, { motivo: MOTIVO }, cookie, origem)).text(), /não veio desta página/);
  }
  assert.equal((await a.enviar("/assinar", { ...tudo, pedido: c.pedido.replace("recusar", "descartar") }, cookie)).status, 403);
  assert.deepEqual([a.ditos, a.chamadas], [[], []]);
  assert.equal((await a.enviar("/assinar", tudo, cookie)).status, 200, "nenhuma das recusas gastou a assinatura");
});

test("cada fim diz-se como foi: feito, por aplicar, nada mudou, recusado, ou sem resposta", async () => {
  const a = ambiente();
  const cookie = await a.entrar(ANA);
  const assinar = async (c: Chave = ANA) => {
    const p = await confirmar(a, cookie);
    const r = await a.enviar("/assinar", { pedido: p.pedido, ...responder(c, p.desafio) }, cookie);
    return [r.status, /<h1>([^<]+)</.exec(await r.text())?.[1]];
  };
  for (const [d, titulo] of [["loja_suspensa", "Feito"], ["loja_a_suspender", "Decidido, e ainda por aplicar"], ["caso_mudou", "Nada mudou"], ["assinatura_repetida", "Esta resposta já tinha sido entregue"], ["falta_outra_pessoa", "A sua aprovação ficou"], ["valor_diferente", "Nada mudou"], ["inventado", "Nada mudou"]] as const) {
    a.dar(d);
    assert.deepEqual(await assinar(), [200, titulo]);
  }
  assert.deepEqual(await assinar(RUI), [403, "Nada mudou"]);
  a.dar(new Error("segredo"));
  assert.deepEqual(await assinar(), [503, "Não sabemos se a resposta ficou"]);
  a.cortar(true);
  const r = await confirmar(a, cookie);
  assert.deepEqual([r.estado, /<h1>([^<]+)</.exec(r.texto)?.[1]], [503, "Agora não dá para responder aqui"]);
  assert.deepEqual(a.falhas, ["Error", "TypeError"]);
});

test("quem entrega duas vezes não lê que nada mudou", async () => {
  const a = ambiente();
  const cookie = await a.entrar(ANA);
  a.dar("loja_suspensa");
  const p = await confirmar(a, cookie);
  const tudo = { pedido: p.pedido, ...responder(ANA, p.desafio, { contador: 1000 }) };
  assert.equal((await a.enviar("/assinar", tudo, cookie)).status, 200);
  assert.match(await (await a.enviar("/assinar", tudo, cookie)).text(), /<h1>Desta vez não contou<[\s\S]*pode ter ficado/);
  a.passar(PRAZO_DO_NUMERO_MS + 1);
  assert.match(await (await a.enviar("/assinar", tudo, cookie)).text(), /<h1>Desta vez não contou<[\s\S]*demasiado tempo/);
});

test("sem porteiro a página só mostra, e diz o comando da consola para tudo", async () => {
  const entrada = new Entrada({ sitio: SITIO, pessoas: async () => lerPessoas(LISTA), escrever: async () => {} });
  const app = criarGestao({ ler: async () => [RETIDO], entrada });
  assert.ok(app.routes.every((r) => !/decidir|assinar/.test(r.path)));
  const d = /data-desafio="([^"]+)"/.exec(await (await app.request("/entrar")).text())?.[1] as string;
  const cookie = (await app.request("/entrar", { method: "POST", headers: { origin: ORIGEM }, body: new URLSearchParams(responder(ANA, d)).toString() })).headers.get("set-cookie")?.split(";")[0] as string;
  const texto = await (await app.request(`/caso/retidos/${ID}`, { headers: { cookie } })).text();
  assert.match(texto, new RegExp(`<code>recusar ${ID}</code>[\\s\\S]*<code>parar ${LOJA}</code>`), "parar leva o id da loja");
  assert.doesNotMatch(texto, /Responder assim/);
});

test("as respostas da página são as que a base aceita, com os máximos da consola", () => {
  const naBase = [...(/v_resposta, v_lista\) NOT IN \(([\s\S]*?)\) THEN/.exec(MIGRACAO)?.[1] ?? "").matchAll(/\('([a-z-]+)', '([a-z-]+)'\)/g)].map((m) => `${m[1]} ${m[2]}`);
  const DUAS = ["libertar retidos", "retomar paradas", "levantar-suspensao casos"];
  for (const d of DUAS) assert.ok(DE_DUAS.includes(`('${d.replace(" ", "', '")}')`), d);
  const DOS_REGISTOS = ["ver-documentos documentos", "aprovar-caso documentos", "recusar-caso documentos", "pedir-documento documentos"];
  for (const d of DOS_REGISTOS) assert.ok(DOS_DOCUMENTOS.includes(`('${d.replace(" ", "', '")}')`), d);
  const DOS_MESES = ["aprovar-mes mensalidades", "nao-encontrada mensalidades", "avisado mensalidades"];
  for (const d of DOS_MESES) assert.ok(DAS_MENSALIDADES.includes(`('${d.replace(" ", "', '")}')`), d);
  naBase.push(...DUAS, ...DOS_REGISTOS, ...DOS_MESES);
  const DA_KAM_676 = ["loja-entregou casos", "nao-entregou casos"];
  for (const d of DA_KAM_676) assert.ok(DA_ENTREGA.includes(`('${d.replace(" ", "', '")}')`), d);
  naBase.push(...DA_KAM_676);
  assert.deepEqual(Object.entries(DECIDE_SE_AQUI).flatMap(([r, { listas }]) => listas.map((l) => `${r} ${l}`)).sort(), naBase.sort());
  const semVerificar = /v_resposta NOT IN \(([^)]+)\) THEN/.exec(MIGRACAO)?.[1]?.match(/[a-z-]+/g);
  semVerificar?.push("ver-documentos", "avisado");
  assert.deepEqual(Object.entries(DECIDE_SE_AQUI).filter(([, r]) => "semVerificar" in r).map(([r]) => r).sort(), semVerificar?.sort());
  assert.match(CONSOLA, /maximo = 120 if ONDE_ESTA\.get\(accao_\) in \("nomes", "limitacoes", "por-nascer", "casos"\) else 100 if .* else 300/);
  for (const [r, { listas, maximo }] of Object.entries(DECIDE_SE_AQUI)) assert.equal(maximo, r !== "parar" && ["nomes", "limitacoes", "por-nascer", "casos"].includes(listas[0]) ? 120 : listas[0] === "documentos" ? 100 : 300, r);
  // Parar é de quem desconfia da conta ou de quem confirma; num registo por abrir não há o que parar.
  for (const e of Object.values(ESPECIES)) assert.ok(e.respostas.every((r) => r.comando !== "parar"));
});

test("cada desfecho da página existe na consola ou é dela, e diz o que mudou", () => {
  const bloco = /^DESFECHOS = \{\n([\s\S]*?)^\}/m.exec(CONSOLA)?.[1] ?? "";
  const daConsola = [...bloco.matchAll(/^ {4}"([a-z_]+)":/gm)].map((m) => m[1]);
  assert.deepEqual(Object.keys(DESFECHOS).filter((d) => !daConsola.includes(d)).sort(), ["assinatura_repetida", "caso_fora_da_lista", "valor_diferente"]);
  const feitos = /^FEITOS = \(\n([\s\S]*?)^\)/m.exec(CONSOLA)?.[1] ?? "";
  for (const [d, { como, texto }] of Object.entries(DESFECHOS)) {
    // A consola sai bem quando a primeira pessoa vê o dinheiro; a página diz-lhe que falta outra.
    assert.equal(como === "feito" || como === "a_aplicar" || d === "mensalidade_falta_outra", d !== "ja_suspensa" && feitos.includes(`"${d}"`), d);
    assert.match(texto, /\.$/);
  }
  assert.equal(desfechoDe("constructor").como, "nada");
});

test("o motivo segue as regras da consola", () => {
  const casos: [string, string, boolean][] = [
    ["recusar", "ab cd", true], ["recusar", "ábçd", false], ["recusar", "é".repeat(300), true], ["recusar", "é".repeat(301), false],
    ["visto", "é".repeat(120), true], ["visto", "é".repeat(121), false], ["recusar", "liguei ao 9 2 3-456.789", false], ["recusar", "dia 30/12/2026", true],
    ["recusar", "duas\nlinhas", false], ["recusar", "ao contr\u202eário", false], ["recusar", " com espaço", false], ["descartar", "motivo bom", false],
  ];
  for (const [r, m, serve] of casos) assert.equal(motivoServe(r, m), serve, JSON.stringify(m.slice(0, 30)));
});

test("o valor que a pessoa viu lê-se de uma só maneira, ou não se aceita", () => {
  for (const [escrito, minor] of [["24000", 2_400_000], ["24 000", 2_400_000], ["24.000,5 Kz", 2_400_050], [" 1\u00a0500,05 ", 150_005], ["0,01", 1], ["1.234.567", 123_456_700]] as const) {
    assert.equal(valorEscrito(escrito), minor, escrito);
  }
  // «24,000» e «24.5» são de outro país, e quem os escreve pode querer dizer duas coisas.
  for (const escrito of ["", "0", "-5", "24,000", "24.5", "1 50", "2400.00", "24 000,005", "1e5", "vinte", "9".repeat(20)]) assert.equal(valorEscrito(escrito), null, escrito);
});

const REGISTO: Linha = { id: ID, loja: LOJA, nome: "Loja Mares", segundos: 7200, tipo: "kyc", recurso: false, categoria: "moda", razoes: "marcas=ilegivel;score=40",
  duas_pessoas: false, espera_pelo_dono: false, aprovacoes: 0, aprovaram: null, decidiram: null, vista: "d".repeat(64),
  documentos: [{ id: "33333333-3333-4333-8333-333333333333", tipo: "bi", marcas: [], segundos: 60 }, { id: "44444444-4444-4444-8444-444444444444", tipo: "nif", marcas: [], segundos: 60 }] };
const VER = `/ver/documentos/${ID}`, PEDIR = `/decidir/documentos/${ID}/pedir-documento`;

test("os documentos abrem-se com a chave da pessoa, cada um com a sua chave, e vêem-se dentro da página", async () => {
  const pedidas: string[] = [];
  const a = ambiente({ documentos: [REGISTO] }, LISTA, async (k) => (pedidas.push(k), pedidas.length > 2 ? null : new Response("páginas")));
  const lia = await a.entrar(LIA);
  assert.match((await a.ver(`/caso/documentos/${ID}`, lia)).texto, new RegExp(`href="${VER}"`));
  const ficha = await a.ver(VER, lia);
  const pedido = valor(ficha.texto, "pedido"), desafio = /data-desafio="([^"]+)"/.exec(ficha.texto)?.[1] as string;
  assert.match(ficha.texto, /O que pede<[\s\S]*Ver os documentos[\s\S]*Fica escrito que foi você/);
  assert.deepEqual([(JSON.parse(pedido) as Pedido).resposta, desafio], ["ver-documentos", desafioDo(pedido)]);
  a.dar("documento_aberto");
  const assinado = responder(LIA, desafio);
  const r = await a.enviar("/assinar", { pedido, ...assinado }, lia);
  const texto = await r.text();
  assert.equal(r.headers.get("cache-control"), "no-store");
  assert.match(r.headers.get("content-security-policy") ?? "", /^default-src 'none';.* script-src 'nonce-[0-9a-f]{32}'; connect-src 'self';/);
  // A chave de cada um é o SHA-256 da assinatura e do id dele: a base faz a mesma conta (`test_uma_pessoa_ve_os_documentos_na_pagina.py`).
  const chaves = [...texto.matchAll(/data-chave="([^"]+)"/g)].map((m) => m[1] as string);
  assert.deepEqual(chaves, (REGISTO["documentos"] as Linha[]).map((d) => createHash("sha256").update(Buffer.from(assinado.assinatura, "base64url")).update(String(d["id"])).digest("base64url")));
  assert.doesNotMatch(texto, /download|<img|<a[^>]+href="(?:data|blob)/);
  assert.match(texto, new RegExp(`href="/decidir/documentos/${ID}/aprovar-caso\\?vista=${REGISTO["vista"]}" target="_blank"`));
  const script = /<script nonce="[0-9a-f]{32}">([\s\S]*)<\/script>/.exec(texto)?.[1] as string;
  assert.doesNotThrow(() => new Function(script));
  assert.match(script, /,600000\)[\s\S]*contextmenu[\s\S]*pagehide[\s\S]*apagar/);
  assert.match(texto, /@media print\{canvas\{display:none/);
  assert.match(texto, /Já ficou escrito que os viu/);

  const buscar = (corpo: unknown, cookie = lia, origin = ORIGEM) =>
    a.app.request(`${ORIGEM}/documento`, { method: "POST", headers: { origin, cookie, "content-type": "application/json" }, body: JSON.stringify(corpo) });
  const ana = await a.entrar(ANA);
  // Sem sessão, com outro perfil, de outro sítio, ou com o que não é uma chave, não se pede nada a ninguém.
  for (const [corpo, cookie, origem, estado] of [
    [{ chave: chaves[0] }, "", ORIGEM, 403], [{ chave: chaves[0] }, ana, ORIGEM, 403], [{ chave: chaves[0] }, lia, "https://mau.test", 403],
    [{ chave: "curta" }, lia, ORIGEM, 404], [{ chave: 1 }, lia, ORIGEM, 404], [null, lia, ORIGEM, 404], [{ chave: "x".repeat(2_000) }, lia, ORIGEM, 404],
  ] as const) assert.equal((await buscar(corpo, cookie, origem)).status, estado, JSON.stringify(corpo)?.slice(0, 40));
  assert.deepEqual(pedidas, []);
  const dado = await buscar({ chave: chaves[0] });
  assert.deepEqual([dado.status, await dado.text(), dado.headers.get("cache-control"), dado.headers.get("content-type"), dado.headers.get("content-disposition"),
    dado.headers.get("x-content-type-options"), dado.headers.get("cross-origin-resource-policy")],
    [200, "páginas", "no-store", "application/octet-stream", null, "nosniff", "same-origin"]);
  await buscar({ chave: chaves[1] });
  assert.equal((await buscar({ chave: chaves[1] })).status, 404, "gasta, ou fora do prazo");
  assert.deepEqual(pedidas, [chaves[0], chaves[1], chaves[1]]);
});

test("quem não é dos documentos não os vê nem os pede, e sem o porteiro ou sem por onde, diz-se a consola", async () => {
  const a = ambiente({ documentos: [REGISTO], retidos: [RETIDO] }, LISTA, async () => null);
  const ana = await a.entrar(ANA), lia = await a.entrar(LIA);
  for (const c of [`/caso/documentos/${ID}`, VER, PEDIR]) assert.equal((await a.ver(c, ana)).estado, 404, c);
  assert.equal((await a.ver(RECUSAR, lia)).estado, 404);
  // Nem assinando: o porteiro lê o perfil na lista dele.
  const texto = valor((await a.ver(VER, lia)).texto, "pedido").replace('"lia"', '"ana"');
  assert.deepEqual((await a.pedir("/decidir", { pedido: texto, ...responder(ANA, desafioDo(texto)) })).corpo, { recusa: "perfil" });
  assert.deepEqual(a.chamadas, []);
  const sem = ambiente({ documentos: [REGISTO] });
  const cookie = await sem.entrar(LIA);
  assert.match((await sem.ver(`/caso/documentos/${ID}`, cookie)).texto, /<code>abrir 33333333-/);
  assert.equal((await sem.ver(VER, cookie)).estado, 404);
  assert.ok(sem.app.routes.every((r) => !r.path.startsWith("/ver") && r.path !== "/documento"));
});

test("pedir outro documento diz qual, e assina-o; quem já decidiu não abre o recurso", async () => {
  const a = ambiente({ documentos: [REGISTO] }, LISTA, async () => null);
  const lia = await a.entrar(LIA);
  for (const documento of ["", "passaporte", "toString"]) assert.match((await confirmar(a, lia, { documento }, PEDIR)).texto, /Diga que documento se pede/);
  const c = await confirmar(a, lia, { documento: "banco", prova: "chamada" }, PEDIR);
  const p = JSON.parse(c.pedido) as Pedido;
  assert.deepEqual([p.resposta, p.documento, p.prova], ["pedir-documento", "banco", null]);
  assert.match(c.texto, /Documento que se pede<[\s\S]*Prova da conta bancária/);
  a.dar("registo_documento_pedido");
  assert.match(await (await a.enviar("/assinar", { pedido: c.pedido, ...responder(LIA, c.desafio) }, lia)).text(), /ainda por aplicar<[\s\S]*recebe o pedido por SMS/);
  for (const mais of [{ documento: null }, { documento: "passaporte" }, { resposta: "aprovar-caso" }]) assert.equal(lerPedido(textoDoPedido({ ...p, ...mais })), null);
  const dela = ambiente({ documentos: [{ ...REGISTO, recurso: true, decidiram: [revisorDe("lia")] }] }, LISTA, async () => null);
  const cookie = await dela.entrar(LIA);
  for (const onde of [VER, `/decidir/documentos/${ID}/aprovar-caso`]) assert.equal((await dela.ver(onde, cookie)).estado, 404, onde);
});

test("um documento chegado depois de se verem os outros não se aprova sem o ver, e dois do mesmo tipo distinguem-se", async () => {
  const linhas = { documentos: [REGISTO] };
  const a = ambiente(linhas, LISTA, async () => null);
  const lia = await a.entrar(LIA);
  const ficha = await a.ver(VER, lia), pedido = valor(ficha.texto, "pedido");
  const bi = (REGISTO["documentos"] as Linha[])[0] as Linha;
  const novo = { ...REGISTO, vista: "e".repeat(64), documentos: [{ ...bi, segundos: 900, marcas: ["ilegivel"] }, { ...bi, id: "55555555-5555-4555-8555-555555555555" }] };
  const aprovar = `/decidir/documentos/${ID}/aprovar-caso`;
  assert.match((await a.ver(`${aprovar}?vista=${REGISTO["vista"]}`, lia)).texto, /<form class="ficha"/);
  linhas.documentos = [novo];
  assert.match((await a.ver(`${aprovar}?vista=${REGISTO["vista"]}`, lia)).texto, /O caso mudou desde que pediu os documentos/);
  // Chegou enquanto a base abria os outros: nao se mostra metade.
  a.dar("documento_aberto");
  const tarde = await (await a.enviar("/assinar", { pedido, ...responder(LIA, desafioDo(pedido)) }, lia)).text();
  assert.match(tarde, /O caso mudou desde que pediu os documentos/);
  assert.doesNotMatch(tarde, /data-chave/);
  const outra = valor((await a.ver(VER, lia)).texto, "pedido");
  a.dar("documento_aberto");
  const texto = await (await a.enviar("/assinar", { pedido: outra, ...responder(LIA, desafioDo(outra)) }, lia)).text();
  assert.deepEqual([...texto.matchAll(/<h2>Bilhete de identidade<\/h2><p class="leve">([^<]+)</g)].map((m) => m[1]),
    ["há 15 minutos, anterior: o dono já mandou outro. Aviso: não se conseguiu ler", "há 1 minuto, o mais recente"]);
});

test("sem documentos não se manda vê-los, e uma avaria ao abrir não escreve no registo o que falhou", async () => {
  const a = ambiente({ documentos: [{ ...REGISTO, tipo: "categoria", documentos: null }] }, LISTA, async () => { throw new Error("segredo do documento"); });
  const lia = await a.entrar(LIA);
  const caso = (await a.ver(`/caso/documentos/${ID}`, lia)).texto;
  assert.match(caso, /não tem documentos para ver/);
  assert.match(caso, /Se não faltar mais nada no registo, o dono sabe-o/);
  const r = await a.app.request(`${ORIGEM}/documento`, { method: "POST", headers: { origin: ORIGEM, cookie: lia, "content-type": "application/json" }, body: JSON.stringify({ chave: "k".repeat(43) }) });
  assert.deepEqual([r.status, await r.json()], [503, {}]);
  assert.equal(a.falhas.length, 1);
  assert.doesNotMatch(a.falhas.join(), /segredo/);
  // Uma so aprovacao num risco normal nao espera por outra.
  const so = ambiente({ documentos: [{ ...REGISTO, aprovaram: [revisorDe("eva")] }] }, LISTA, async () => null);
  assert.doesNotMatch((await so.ver(`/caso/documentos/${ID}`, await so.entrar(LIA))).texto, /Já aprovou/);
});

test("o documento pede-se ao onboarding-web pela chave, e só uma resposta certa passa", async () => {
  const vistos: string[] = [];
  const servidor = createServer(async (q, r) => {
    let corpo = "";
    for await (const parte of q) corpo += parte;
    vistos.push(`${q.method} ${q.url} ${corpo}`);
    const k = (JSON.parse(corpo) as { chave: string }).chave;
    if (k === "foi") r.writeHead(302, { location: "/outro" }).end();
    else r.writeHead({ boa: 200, gasta: 404 }[k] ?? 503).end("x");
  });
  await new Promise<void>((ok) => servidor.listen(0, "127.0.0.1", ok));
  try {
    const abrir = documentosEm(`http://127.0.0.1:${(servidor.address() as AddressInfo).port}`);
    assert.equal(await (await abrir("boa"))?.text(), "x");
    assert.equal(await abrir("gasta"), null);
    await assert.rejects(abrir("ma"), /documento_por_abrir/);
    await assert.rejects(abrir("foi"));
    assert.equal(vistos[0], 'POST /api/documento-aberto {"chave":"boa"}');
  } finally {
    servidor.close();
  }
});

const LIBERTAR = `/decidir/retidos/${ID}/libertar`, RETOMAR = `/decidir/paradas/${ID}/retomar`;
const MES: Linha = { id: ID, loja: LOJA, nome: "Loja Mares", tipo: "mes", segundos: 7200, estado: "ativa", parada: false, valor_minor: 4_500_000, moeda: "AOA",
  inicio: "2027-01-01", fim: "2027-01-31", aprovou: null, declarou: { referencia: "FT-2027/001", segura: true, recusou: null }, avisos: [{ id: ID, passo: "pedido" }],
  idades: { parada: null, declarou: 60 }, vista: "d".repeat(64) };
const PARADA: Linha = { id: ID, loja: LOJA, nome: "Loja Mares", segundos: 7200, pessoa: null, parou: "eva (o telefone mudou de mãos)", aprovou: null, vista: "c".repeat(64) };
const APROVOU = { aprovou_em: "2027-01-02T08:00:00Z" };

test("libertar pede o valor que a pessoa viu, não lho diz, e leva-o assinado", async () => {
  const a = ambiente();
  const cookie = await a.entrar(ANA);
  const ficha = (await a.ver(LIBERTAR, cookie)).texto;
  assert.match(ficha, /name="valor" value="" required/);
  assert.doesNotMatch(ficha.replaceAll("24 000 Kz retido", ""), /24 000/);
  assert.doesNotMatch(ficha, /24 000 Kz/, "nem no título");
  for (const valor of ["", "muito"]) {
    const r = await confirmar(a, cookie, { valor }, LIBERTAR);
    assert.match(r.texto, /Escreva o valor que viu entrar/);
    assert.ok(r.texto.includes(`value="${MOTIVO}"`), "o que já escreveu fica");
    assert.equal(r.pedido, "");
  }
  assert.match((await confirmar(a, cookie, { valor: "18 000", motivo: "x" }, LIBERTAR)).texto, /name="valor" value="18 000"/, "o valor já escrito fica");
  const c = await confirmar(a, cookie, { valor: "18.000,50", prova: "chamada" }, LIBERTAR);
  const p = JSON.parse(c.pedido) as Pedido;
  assert.deepEqual([p.resposta, p.valor_visto_minor, p.valor_minor, p.prova], ["libertar", 1_800_050, 2_400_000, null]);
  assert.match(c.texto, /Valor do pedido<[\s\S]*24 000 Kz[\s\S]*Valor que viu entrar<[\s\S]*18 000,50 Kz[\s\S]*Precisa de duas pessoas/);
  a.dar("falta_outra_pessoa");
  assert.match(await (await a.enviar("/assinar", { pedido: c.pedido, ...responder(ANA, c.desafio) }, cookie)).text(), /<h1>A sua aprovação ficou<[\s\S]*falta outra pessoa/);
  a.dar(new Error("segredo"));
  const perdida = await confirmar(a, cookie, { valor: "24000" }, LIBERTAR);
  assert.match(await (await a.enviar("/assinar", { pedido: perdida.pedido, ...responder(ANA, perdida.desafio) }, cookie)).text(), /se disser que já aprovou, ou se já estiver decidido, ficou/);
  // Recusar é de uma só, e diz-se antes da chave.
  assert.match((await confirmar(a, cookie)).texto, /Decide uma pessoa\. Vale logo/);
});

test("um mês confirma-se com o valor que a pessoa viu, sem lho dizer, e por duas pessoas", async () => {
  const a = ambiente({ mensalidades: [MES] }), cookie = await a.entrar(ANA), de = (r: string) => `/decidir/mensalidades/${ID}/${r}`;
  const ficha = (await a.ver(de("aprovar-mes"), cookie)).texto;
  assert.match(ficha, /O valor que entrou na conta da KAMBÁ[\s\S]*name="valor" value="" required/);
  assert.doesNotMatch(ficha, /45 000/);
  assert.match((await confirmar(a, cookie, {}, de("aprovar-mes"))).texto, /Escreva o valor que viu entrar/);
  const c = await confirmar(a, cookie, { valor: "44 000" }, de("aprovar-mes"));
  const p = JSON.parse(c.pedido) as Pedido;
  assert.deepEqual([p.lista, p.resposta, p.valor_visto_minor, p.valor_minor], ["mensalidades", "aprovar-mes", 4_400_000, 4_500_000]);
  assert.match(c.texto, /Valor do mês<[\s\S]*45 000 Kz[\s\S]*Valor que viu entrar<[\s\S]*44 000 Kz[\s\S]*Precisa de duas pessoas/);
  a.dar("mensalidade_falta_outra");
  assert.match(await (await a.enviar("/assinar", { pedido: c.pedido, ...responder(ANA, c.desafio) }, cookie)).text(), /<h1>A sua aprovação ficou<[\s\S]*Falta outra pessoa/);
  a.dar(new Error("caiu"));
  const perdida = await confirmar(a, cookie, {}, de("nao-encontrada"));
  assert.match(await (await a.enviar("/assinar", { pedido: perdida.pedido, ...responder(ANA, perdida.desafio) }, cookie)).text(), /se disser que não encontraram o dinheiro, ficou/);
  // Avisar é dizer o que já se fez, e não pede para conferir nada.
  assert.doesNotMatch((await a.ver(de("avisado"), cookie)).texto, /name="verificado"|name="valor"/);
  const avisei = JSON.parse((await confirmar(a, cookie, { verificado: "" }, de("avisado"))).pedido) as Pedido;
  assert.deepEqual([avisei.resposta, avisei.verificado, avisei.valor_visto_minor], ["avisado", false, null]);
  // Quem só tem nomes não chega aqui.
  assert.equal((await a.ver(de("aprovar-mes"), await a.entrar(RUI))).estado, 404);
});

test("retomar pede uma das três provas, e assina-a", async () => {
  const a = ambiente({ paradas: [PARADA] });
  const cookie = await a.entrar(ANA);
  assert.match((await a.ver(RETOMAR, cookie)).texto, /<select name="prova" required>/);
  for (const prova of ["", "whatsapp", "toString"]) assert.match((await confirmar(a, cookie, { prova }, RETOMAR)).texto, /Diga como provou/);
  const c = await confirmar(a, cookie, { prova: "documento", valor: "5" }, RETOMAR);
  const p = JSON.parse(c.pedido) as Pedido;
  assert.deepEqual([p.resposta, p.prova, p.valor_visto_minor], ["retomar", "documento", null]);
  assert.match(c.texto, /Como provou o número<[\s\S]*papel da operadora/);
});

test("quem já aprovou espera pela outra, e a outra sabe quem e quando, sem a prova", async () => {
  const dela = { retidos: [{ ...RETIDO, ...APROVOU, aprovou: ["ana (vi 24 000 no BAI)"] }], paradas: [{ ...PARADA, ...APROVOU, aprovou: "ana (chamada, liguei ao irmão)" }] };
  const a = ambiente(dela);
  const ana = await a.entrar(ANA), eva = await a.entrar(EVA);
  assert.match((await a.ver("/", ana)).texto, /Nada à espera[\s\S]*já aprovou, falta outra pessoa/);
  assert.match((await a.ver("/", eva)).texto, /2 casos à espera/);
  for (const [lista, caminho] of [["retidos", LIBERTAR], ["paradas", RETOMAR]] as const) {
    assert.equal((await a.ver(caminho, ana)).estado, 404, "a mesma pessoa não aprova duas vezes");
    assert.doesNotMatch((await a.ver(`/caso/${lista}/${ID}`, ana)).texto, new RegExp(caminho));
    for (const onde of [`/caso/${lista}/${ID}`, caminho]) {
      const { estado, texto } = await a.ver(onde, eva);
      assert.equal(estado, 200);
      assert.match(texto, /ana, a 02\/01\/2027[^<]*09:00/);
      assert.match(texto, /ana já aprovou\. Se aprovar também, fecha a decisão/);
      assert.doesNotMatch(texto, /BAI|irmão/);
    }
  }
  assert.equal((await a.ver(RECUSAR, ana)).estado, 200, "quem aprovou pode mudar de ideias");
});

test("o que se decidiu fica à vista, com quem o decidiu, e já não se responde", async () => {
  const feito = { id: ID, loja: LOJA, nome: "Loja Mares", segundos: 60 };
  const a = ambiente({ retidos: [{ ...feito, como: "libertado", quem: ["ana", "eva"] }, { ...feito, id: LOJA, como: "recusado", quem: ["eva"] }], paradas: [{ ...feito, como: "retomada", quem: ["eva", "ana"] }] });
  const cookie = await a.entrar(ANA);
  assert.match((await a.ver("/", cookie)).texto, /Nada à espera[\s\S]*Pagamento libertado[\s\S]*já decidido[\s\S]*Pagamento recusado[\s\S]*Confirmações retomadas/);
  assert.match((await a.ver(`/caso/retidos/${ID}`, cookie)).texto, /ana e eva/);
  for (const c of [LIBERTAR, RECUSAR, RETOMAR, `/decidir/retidos/${ID}/parar`]) assert.equal((await a.ver(c, cookie)).estado, 404, c);
});

test("com uma parte já paga, o ecrã di-lo, e pede só a entrada que falta", async () => {
  const a = ambiente({ retidos: [{ ...RETIDO, parte_paga: true }] });
  const cookie = await a.entrar(ANA);
  assert.match((await a.ver(`/caso/retidos/${ID}`, cookie)).texto, /<h1>Pedido de 24 000 Kz, com uma parte já paga e outra retida<[\s\S]*a loja disse que recebeu a outra/);
  assert.match((await a.ver(LIBERTAR, cookie)).texto, /só a entrada que falta confirmar, e não a soma/);
  a.dar("valor_diferente");
  const c = await confirmar(a, cookie, { valor: "24000" }, LIBERTAR);
  const fim = await (await a.enviar("/assinar", { pedido: c.pedido, ...responder(ANA, c.desafio) }, cookie)).text();
  assert.match(fim, /conta só a entrada que falta confirmar/);
  assert.doesNotMatch(fim, /recuse/);
});
