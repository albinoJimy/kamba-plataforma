/** Encerrar a loja no painel (KAM-098): a página, o que o dono pede depois, e o caminho até ao lote. A base mede-se em `tests_bd`. */

import assert from "node:assert/strict";
import { test } from "node:test";
import vm from "node:vm";

import type { EstadoDoEmail } from "@kamba/core-ts/avisos";
import { ContadoresEmMemoria, Telefone } from "@kamba/core-ts/inscricao";
import { PortaSemAdaptadorError, type VistaDaSaida } from "@kamba/core-ts/offboarding";

import { createApp } from "../src/app.ts";
import { ClienteDoLote, LoteIndisponivelError } from "../src/guia_pelo_lote.ts";
import { CABECALHO_DO_LOTE, criarAppInterna } from "../src/lote/interno.ts";
import { certificadoPeloWeb, entregarCertificados, saidaDoLote } from "../src/lote/saida.ts";
import { CanalEmMemoria } from "../src/painel/canal.ts";
import { ComercioEmMemoria } from "../src/painel/comercio.ts";
import { GUIAO_DA_SAIDA, LIMITE_DA_SAIDA_POR_LOJA, paginaDaSaida } from "../src/painel/encerramento.ts";
import { moldura } from "../src/painel/pagina.ts";
import { rotasDoPainel } from "../src/painel/rotas.ts";
import { NOME_DO_COOKIE_DO_PAINEL, RevogacoesEmMemoria, cunharSessao, novaSessao } from "../src/painel/sessao.ts";
import { CAMINHO_DO_CERTIFICADO, SaidaRecusadaError, type Saida } from "../src/saida/contrato.ts";
import { rotasDoCertificado } from "../src/saida/rotas.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const OUTRO = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const DONO = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";
const SEGREDO = new Uint8Array(32).fill(7);
const CREDENCIAL = "credencial-de-ensaio-do-lote";
const INICIO = new Date("2026-12-24T09:00:00.000Z");
const COOKIE = `${NOME_DO_COOKIE_DO_PAINEL}=${cunharSessao(novaSessao(TENANT, DONO, INICIO), SEGREDO)}`;
const PROVADO: EstadoDoEmail = { estado: "provado", emailMascarado: "d•••@loja.example" };
const DOCUMENTO = { versao: "1.3.0", tabelas: [{ tabela: "platform.contacts", apagadas: 3 }] };
const ZIP = new Uint8Array([0x50, 0x4b, 3, 4]);

const VISTA: VistaDaSaida = {
  origem: "titular",
  d0: INICIO,
  canceladoAt: null,
  cancelavelAte: new Date("2026-12-31T09:00:00.000Z"),
  fases: [{ fase: "verificacao", estado: "concluida", prazoAt: INICIO }],
  porFechar: { encomendas: 0, reservas: 0, reembolsos: 0 },
  dados: { estado: "por_fazer", geradoAt: null, podeRefazer: false },
  certificado: false,
};

function fluxo(bytes: Uint8Array): ReadableStream<Uint8Array> {
  return new Blob([new Uint8Array(bytes)]).stream() as ReadableStream<Uint8Array>;
}

function montar({ ligada = true } = {}) {
  const ditos: unknown[][] = [];
  const estado = { vista: null as VistaDaSaida | null, email: PROVADO as EstadoDoEmail, erro: null as Error | null, zip: true, certificado: true };
  const fazer = async (nome: string, ...resto: unknown[]): Promise<void> => {
    ditos.push([nome, ...resto]);
    if (estado.erro !== null) throw estado.erro;
  };
  const saida: Saida = {
    estado: async (t) => (await fazer("estado", t), estado.vista),
    cancelar: (t) => fazer("cancelar", t),
    gerar: (t) => fazer("gerar", t),
    pacote: async (t) => (await fazer("pacote", t), estado.zip ? fluxo(ZIP) : null),
    certificado: async (t) => (await fazer("certificado", t), estado.certificado ? DOCUMENTO : null),
    entregue: (t, canal) => fazer("entregue", t, canal),
  };
  const contacto = { estado: async () => estado.email, mandar: async () => "enviado" as const };
  const app = rotasDoPainel({
    comercio: new ComercioEmMemoria(),
    ...(ligada ? { saida: { saida, contacto, contadores: new ContadoresEmMemoria(), credencial: async () => CREDENCIAL } } : {}),
    encerramento: {
      comProvas: async (uso) =>
        uso({
          emitirOtp: async (t: string) => (ditos.push(["sms", t]), { enviado: true, expiraEm: INICIO }),
          otpConfere: async (t: string, codigo: string) => (ditos.push(["otp", t]), codigo === "111111"),
        } as never),
      entregarLigacao: async () => {},
      abrir: async () => assert.fail("esta página não abre encerramentos aqui"),
    },
    canal: new CanalEmMemoria(),
    revogacoes: new RevogacoesEmMemoria(),
    casos: { porId: async (id) => (id === DONO ? { tenantId: TENANT, fase: "activo" } : null) },
    reentrada: {
      otp: {
        disponivel: true,
        // O código de entrar não serve aqui.
        enviar: async () => assert.fail("o SMS de entrar"),
        verificar: async () => assert.fail("o código de entrar"),
      },
      telefoneDoCaso: async () => new Telefone("+244 999 000 331", [SEGREDO, null]),
      casosPorTelefone: async () => [],
      anelDoPepper: [SEGREDO, null],
      contadores: new ContadoresEmMemoria(),
    },
    anelDaAssinatura: [SEGREDO, null],
    relogio: () => INICIO,
  });
  const pedir = (caminho: string, corpo?: unknown, cabecalhos: Record<string, string> = { cookie: COOKIE }) =>
    app.fetch(
      new Request(`http://127.0.0.1/painel/encerramento${caminho}`, {
        method: corpo === undefined ? "GET" : "POST",
        headers: corpo === undefined ? cabecalhos : { "content-type": "application/json", ...cabecalhos },
        ...(corpo === undefined ? {} : { body: JSON.stringify(corpo) }),
      }),
    );
  return { pedir, ditos, estado };
}

const GRAVACOES = ["/cancelar", "/gerar", "/codigo", "/dados", "/certificado"];

test("sem a flag, tudo dá 404 e o menu não a mostra; o menu pede também a do email", async () => {
  const { pedir, ditos } = montar({ ligada: false });
  assert.equal((await pedir("")).status, 404);
  assert.equal((await pedir("/certificado")).status, 404);
  for (const c of GRAVACOES) assert.equal((await pedir(c, {})).status, 404, c);
  assert.deepEqual(ditos, []);
  const nomes = ["KAMBA_SAIDA_DA_LOJA", "KAMBA_CODIGO_POR_EMAIL"] as const;
  const antes = nomes.map((n) => process.env[n]);
  const noMenu = (...v: (string | undefined)[]): boolean => {
    nomes.forEach((n, i) => (v[i] === undefined ? delete process.env[n] : (process.env[n] = v[i])));
    return moldura("n", "t", "").includes('href="/painel/encerramento"');
  };
  try {
    assert.equal(noMenu("ligada", "ligada"), true);
    assert.equal(noMenu("ligada", undefined), false);
    assert.equal(noMenu("1", "ligada"), false);
    assert.equal(noMenu(undefined, "ligada"), false);
  } finally {
    noMenu(...antes);
  }
});

test("sem sessão nada se pergunta nem se faz", async () => {
  const { pedir, ditos } = montar();
  assert.equal((await pedir("", undefined, {})).status, 401);
  assert.equal((await pedir("/certificado", undefined, {})).status, 401);
  for (const c of GRAVACOES) assert.equal((await pedir(c, {}, {})).status, 401, c);
  assert.deepEqual(ditos, []);
});

test("de outro sítio, ou sem JSON, não se cancela nem se pede nada", async () => {
  const { pedir, ditos } = montar();
  for (const c of GRAVACOES) {
    assert.equal((await pedir(c, {}, { cookie: COOKIE, "sec-fetch-site": "cross-site" })).status, 400, c);
    assert.equal((await pedir(c, {}, { cookie: COOKIE, "content-type": "text/plain" })).status, 400, c);
  }
  assert.deepEqual(ditos, []);
});

test("a página diz o que o encerramento faz, e sem email confirmado manda confirmá-lo", async () => {
  const { pedir, estado, ditos } = montar();
  const r = await pedir("");
  assert.equal(r.status, 200);
  const texto = await r.text();
  assert.match(texto, /sétimo dia: pode cancelar/);
  assert.match(texto, /id="provas"/);
  assert.match(texto, /d•••@loja\.example/);
  assert.deepEqual(ditos, [["estado", TENANT]]);
  for (const e of [{ estado: "nenhum" }, { estado: "por_provar", emailMascarado: "d•••@x.example" }, { estado: "do_anterior" }] as EstadoDoEmail[]) {
    estado.email = e;
    const sem = await (await pedir("")).text();
    assert.match(sem, /href="\/painel\/email">Pôr/, e.estado);
    assert.doesNotMatch(sem, /id="provas"/, e.estado);
  }
});

test("com o pedido aberto, a página mostra só o que ainda se pode fazer", () => {
  const pagina = (v: Partial<VistaDaSaida>): string => paginaDaSaida("n", { ...VISTA, ...v }, PROVADO).split("<script")[0] ?? "";
  const aberto = pagina({ porFechar: { encomendas: 2, reservas: 0, reembolsos: 1 } });
  assert.match(aberto, /id="cancelar"/);
  assert.match(aberto, /<li>2 encomendas por acabar<\/li><li>1 reembolsos por fazer<\/li>/);
  assert.doesNotMatch(aberto, /id="(provas|codigo|gerar)"/);
  const prontos = pagina({ cancelavelAte: null, dados: { estado: "prontos", geradoAt: INICIO, podeRefazer: true } });
  assert.doesNotMatch(prontos, /id="cancelar"/);
  assert.match(prontos, /id="codigo"[^]*id="dados" hidden[^]*id="gerar"/);
  assert.match(pagina({ dados: { estado: "a_refazer", geradoAt: INICIO, podeRefazer: false } }), /este continua a servir/);
  const fim = pagina({ cancelavelAte: null, dados: { estado: "fechados", geradoAt: null, podeRefazer: false }, certificado: true });
  assert.match(fim, /Já não se podem descarregar[^]*href="\/painel\/encerramento\/certificado"/);
  assert.doesNotMatch(fim, /<form id="(codigo|dados|gerar)"/);
  assert.match(pagina({ origem: "trust_safety", cancelavelAte: null }), /A KAMBÁ encerrou esta loja/);
  const cancelado = pagina({ canceladoAt: INICIO, cancelavelAte: null });
  assert.match(cancelado, /A loja continua aberta[^]*id="provas"/);
});

test("cancelar e pedir outro ficheiro vão com a loja da sessão; um «não» do lote é 409, e um lote em baixo é 503", async () => {
  for (const c of ["/cancelar", "/gerar"]) {
    const { pedir, ditos, estado } = montar();
    assert.equal((await pedir(c, { tenant_id: OUTRO })).status, 200);
    assert.deepEqual(ditos, [[c.slice(1), TENANT]]);
    estado.erro = new SaidaRecusadaError("não");
    const recusa = await pedir(c, {});
    assert.equal(recusa.status, 409);
    assert.deepEqual(await recusa.json(), { erro: "estado" });
    estado.erro = new LoteIndisponivelError("saida", "http_500");
    assert.equal((await pedir(c, {})).status, 503);
  }
});

test("os dados só saem com o código do SMS, e o código errado não chega ao lote", async () => {
  const { pedir, ditos, estado } = montar();
  assert.equal((await pedir("/codigo", {})).status, 200);
  assert.deepEqual(ditos.splice(0), [["sms", TENANT]]);
  for (const codigo of ["000000", undefined, ["111111"]]) assert.equal((await pedir("/dados", { codigo })).status, 422);
  assert.ok(!ditos.some(([n]) => n === "pacote"));
  const r = await pedir("/dados", { codigo: "111111" });
  assert.equal(r.status, 200);
  assert.equal(r.headers.get("content-disposition"), 'attachment; filename="dados-da-loja.zip"');
  assert.equal(r.headers.get("cache-control"), "no-store");
  assert.deepEqual(new Uint8Array(await r.arrayBuffer()), ZIP);
  assert.deepEqual(ditos.at(-1), ["pacote", TENANT]);
  estado.zip = false;
  assert.equal((await pedir("/dados", { codigo: "111111" })).status, 404);
});

test("cada coisa tem um limite por loja, e uma não gasta o da outra", async () => {
  const { pedir } = montar();
  for (let i = 0; i < LIMITE_DA_SAIDA_POR_LOJA; i++) assert.equal((await pedir("/codigo", {})).status, 200);
  assert.equal((await pedir("/codigo", {})).status, 429);
  assert.equal((await pedir("/cancelar", {})).status, 200);
});

test("descarregar o certificado não conta como entrega: conta a página dizer que o tem", async () => {
  const { pedir, ditos, estado } = montar();
  const r = await pedir("/certificado");
  assert.deepEqual(await r.json(), DOCUMENTO);
  assert.match(r.headers.get("content-disposition") ?? "", /certificado-kamba\.json/);
  assert.deepEqual(ditos.splice(0), [["certificado", TENANT]]);
  assert.equal((await pedir("/certificado", {})).status, 200);
  assert.deepEqual(ditos.splice(0), [["entregue", TENANT, "painel"]]);
  estado.certificado = false;
  assert.equal((await pedir("/certificado")).status, 404);
  assert.deepEqual(ditos, [["certificado", TENANT]]);
});

/** Corre o guião com os elementos que a página tem, e devolve o que se passou. */
function correrGuiao(html: string, hash: string, responder: (c: string, corpo: unknown) => Promise<Response>) {
  const elementos = new Map<string, Record<string, unknown> & { hidden: boolean; saida: { textContent: string }; submeter?: () => Promise<void> }>();
  for (const m of html.split("<script")[0]?.matchAll(/<(?:form|p|a|span) id="([^"]+)"( hidden)?/g) ?? []) {
    const saida = { textContent: "" };
    const e = {
      hidden: m[2] !== undefined,
      saida,
      elements: { codigo: { value: " 111111 " } },
      textContent: "",
      getAttribute: () => "/painel/encerramento/certificado",
      querySelector: (q: string) => (q === ".saida" ? saida : { disabled: false }),
      addEventListener: (_: string, f: (ev: unknown) => Promise<void>) => Object.assign(e, { submeter: () => f({ preventDefault() {} }) }),
    };
    elementos.set(m[1] as string, e as never);
  }
  const pedidos: [string, unknown][] = [];
  const visto = { recarregou: 0, limpou: 0, descarregou: [] as string[] };
  vm.runInNewContext(GUIAO_DA_SAIDA, {
    document: {
      getElementById: (id: string) => elementos.get(id) ?? null,
      createElement: () => ({ click(this: { download: string }) { visto.descarregou.push(this.download); } }),
    },
    location: { hash, pathname: "/painel/encerramento", reload: () => void visto.recarregou++ },
    history: { replaceState: () => void visto.limpou++ },
    window: { confirm: () => true },
    URL: { createObjectURL: () => "blob:x" },
    fetch: async (c: string, i: { body?: string }) => {
      const corpo: unknown = i.body === undefined ? null : JSON.parse(i.body);
      pedidos.push([c, corpo]);
      return responder(c, corpo);
    },
  });
  return { elementos, pedidos, visto };
}

test("o guião: a chave do endereço sai da barra, vai com o código, e sem ela não há como encerrar", async () => {
  const html = paginaDaSaida("n", null, PROVADO);
  const sem = correrGuiao(html, "", async () => new Response("{}"));
  assert.equal(sem.elementos.get("abrir")?.hidden, true);
  assert.equal(sem.visto.limpou, 0);
  const chave = "A".repeat(43);
  const com = correrGuiao(html, `#${chave}`, async () => new Response("{}"));
  assert.equal(com.elementos.get("abrir")?.hidden, false);
  assert.equal(com.elementos.get("sem-endereco")?.hidden, true);
  assert.equal(com.visto.limpou, 1);
  await com.elementos.get("abrir")?.submeter?.();
  assert.deepEqual(com.pedidos, [["/painel/encerramento", { otp: "111111", token: chave }]]);
  assert.equal(com.visto.recarregou, 1);
  const errado = correrGuiao(html, `#${chave}`, async () => new Response('{"erro":"confirmacao"}', { status: 401 }));
  await errado.elementos.get("abrir")?.submeter?.();
  assert.match(errado.elementos.get("abrir")?.saida.textContent ?? "", /não servem/);
  assert.equal(errado.visto.recarregou, 0);
});

test("o guião: os dados descarregam-se com o código, e o que falha diz-se", async () => {
  const html = paginaDaSaida("n", { ...VISTA, dados: { estado: "prontos", geradoAt: INICIO, podeRefazer: true } }, PROVADO);
  const g = correrGuiao(html, "", async () => new Response(ZIP));
  await g.elementos.get("codigo")?.submeter?.();
  assert.equal(g.elementos.get("dados")?.hidden, false);
  await g.elementos.get("dados")?.submeter?.();
  assert.deepEqual(g.pedidos.at(-1), ["/painel/encerramento/dados", { codigo: "111111" }]);
  assert.deepEqual(g.visto.descarregou, ["dados-da-loja.zip"]);
  await g.elementos.get("cancelar")?.submeter?.();
  await g.elementos.get("gerar")?.submeter?.();
  assert.equal(g.visto.recarregou, 2);
});

test("o guião: um SMS que não saiu diz-se, e o certificado só se dá por entregue depois de estar no aparelho", async () => {
  for (const [sms, diz] of [[true, /um email e um SMS/], [false, /O SMS não saiu/]] as const) {
    const g = correrGuiao(paginaDaSaida("n", null, PROVADO), "", async () => new Response(JSON.stringify({ pedidas: true, sms })));
    await g.elementos.get("provas")?.submeter?.();
    assert.match(g.elementos.get("provas")?.saida.textContent ?? "", diz);
  }
  const html = paginaDaSaida("n", { ...VISTA, certificado: true }, PROVADO);
  const caminho = "/painel/encerramento/certificado";
  const bem = correrGuiao(html, "", async () => new Response("{}"));
  await bem.elementos.get("certificado")?.submeter?.();
  assert.deepEqual(bem.visto.descarregou, ["certificado-kamba.json"]);
  assert.deepEqual(bem.pedidos, [[caminho, null], [caminho, {}]]);
  const mal = correrGuiao(html, "", async () => new Response("{}", { status: 503 }));
  await mal.elementos.get("certificado")?.submeter?.();
  assert.deepEqual(mal.pedidos, [[caminho, null]]);
});

// ------------------------------------------------------------ do painel ao lote

function porHttp(saida: Saida | undefined, credencial = CREDENCIAL) {
  const nada = {} as never;
  const app = criarAppInterna({ lista: nada, gates: nada, revisao: nada, credencial: CREDENCIAL, ...(saida === undefined ? {} : { saida }) });
  const cliente = new ClienteDoLote({
    base: "http://lote.invalid",
    credencial: async () => credencial,
    buscar: (async (url: string, init: RequestInit) => app.fetch(new Request(url, init))) as typeof fetch,
  });
  return { app, saida: cliente.saida };
}

test("o painel e o lote entendem-se: as datas, o fluxo, o «não» e o que falta", async () => {
  const ditos: unknown[] = [];
  let vista: VistaDaSaida | null = { ...VISTA, canceladoAt: INICIO, dados: { estado: "prontos", geradoAt: INICIO, podeRefazer: false } };
  const { saida } = porHttp({
    estado: async () => vista,
    cancelar: async () => {
      throw new SaidaRecusadaError("tarde");
    },
    gerar: async (t) => void ditos.push(["gerar", t]),
    pacote: async (t) => (t === TENANT ? fluxo(ZIP) : null),
    certificado: async (t) => (t === TENANT ? DOCUMENTO : null),
    entregue: async (t, canal) => void ditos.push(["entregue", t, canal]),
  });
  assert.deepEqual(await saida.estado(TENANT), vista);
  vista = null;
  assert.equal(await saida.estado(TENANT), null);
  await assert.rejects(saida.cancelar(TENANT), SaidaRecusadaError);
  await saida.gerar(TENANT);
  await saida.entregue(TENANT, "painel");
  assert.deepEqual(ditos, [["gerar", TENANT], ["entregue", TENANT, "painel"]]);
  assert.deepEqual(new Uint8Array(await new Response(await saida.pacote(TENANT)).arrayBuffer()), ZIP);
  assert.equal(await saida.pacote(OUTRO), null);
  assert.deepEqual(await saida.certificado(TENANT), DOCUMENTO);
  assert.equal(await saida.certificado(OUTRO), null);
  await assert.rejects(saida.estado("nao-e-uuid"), /http_400/);
  await assert.rejects(saida.entregue(TENANT, "pombo" as never), /http_400/);
});

test("sem a credencial é 401 em todas, e sem a saída montada é 503", async () => {
  const errada = porHttp({} as Saida, "outra").saida;
  const falta = porHttp(undefined).saida;
  for (const [saida, estado] of [[errada, 401], [falta, 503]] as const) {
    for (const pedido of [saida.estado(TENANT), saida.cancelar(TENANT), saida.gerar(TENANT), saida.pacote(TENANT), saida.certificado(TENANT), saida.entregue(TENANT, "painel")]) {
      await assert.rejects(pedido, new RegExp(`http_${estado}`));
    }
  }
});

/** Um lote de mentira, que só sabe devolver as linhas que lhe dão. */
function loteFalso(porEntregar: { tenant_id: string; documento: unknown }[]) {
  const consultas: string[] = [];
  const soltas: (Error | undefined)[] = [];
  const linhas = [
    { fase: "certificado", estado: "em_curso", prazo_at: INICIO, resultado: { documento: DOCUMENTO } },
  ];
  return {
    consultas,
    soltas,
    lote: {
      connect: async () => ({
        query: async (sql: string) => {
          consultas.push(sql);
          if (sql.includes("tentado_at")) return { rows: porEntregar };
          return { rows: /SELECT[^]*FROM platform\.offboarding_run/.test(sql) ? linhas : [], rowCount: 1 };
        },
        release: (e?: Error) => void soltas.push(e),
      }),
    },
  };
}

test("sem a porta da Meta o lote responde 503, e sem pedido nenhum recusa cancelar", async () => {
  const semPorta = async (): Promise<never> => {
    throw new PortaSemAdaptadorError("meta");
  };
  const f = loteFalso([]);
  const saida = saidaDoLote({ lote: { connect: () => semPorta() }, app: f.lote, canal: {} as never, armazenamento: () => assert.fail("não se lê o armazenamento") });
  await assert.rejects(porHttp(saida).saida.cancelar(TENANT), /http_503/);
  // Sem pedido nenhum, cancelar é uma recusa, e a ligação que ficou a meio não volta ao conjunto.
  const vazia = saidaDoLote({
    lote: { connect: async () => ({ query: async () => ({ rows: [], rowCount: 0 }), release: (e?: Error) => void f.soltas.push(e) }) },
    app: f.lote,
    canal: {} as never,
    armazenamento: () => assert.fail("não se lê o armazenamento"),
  });
  await assert.rejects(porHttp(vazia).saida.cancelar(TENANT), SaidaRecusadaError);
  assert.ok(f.soltas[0] instanceof Error);
});

test("a volta dos certificados: o que falha não segura os outros, e só se escreve a entrega do que saiu", async () => {
  const lojas = [1, 2, 3].map((n) => `${n}aaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa`);
  const f = loteFalso(lojas.map((t) => ({ tenant_id: t, documento: DOCUMENTO })));
  const linhas: Record<string, unknown>[] = [];
  const log = { info: (l: object) => void linhas.push({ ...l }), warn: (l: object) => void linhas.push({ ...l }) };
  const mandados: string[] = [];
  await entregarCertificados({
    lote: f.lote,
    app: f.lote,
    log: log as never,
    relogio: () => INICIO,
    mandar: async (t) => {
      mandados.push(t);
      if (t === lojas[0]) throw new Error("em baixo");
      return t === lojas[1] ? "sem_email" : "enviado";
    },
  });
  assert.deepEqual(mandados, lojas);
  assert.deepEqual(linhas.map((l) => [l["outcome"], l["error_code"]]), [
    ["certificado_por_entregar", "Error"],
    ["certificado_por_entregar", "sem_email"],
    ["certificado_entregue", undefined],
  ]);
  assert.equal(f.consultas.filter((s) => /UPDATE platform\.offboarding_run/.test(s) && !s.includes("tentado_at")).length, 1);
});

test("a rota do certificado: só com a credencial do lote, e o email leva o documento em anexo", async () => {
  const mandadas: { t: string; assunto: string; anexo: unknown }[] = [];
  let como: "enviado" | "sem_email" | Error = "enviado";
  const contacto = {
    estado: async () => PROVADO,
    mandar: async (t: string, m: { assunto: string; anexo?: { corpo: string } }) => {
      if (como instanceof Error) throw como;
      if (como === "enviado") mandadas.push({ t, assunto: m.assunto, anexo: JSON.parse(m.anexo?.corpo ?? "null") });
      return como;
    },
  };
  const app = rotasDoCertificado({ contacto: contacto as never, credencial: async () => CREDENCIAL });
  const buscar = (async (url: string, init: RequestInit) => app.fetch(new Request(url, init))) as typeof fetch;
  const mandar = certificadoPeloWeb({ base: "http://web.invalid", credencial: CREDENCIAL, buscar });
  assert.equal(await mandar(TENANT, DOCUMENTO), "enviado");
  assert.deepEqual(mandadas, [{ t: TENANT, assunto: "A sua loja na KAMBÁ foi encerrada", anexo: DOCUMENTO }]);
  como = "sem_email";
  assert.equal(await mandar(TENANT, DOCUMENTO), "sem_email");
  como = new Error("caixa em baixo");
  await assert.rejects(mandar(TENANT, DOCUMENTO), /http_503/);
  await assert.rejects(mandar("nao-e-uuid", DOCUMENTO), /http_400/);
  await assert.rejects(certificadoPeloWeb({ base: "http://web.invalid", credencial: "outra", buscar })(TENANT, DOCUMENTO), /http_401/);
  assert.equal(mandadas.length, 1);
  // Sem a flag, a rota não existe no servidor das páginas.
  const semFlag = await createApp().request(CAMINHO_DO_CERTIFICADO, { method: "POST", headers: { [CABECALHO_DO_LOTE]: CREDENCIAL } });
  assert.equal(semFlag.status, 404);
});
