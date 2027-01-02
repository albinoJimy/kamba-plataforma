/**
 * Os documentos da loja nova, do lado público (KAM-531): quem entra, o que se recusa antes de chegar ao lote,
 * a flag, a configuração, e a categoria decidida pela lista. O caminho inteiro, com os processos e a base,
 * mede-se em `db/tests_integracao/test_documentos_da_loja.py`.
 */

import assert from "node:assert/strict";
import { Buffer } from "node:buffer";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";

import { RegistoRecusado, cunharReferencia, lerReferencia, type Registo } from "@kamba/core-ts/inscricao";
import { politicaCorrente } from "@kamba/core-ts/screening";

import { createApp } from "../src/app.ts";
import { ClienteDosDocumentos, DocumentosIndisponiveisError } from "../src/documentos/cliente.ts";
import { DOMINIO_DO_BILHETE_DA_VOLTA, cunharBilhete } from "../src/painel/sessao.ts";
import { paginaDeVolta, paginaDoDocumento, paginaDosDocumentos } from "../src/documentos/pagina.ts";
import { ENVIOS_AO_MESMO_TEMPO, ENVIOS_POR_HORA, rotasDosDocumentosDoDono, type OpcoesDosDocumentosDoDono } from "../src/documentos/rotas.ts";
import { soTermosPermitidos } from "../src/lote/documentos/categoria.ts";
import { DocumentosPorConfigurarError, VARIAVEIS_DOS_DOCUMENTOS as V, entregaFechada, lerDocumentos } from "../src/lote/documentos/configuracao.ts";
import { estadoDoRegisto, type EstadoDoRegisto, type LeituraDoRegisto } from "../src/lote/documentos/estado.ts";
import { portasDosDocumentos } from "../src/lote/documentos/montagem.ts";
import { registoDeEnsaio } from "./apoio/sessao_do_registo.ts";

const CHAVE = Buffer.alloc(32, 7);
const REGISTO = "0b8e7a52-6a0f-4a86-9f7c-3f1d2c4b5a69";
const COOKIE = { cookie: `kamba_onboarding=${cunharReferencia("sessao", REGISTO, CHAVE)}` };
const ESTADO: EstadoDoRegisto = {
  etapa: "documentos",
  documentos: { nif: "em_falta", alvara: "em_falta", bi: "em_falta", banco: "em_falta" },
  tentativas: {},
  motivo: null,
  podeRecorrer: false,
  recurso: null,
};

function montar(o: { enviar?: OpcoesDosDocumentosDoDono["cliente"]["enviar"]; notas?: number; telefone?: unknown; prazo?: number; base?: "fora"; sms?: "fora"; concluir?: boolean; semCodigos?: boolean; ligar?: boolean; registo?: Registo } = {}) {
  const visto: string[] = [];
  const sms: unknown[][] = [];
  const app = rotasDosDocumentosDoDono({
    cliente: {
      estado: async (id) => (visto.push(`estado:${id}`), ESTADO),
      enviar: o.enviar ?? (async (id, tipo, b) => (visto.push(`enviar:${id}:${tipo}:${b.length}`), { aceite: true, legivel: true, estado: ESTADO })),
      recorrer: async (id) => (visto.push(`recorrer:${id}`), true),
      abrir: async (chave) => (visto.push(`abrir:${chave}`), chave.startsWith("A") ? new Response("xyz") : null),
    },
    anelDaAssinatura: [CHAVE, null],
    ...(o.prazo === undefined ? {} : { prazoDoFicheiroMs: o.prazo }),
    contadores: { anotar: async () => o.notas ?? 1 },
    aviso: {
      registo: { telefoneDoCaso: async () => (o.telefone === undefined ? { revelar: () => "+244000000001" } : o.telefone) as never },
      sms: { send: async (...x: unknown[]) => { if (o.sms === "fora") throw new Error("PROVIDER_DOWN"); sms.push(x); } } as never,
      pepperDoDestino: Buffer.alloc(32, 9),
      credencial: async () => "a-credencial-do-lote",
      enviado: async (id, onboardingId) => {
        visto.push(`enviado:${id}:${onboardingId}`);
        if (o.base === "fora") throw new Error("a base não responde");
      },
    },
  }, {
    registo: {
      casoDaSessao: (cookie) => (o.registo ?? registoDeEnsaio([CHAVE, null])).casoDaSessao(cookie),
      desafioPara: async () => ({ desafio: "d.1", dificuldade: 4 }) as never,
      voltar: async (p) => {
        visto.push(`voltar:${String(p.nif)}`);
        if (p.nif === "mau") throw new RegistoRecusado("campo", "nif_forma");
        return { onboardingId: REGISTO, envio: Promise.reject(new Error("sem SMS")) };
      },
      podeConferirVolta: async () => o.notas === undefined,
      concluirOtp: async (id) => (visto.push(`concluir:${id}`), o.concluir ?? true),
    },
    otp: { disponivel: !o.semCodigos, verificar: async (_id, codigo) => (codigo === "123456" ? "acertou" : codigo === "000000" ? "sem_desafio" : "errou") as never },
    ligar: o.ligar ?? true,
    painel: true,
    contratos: true,
  });
  return { app, visto, sms };
}

const daVolta = (): string => cunharBilhete(REGISTO, CHAVE, new Date(), DOMINIO_DO_BILHETE_DA_VOLTA);

/** A sessão de outro registo. */
const outro = (n: number): Record<string, string> => ({
  cookie: `kamba_onboarding=${cunharReferencia("sessao", REGISTO.replace(/.$/, String(n)), CHAVE)}`,
});

const envio = (corpo: string | Uint8Array<ArrayBuffer> | ReadableStream, cabecalhos: Record<string, string> = {}): RequestInit => ({
  method: "POST", body: corpo, headers: { ...COOKIE, "content-type": "application/octet-stream", "content-length": String((corpo as string).length ?? 9), ...cabecalhos }, duplex: "half",
});

describe("KAM-531: quem entra", () => {
  it("sem a sessão, ou com ela mexida, nada chega ao lote", async () => {
    const { app, visto } = montar();
    for (const headers of [{}, { cookie: `${COOKIE.cookie}x` }, { cookie: `kamba_onboarding=${cunharReferencia("ticket", REGISTO, CHAVE)}` }]) {
      for (const [metodo, caminho] of [
        ["GET", "/entrar/documentos"], ["GET", "/api/documentos"], ["POST", "/api/documentos/bi"], ["POST", "/api/recurso-do-registo"],
      ] as const) {
        assert.equal((await app.request(caminho, { method: metodo, headers })).status, 403, caminho);
      }
    }
    assert.deepEqual(visto, []);
  });

  it("o registo é o da sessão, e não o que o pedido diga", async () => {
    const { app, visto } = montar();
    await app.request(`/api/documentos?onboarding_id=${"1".repeat(36)}`, { headers: { ...COOKIE, "x-kamba-registo": "outro" } });
    await app.request("/api/documentos/bi", envio("abc", { "x-kamba-registo": "outro" }));
    assert.deepEqual(visto, [`estado:${REGISTO}`, `enviar:${REGISTO}:bi:3`]);
  });

  it("um formulário de outra página não envia nem recorre", async () => {
    const { app, visto } = montar();
    assert.equal((await app.request("/api/documentos/bi", envio("abc", { "content-type": "text/plain" }))).status, 415);
    assert.equal(
      (await app.request("/api/recurso-do-registo", { method: "POST", headers: { ...COOKIE, "content-type": "text/plain" }, body: "{}" })).status,
      415,
    );
    assert.deepEqual(visto, []);
  });
});

describe("KAM-531: o que se recusa aqui", () => {
  it("tipo desconhecido, ficheiro acima do limite, e tentativas a mais", async () => {
    const { app, visto } = montar();
    assert.equal((await app.request("/api/documentos/passaporte", envio("abc"))).status, 404);
    const grande = await app.request("/api/documentos/bi", envio(new Uint8Array(8 * 1024 * 1024 + 1)));
    assert.deepEqual(await grande.json(), { aceite: false, motivo: "tamanho" });
    const farto = montar({ notas: ENVIOS_POR_HORA + 1 });
    assert.deepEqual(await (await farto.app.request("/api/documentos/bi", envio("abc"))).json(), { aceite: false, motivo: "limite" });
    assert.deepEqual([...visto, ...farto.visto], []);
  });

  it("acima dos que cabem em memória diz ocupado, e depois volta a aceitar", async () => {
    let soltar = (): void => {};
    const presos = new Promise<void>((r) => (soltar = r));
    const { app } = montar({ enviar: async () => (await presos, { aceite: true, legivel: true, estado: ESTADO }) });
    const aCaminho = Array.from({ length: ENVIOS_AO_MESMO_TEMPO }, (_, n) => app.request("/api/documentos/bi", envio("abc", outro(n))));
    await new Promise((r) => setTimeout(r, 20));
    assert.deepEqual(await (await app.request("/api/documentos/bi", envio("abc"))).json(), { aceite: false, motivo: "ocupado" });
    soltar();
    for (const r of await Promise.all(aCaminho)) assert.equal(((await r.json()) as { aceite: boolean }).aceite, true);
    assert.equal(((await (await app.request("/api/documentos/bi", envio("abc"))).json()) as { aceite: boolean }).aceite, true);
  });

  it("sem o tamanho dito não se lê nada", async () => {
    const { app, visto } = montar();
    const semTamanho = envio("abc");
    delete (semTamanho.headers as Record<string, string>)["content-length"];
    assert.equal((await app.request("/api/documentos/bi", semTamanho)).status, 411);
    assert.deepEqual(visto, []);
  });

  it("um dono só ocupa um lugar, e um ficheiro que não chega ao fim larga-o", async () => {
    const { app, visto } = montar({ prazo: 60 });
    const parado = (): ReadableStream => new ReadableStream({ start: (c) => c.enqueue(new Uint8Array(3)) });
    const presos = Array.from({ length: ENVIOS_AO_MESMO_TEMPO }, () => app.request("/api/documentos/bi", envio(parado())));
    await new Promise((r) => setTimeout(r, 10));
    const deOutro = await app.request("/api/documentos/bi", envio("abc", outro(1)));
    assert.equal(((await deOutro.json()) as { aceite: boolean }).aceite, true, "o outro dono entra");
    const motivos = await Promise.all(presos.map(async (r) => ((await (await r).json()) as { motivo: string }).motivo));
    assert.deepEqual(motivos.sort(), ["demora", "ocupado", "ocupado", "ocupado"]);
    assert.equal(visto.length, 1, "o que não chegou inteiro não vai ao lote");
    assert.equal(((await (await app.request("/api/documentos/bi", envio("abc"))).json()) as { aceite: boolean }).aceite, true);
  });

  it("uma resposta que não chega a tempo não diz que o ficheiro ficou de fora", async () => {
    const lento = new ClienteDosDocumentos({
      base: "http://lote", credencial: async () => "x", buscar: async () => { throw new DOMException("tarde", "TimeoutError"); },
    });
    assert.deepEqual(await lento.enviar(REGISTO, "bi", new Uint8Array(1)), { aceite: false, motivo: "demora" });
    await assert.rejects(lento.estado(REGISTO), DocumentosIndisponiveisError);
  });

  it("o registo recusado de um NIF: só um identificador, ou nada", async () => {
    const com = (registo: unknown) => new ClienteDosDocumentos({ base: "http://lote", credencial: async () => "x", buscar: async () => Response.json({ registo }) });
    assert.equal(await com(REGISTO).recusado(["a"]), REGISTO);
    assert.equal(await com(null).recusado(["a"]), null);
    for (const mau of [undefined, 7, "RITA"]) await assert.rejects(com(mau).recusado(["a"]), DocumentosIndisponiveisError);
  });

  it("o lote em baixo é um 503, e uma resposta fora do contrato também", async () => {
    const caido = montar({ enviar: async () => { throw new DocumentosIndisponiveisError("rede"); } });
    assert.equal((await caido.app.request("/api/documentos/bi", envio("abc"))).status, 503);
    const responder = (corpo: unknown, status = 200) =>
      new ClienteDosDocumentos({ base: "http://lote", credencial: async () => "x", buscar: async () => Response.json(corpo, { status }) });
    for (const corpo of [null, {}, { ...ESTADO, etapa: "outra" }, { ...ESTADO, motivo: "o nome do dono" }, { ...ESTADO, documentos: { nif: "recebido" } }, { ...ESTADO, tentativas: { nif: "duas" } }, { ...ESTADO, tentativas: { nif: -1 } }]) {
      await assert.rejects(responder(corpo).estado(REGISTO), DocumentosIndisponiveisError);
    }
    await assert.rejects(responder(ESTADO, 503).estado(REGISTO), DocumentosIndisponiveisError);
    await assert.rejects(responder({ aceite: false, motivo: "RITA" }).enviar(REGISTO, "bi", new Uint8Array(1)), DocumentosIndisponiveisError);
    assert.deepEqual(await responder({ ...ESTADO, nome: "RITA" }).estado(REGISTO), ESTADO);
  });
});

describe("KAM-531: a pessoa que abre um documento e o aviso ao dono", () => {
  it("com o fornecedor em baixo não responde que saiu, nem o escreve", async () => {
    const { app, visto } = montar({ sms: "fora" });
    // Quem o traduz num 503 é o `onError` da app inteira.
    await assert.rejects(async () => app.request("/interno/aviso-do-registo", {
      method: "POST", headers: { "x-kamba-interno": "a-credencial-do-lote" },
      body: JSON.stringify({ id: REGISTO, onboarding_id: REGISTO, aviso: "cancelado", motivo: null }),
    }));
    assert.deepEqual(visto, []);
  });

  it("só uma chave com a forma certa chega ao lote, e uma gasta é igual a uma errada", async () => {
    const { app, visto } = montar();
    const abrir = (chave: unknown) => app.request("/api/documento-aberto", { method: "POST", body: JSON.stringify({ chave }) });
    for (const chave of [undefined, 7, "curta", `${"B".repeat(43)}\n`]) assert.equal((await abrir(chave)).status, 404);
    assert.deepEqual(visto, []);
    assert.equal((await abrir("B".repeat(43))).status, 404);
    const r = await abrir("A".repeat(43));
    assert.deepEqual([r.status, await r.text(), r.headers.get("cache-control")], [200, "xyz", "no-store"]);
  });

  it("o aviso pede a credencial do lote, e o mesmo aviso leva a mesma chave", async () => {
    const { app, sms, visto } = montar();
    const corpo = { id: REGISTO, onboarding_id: REGISTO, aviso: "rejeitado", motivo: "documento_expirado" };
    const pedir = (c: unknown, credencial?: string) =>
      app.request("/interno/aviso-do-registo", {
        method: "POST", body: JSON.stringify(c), headers: credencial === undefined ? {} : { "x-kamba-interno": credencial },
      });
    assert.equal((await pedir(corpo)).status, 401);
    assert.equal((await pedir(corpo, "a-credencial-do-lotE")).status, 401);
    for (const mau of [null, { ...corpo, id: "x" }, { ...corpo, aviso: "olá" }, { ...corpo, motivo: "nif_divergente" }]) {
      assert.equal((await pedir(mau, "a-credencial-do-lote")).status, 400);
    }
    assert.equal(sms.length, 0);
    assert.equal((await pedir(corpo, "a-credencial-do-lote")).status, 200);
    assert.deepEqual([sms.length, sms[0]?.[1], sms[0]?.[3]], [1, "revisao_rejeitado", `registo:${REGISTO}`]);
    // Quem manda escreve logo que saiu; se não conseguir, o SMS saiu na mesma e o lote fica a sabê-lo.
    assert.deepEqual(visto, [`enviado:${REGISTO}:${REGISTO}`]);
    const semBase = montar({ base: "fora" });
    assert.equal((await semBase.app.request("/interno/aviso-do-registo", {
      method: "POST", body: JSON.stringify(corpo), headers: { "x-kamba-interno": "a-credencial-do-lote" } })).status, 200);
    assert.equal(semBase.sms.length, 1);
    assert.equal((await montar({ telefone: null }).app.request("/interno/aviso-do-registo", {
      method: "POST", body: JSON.stringify(corpo), headers: { "x-kamba-interno": "a-credencial-do-lote" } })).status, 409);
  });
});

describe("KAM-538: o dono volta dias depois para ver o estado", () => {
  const pedir = (app: ReturnType<typeof montar>["app"], caminho: string, corpo: unknown, tipo = "application/json") =>
    app.request(caminho, { method: "POST", body: JSON.stringify(corpo), headers: { "content-type": tipo } });

  it("só o código certo dá a sessão, e a sessão é a do registo da referência", async () => {
    const { app, visto } = montar();
    const { referencia } = (await (await pedir(app, "/api/voltar", { nif: "5410000123AB" })).json()) as { referencia: string };
    const r = await pedir(app, "/api/voltar/codigo", { referencia, codigo: "123456" });
    assert.deepEqual([r.status, await r.json()], [200, { certo: true }]);
    const cookie = /kamba_onboarding=([^;]+)/.exec(r.headers.get("set-cookie") ?? "")?.[1];
    assert.equal(lerReferencia("sessao", cookie, [CHAVE, null]), REGISTO);
    assert.deepEqual(visto, ["voltar:5410000123AB", `concluir:${REGISTO}`]);
  });

  it("a referência não mostra o registo, e dois pedidos do mesmo NIF dão duas (achado da revisão)", async () => {
    const { app } = montar();
    const [a, b] = await Promise.all([1, 2].map(async () => (await pedir(app, "/api/voltar", { nif: "5410000123AB" })).text()));
    assert.notEqual(a, b);
    for (const r of [a!, b!]) {
      const partes = (JSON.parse(r) as { referencia: string }).referencia.split(".").map((p) => Buffer.from(p, "base64url").toString("latin1"));
      assert.ok(!r.includes(REGISTO) && !partes.some((p) => p.includes(REGISTO)));
    }
  });

  it("acima do tecto da rede não se confere código nenhum", async () => {
    const { app, visto } = montar({ notas: 99 });
    const r = await pedir(app, "/api/voltar/codigo", { referencia: daVolta(), codigo: "123456" });
    assert.deepEqual([r.status, r.headers.get("set-cookie"), visto], [429, null, []]);
  });

  it("um código errado e um NIF sem registo respondem o mesmo, e não dão sessão", async () => {
    const { app, visto } = montar();
    const referencia = daVolta();
    const respostas = await Promise.all(["999999", "000000", undefined].map(async (codigo) => {
      const r = await pedir(app, "/api/voltar/codigo", { referencia, codigo });
      return [r.status, await r.text(), r.headers.get("set-cookie")];
    }));
    for (const r of respostas) assert.deepEqual(r, [200, '{"certo":false}', null]);
    assert.deepEqual(visto, []);
  });

  it("KAM-662: um registo que perdeu o NIF para outro telefone não abre por aqui", async () => {
    const { app } = montar({ concluir: false });
    const r = await pedir(app, "/api/voltar/codigo", { referencia: daVolta(), codigo: "123456" });
    assert.deepEqual([r.status, await r.json(), r.headers.get("set-cookie")], [200, { certo: false }, null]);
  });

  it("uma referência de outro fim, ou mexida, não chega ao código", async () => {
    const { app } = montar();
    for (const referencia of [undefined, "x", cunharReferencia("ticket", REGISTO, CHAVE), cunharReferencia("sessao", REGISTO, CHAVE), cunharBilhete(REGISTO, CHAVE, new Date()), `${daVolta()}x`]) {
      const r = await pedir(app, "/api/voltar/codigo", { referencia, codigo: "123456" });
      assert.deepEqual([r.status, r.headers.get("set-cookie")], [403, null]);
    }
  });

  it("o que o pedido tem de errado diz-se, e um formulário de outra página não entra", async () => {
    const { app, visto } = montar();
    const r = await pedir(app, "/api/voltar", { nif: "mau" });
    assert.deepEqual([r.status, await r.json()], [400, { erro: "campo" }]);
    assert.equal((await pedir(app, "/api/voltar", { nif: "x" }, "text/plain")).status, 415);
    assert.equal((await pedir(app, "/api/voltar/codigo", {}, "text/plain")).status, 415);
    assert.deepEqual(visto, ["voltar:mau"]);
  });

  it("com o envio de SMS desligado, não diz que mandou nem procura o NIF (KAM-574)", async () => {
    const { app, visto } = montar({ semCodigos: true });
    const r = await pedir(app, "/api/voltar", { nif: "5410000123AB" });
    assert.deepEqual([r.status, await r.json(), visto], [503, { erro: "indisponivel" }, []]);
  });

  it("sem sessão, a página diz por onde se volta", async () => {
    const { app } = montar();
    assert.match(await (await app.request("/entrar/documentos")).text(), /href="\/entrar\/voltar"/);
    assert.equal((await app.request("/entrar/voltar")).status, 200);
  });
});

describe("KAM-531: a flag e a configuração", () => {
  it("desligada, as rotas não existem e a página de registo não promete os documentos", async () => {
    const app = createApp();
    for (const caminho of ["/entrar/documentos", "/api/documentos", "/entrar/documento", "/entrar/voltar"]) assert.equal((await app.request(caminho)).status, 404);
  });

  const certa = {
    [V.flag]: "ligada", [V.conversor]: "http://conversor:3018", [V.antivirus]: "antivirus:3310", [V.web]: "http://onboarding-web:3006",
  };

  it("em produção pede o parecer e o prazo; fora dela o prazo tem omissão", () => {
    assert.equal(lerDocumentos("prod", {}), null);
    assert.equal(lerDocumentos("staging", { ...certa, [V.flag]: "1" }), null);
    assert.equal(lerDocumentos("staging", certa)?.diasAtePurga, 30);
    for (const [falta, env] of [
      [V.parecer, certa], [V.dias, { ...certa, [V.parecer]: "PARECER-1" }],
      [V.dias, { ...certa, [V.parecer]: "PARECER-1", [V.dias]: "0" }], [V.dias, { ...certa, [V.parecer]: "PARECER-1", [V.dias]: "trinta" }],
    ] as const) {
      assert.throws(() => lerDocumentos("prod", env), (e) => e instanceof DocumentosPorConfigurarError && e.variavel === falta);
    }
    assert.equal(lerDocumentos("prod", { ...certa, [V.parecer]: "PARECER-1", [V.dias]: "45" })?.diasAtePurga, 45);
    for (const nome of [V.conversor, V.antivirus, V.web]) {
      assert.throws(() => lerDocumentos("staging", { ...certa, [nome]: "ftp://x" }), (e) => e instanceof DocumentosPorConfigurarError && e.variavel === nome);
    }
  });

  it("sem parecer em produção, a página de registo também não promete a entrega", () => {
    assert.equal(entregaFechada("prod", certa), V.parecer);
    assert.equal(entregaFechada("prod", { ...certa, [V.parecer]: "PARECER-1" }), null);
    assert.equal(entregaFechada("staging", certa), null);
  });

  it("mal configurada fecha a entrega e diz a variável, sem levantar", async () => {
    const ditos: unknown[] = [];
    const portas = await portasDosDocumentos({
      ambiente: "prod", env: certa, cofre: {} as never, armazenamento: () => assert.fail("nao chega cá"),
      log: { error: (x: unknown) => void ditos.push(x) } as never,
    });
    assert.equal(portas, null);
    assert.deepEqual(ditos, [{ outcome: "documentos_por_configurar", error_code: V.parecer }]);
  });
});

describe("KAM-531: a categoria pela lista fechada", () => {
  it("só passa o que são termos permitidos, do princípio ao fim", () => {
    const p = politicaCorrente();
    for (const sim of ["moda", "Roupa e calçado", "ROUPAS, sapatos e malas", "Loja de roupa"]) assert.equal(soTermosPermitidos(p, sim), true, sim);
    for (const nao of ["", "e", "roupa e chás para emagrecer", "roupa de marca importada", "modas estranhas", "roupa whisky", "brinquedos", "moda\u0000x y"]) {
      assert.equal(soTermosPermitidos(p, nao), false, nao);
    }
  });
});

/** Corre o guião da página com um DOM mínimo: só os `id` que o HTML tem, com o `hidden` que lá está. */
async function desenhar(
  html: string, estado: EstadoDoRegisto | null, envio?: { readonly resposta: unknown; readonly depois: EstadoDoRegisto | null; readonly textos: string[] },
): Promise<Record<string, { hidden: boolean; textContent: string }>> {
  const no = (hidden = false): Record<string, unknown> => ({
    hidden, textContent: "", dataset: {}, style: {}, firstElementChild: { textContent: "" }, append: () => undefined, appendChild: () => undefined, replaceChildren: () => undefined,
    addEventListener: () => undefined, setAttribute: () => undefined, querySelector: () => no(), querySelectorAll: () => [],
  });
  const criados: ReturnType<typeof no>[] = [];
  const nos: Record<string, ReturnType<typeof no>> = {};
  for (const [, atributos, id] of html.matchAll(/<([a-z]+ [^>]*?id="([a-z-]+)"[^>]*)>/g)) nos[id!] = no(/ hidden/.test(atributos!));
  const guiao = /<script nonce="ab12">([\s\S]*)<\/script>/.exec(html)![1]!;
  const documento = { getElementById: (id: string) => nos[id] ?? null, createElement: () => no(), addEventListener: () => undefined, createTextNode: () => no() };
  let agora = estado;
  const buscar = async (_url: string, o?: { method?: string }): Promise<Response> => {
    if (o?.method === "POST") {
      agora = envio!.depois;
      if (envio!.resposta instanceof Error) throw envio!.resposta;
      return Response.json(envio!.resposta);
    }
    return agora === null ? Response.json({}, { status: 403 }) : Response.json(agora);
  };
  // O dono manda um ficheiro em «Cartão do NIF», e guarda-se o que as secções à vista dizem depois.
  const expor = envio === undefined ? "" : "\nensaio.enviar = enviar;";
  const ensaio: { enviar?: (tipo: string, f: unknown) => Promise<void> } = {};
  if (envio !== undefined) {
    documento.createElement = () => { const n = no(); criados.push(n); return n; };
    nos["documentos"]!["replaceChildren"] = (...secoes: unknown[]) => { if (secoes.length === 0) criados.length = 0; };
  }
  new Function("document", "fetch", "setTimeout", "clearTimeout", "window", "ensaio", guiao + expor)(
    documento, buscar, () => 0, () => undefined, { addEventListener: () => undefined }, ensaio,
  );
  await new Promise((r) => setTimeout(r, 5));
  if (envio !== undefined) {
    criados.length = 0;
    await ensaio.enviar!("nif", { type: "application/pdf", size: 10 });
    envio.textos.push(...criados.map((n) => String(n["textContent"])));
  }
  return nos as never;
}

describe("KAM-531: o que o dono vê", () => {
  const base: LeituraDoRegisto = {
    tenantId: REGISTO, fase: "kyc_pendente", documentos: {}, ilegiveis: {}, ficheiros: 0, pedidos: [], comPessoa: false, emFalta: ["kyc", "screening", "aceite"],
    emRecurso: false, recorrivel: null, recusaAutomatica: true, apagado: false, motivo: null, recursoDecidido: null,
  };
  const lidos = { nif: "lido", alvara: "lido", bi: "lido", banco: "lido" } as const;
  const etapa = (r: Partial<LeituraDoRegisto>): string => estadoDoRegisto({ ...base, ...r }).etapa;

  it("cada situação tem uma etapa, e nenhuma promete o que não acontece", () => {
    assert.equal(etapa({}), "documentos");
    assert.equal(etapa({ comPessoa: true }), "documentos", "com a categoria a ser vista, os documentos continuam a faltar");
    assert.equal(etapa({ documentos: lidos }), "avaliacao");
    assert.equal(etapa({ documentos: lidos, comPessoa: true }), "pessoa");
    assert.equal(etapa({ documentos: lidos, emFalta: ["aceite"] }), "contratos");
    assert.equal(etapa({ fase: "rejeitado" }), "recusado");
    assert.equal(etapa({ fase: "rejeitado", emRecurso: true }), "recurso");
    for (const [fase, esperada] of [
      ["aprovado", "aprovado"], ["provisionando", "aprovado"], ["lista_espera", "vaga"], ["cartao", "cartao"], ["aguarda_es", "ligar"],
      ["aguarda_catalogo", "preparar"], ["aguarda_teste", "preparar"], ["activo", "aberta"], ["suspenso", "suspensa"], ["cancelado", "cancelado"], ["abandonado", "parado"],
    ] as const) {
      assert.equal(etapa({ fase }), esperada, fase);
      assert.equal(estadoDoRegisto({ ...base, fase }).podeRecorrer, false, fase);
      // Um recurso por decidir não esconde que o registo já acabou, nem que a loja já existe.
      assert.equal(etapa({ fase, emRecurso: true }), esperada, fase);
    }
    const recurso = (r: Partial<LeituraDoRegisto>): string | null => estadoDoRegisto({ ...base, ...r }).recurso;
    assert.equal(recurso({ fase: "rejeitado", recursoDecidido: "mantido", recusaAutomatica: false }), "mantido");
    assert.equal(recurso({ fase: "aprovado", recursoDecidido: "aceite" }), "aceite");
    assert.equal(recurso({ documentos: lidos, emFalta: ["aceite"], recursoDecidido: "aceite" }), "aceite");
    for (const fase of ["aguarda_es", "activo", "cancelado"]) assert.equal(recurso({ fase, recursoDecidido: "aceite" }), null, fase);
    assert.equal(recurso({ fase: "cancelado", recursoDecidido: "mantido" }), null);
    // Dois casos recusados: não se diz «é final» com o botão de recorrer ao lado, nem se cala o que se ganhou.
    assert.equal(recurso({ fase: "rejeitado", recursoDecidido: "mantido", recusaAutomatica: false, recorrivel: "outro" }), null);
    assert.equal(recurso({ fase: "rejeitado", recursoDecidido: "aceite", recusaAutomatica: false, recorrivel: "outro" }), "aceite");
    const pedido = estadoDoRegisto({ ...base, documentos: lidos, pedidos: ["bi", "nif"], comPessoa: true });
    assert.deepEqual([pedido.etapa, pedido.documentos.bi, pedido.documentos.nif], ["documentos", "pedido", "pedido"]);
    // O que uma pessoa aprovou não se volta a pedir, mesmo que a máquina não o tenha lido.
    assert.equal(etapa({ documentos: { ...lidos, bi: "ilegivel" }, emFalta: ["aceite"] }), "contratos");
    assert.equal(estadoDoRegisto({ ...base, documentos: { bi: "ilegivel" } }).documentos.bi, "repetir");
    // Um recurso que já se gastou não se oferece outra vez.
    assert.equal(estadoDoRegisto({ ...base, fase: "rejeitado", recusaAutomatica: false }).podeRecorrer, false);
    // E com os documentos já apagados não há o que ver num recurso.
    assert.equal(estadoDoRegisto({ ...base, fase: "rejeitado", apagado: true }).podeRecorrer, false);
  });

  it("KAM-690 e 692: à terceira o documento conta como entregue, e o pedido vai a uma pessoa", () => {
    const e = (r: Partial<LeituraDoRegisto>) => { const x = estadoDoRegisto({ ...base, ...r }); return [x.etapa, x.tentativas]; };
    assert.deepEqual(e({}), ["documentos", {}]);
    assert.deepEqual(e({ documentos: { ...lidos, nif: "ilegivel" }, ilegiveis: { nif: 1 } }), ["documentos", { nif: 2 }]);
    assert.deepEqual(e({ documentos: { nif: "ilegivel", bi: "ilegivel" }, ilegiveis: { nif: 3, bi: 2 } }), ["documentos", { nif: 0, bi: 1 }], "os outros ainda faltam");
    assert.deepEqual(e({ documentos: { nif: "lido" }, ilegiveis: { nif: 3 } }), ["documentos", {}], "já se leu");
    const todos = { documentos: { ...lidos, nif: "ilegivel" }, ilegiveis: { nif: 3 } } as const;
    assert.deepEqual(e(todos), ["avaliacao", { nif: 0 }]);
    assert.deepEqual(e({ ...todos, comPessoa: true }), ["pessoa", { nif: 0 }]);
    assert.deepEqual(e({ ...todos, comPessoa: true, pedidos: ["nif"] }), ["documentos", {}], "uma pessoa pediu outro");
  });

  it("KAM-690 e 691: a página diz o que acontece antes de acontecer, e não pede um ficheiro sem haver onde o pôr", async () => {
    const html = paginaDosDocumentos("ab12", { ligar: true, painel: true, contratos: true });
    const estado = (e: Partial<EstadoDoRegisto>): EstadoDoRegisto => ({ ...ESTADO, documentos: { ...ESTADO.documentos, nif: "repetir" }, ...e });
    const enviar = async (resposta: unknown, depois: EstadoDoRegisto | null) => {
      const textos: string[] = [];
      const nos = await desenhar(html, ESTADO, { resposta, depois, textos });
      return { aviso: nos["estado"]!.textContent, textos: textos.filter((t) => t.startsWith("Não conseguimos")) };
    };
    const ilegivel = async (e: EstadoDoRegisto) => enviar({ aceite: true, legivel: false, estado: e }, e);
    const OUTRA = "Envie outra vez, com boa luz e a folha inteira.";
    const PESSOA = "Uma pessoa da KAMBÁ vai vê-lo.";
    assert.deepEqual(await ilegivel(estado({ tentativas: { nif: 2 } })), {
      aviso: `Cartão do NIF: não conseguimos ler. ${OUTRA}`,
      textos: [`Não conseguimos ler o que enviou. ${OUTRA} Se à terceira ainda não o conseguirmos ler, uma pessoa da KAMBÁ vê-o por si.`],
    });
    assert.deepEqual(await ilegivel(estado({ tentativas: { nif: 0 } })), {
      aviso: `Cartão do NIF: não conseguimos ler. ${PESSOA}`,
      textos: [`Não conseguimos ler o que enviou. ${PESSOA} Se tiver uma fotografia melhor, ainda a pode enviar.`],
    });
    assert.deepEqual(await ilegivel(estado({ etapa: "pessoa", tentativas: { nif: 0 } })), {
      aviso: `Cartão do NIF: não conseguimos ler. ${PESSOA}`, textos: [`Não conseguimos ler o que enviou. ${PESSOA}`],
    });
    const recusado = estado({ etapa: "recusado", motivo: "nao_foi_possivel_validar", podeRecorrer: true });
    assert.deepEqual(await ilegivel(recusado), { aviso: "Cartão do NIF: não conseguimos ler.", textos: [] });
    // Durante uma instalação, o servidor de antes não diz as tentativas.
    const { tentativas: _, ...deAntes } = estado({});
    assert.deepEqual((await ilegivel(deAntes as EstadoDoRegisto)).textos, [`Não conseguimos ler o que enviou. ${OUTRA}`]);
    // A resposta que se perdeu, pelo lote ou pela rede: a página lê o estado, e já não manda enviar outra vez.
    const demora = { aceite: false, motivo: "demora" };
    for (const perdida of [demora, new TypeError("Failed to fetch")]) assert.equal((await enviar(perdida, recusado)).aviso, "");
    assert.match((await enviar(demora, ESTADO)).aviso, /envie outra vez/);
    assert.match((await enviar(new TypeError("Failed to fetch"), ESTADO)).aviso, /Confirme a sua ligação/);
    assert.match((await enviar({ aceite: false, motivo: "chega" }, estado({ tentativas: { nif: 0 } }))).aviso, /Envie os outros/);
    assert.match((await enviar({ aceite: false, motivo: "caso" }, recusado)).aviso, /já não se pode enviar/);
    assert.equal((await enviar({ aceite: true, legivel: true, estado: estado({ etapa: "avaliacao" }) }, ESTADO)).aviso, "Cartão do NIF: recebido.");
  });

  it("em cada etapa a página diz, à letra, o que aconteceu e o que fazer a seguir (KAM-538)", async () => {
    const casos: readonly [Partial<EstadoDoRegisto>, string, readonly string[]][] = [
      [{ etapa: "aprovado" }, "O seu pedido foi aprovado. Estamos a criar a sua loja, e não tem de fazer nada. Avisamos por SMS quando puder ligar o número do WhatsApp.", []],
      [{ etapa: "ligar" }, "A sua loja está criada. Falta ligar o número do WhatsApp.", ["ligar"]],
      [{ etapa: "vaga" }, "A sua loja está criada, e espera vez para ligar o número do WhatsApp: só podemos ligar algumas por semana. Volte a esta página para ver se já chegou a sua vez.", []],
      [{ etapa: "cartao" }, "O número da sua loja está ligado. Falta juntar um cartão à conta da loja na Meta. Depois, falta ter produtos à venda e fazer uma mensagem de teste.", ["ligar"]],
      [{ etapa: "preparar" }, "O número da sua loja está ligado. Falta ter produtos à venda e fazer uma mensagem de teste.", ["painel"]],
      [{ etapa: "aberta" }, "A sua loja está aberta.", ["painel"]],
      [{ etapa: "recusado", motivo: "documento_expirado", podeRecorrer: true }, "O seu pedido não foi aprovado.", ["motivo", "recurso", "contacto"]],
      [{ etapa: "recusado", motivo: "documento_expirado", recurso: "mantido" }, "O seu pedido não foi aprovado.", ["motivo", "recurso-decidido"]],
      [{ etapa: "suspensa" }, "A sua loja está parada, e os clientes não conseguem comprar. Para saber porquê, fale com o seu contacto da KAMBÁ.", []],
      [{ etapa: "contratos", recurso: "aceite" }, "Os seus documentos estão certos. Falta ler e aceitar os contratos.", ["contratos", "recurso-decidido"]],
      [{ etapa: "cancelado" }, "O seu pedido foi cancelado, e a loja não abriu. Para saber porquê ou recomeçar, fale com o seu contacto da KAMBÁ.", []],
      [{ etapa: "parado" }, "Este pedido parou, e já não segue. Para recomeçar, fale com o seu contacto da KAMBÁ.", []],
    ];
    for (const montado of [true, false]) {
      for (const [e, texto, avista] of casos) {
        const nos = await desenhar(paginaDosDocumentos("ab12", { ligar: montado, painel: montado, contratos: montado }), { ...ESTADO, documentos: { nif: "recebido", alvara: "recebido", bi: "recebido", banco: "recebido" }, ...e });
        if (texto !== "") assert.equal(nos["etapa"]!.textContent, texto);
        const esperados = avista.map((x) => (!montado && ["contratos", "ligar", "painel"].includes(x) ? "falar" : x)).filter((x) => x !== "contacto");
        const a = ["contratos", "ligar", "painel", "falar", "voltar", "motivo", "recurso", "recurso-decidido"].filter((id) => nos[id]?.hidden === false);
        assert.deepEqual(a.sort(), [...esperados].sort(), `${e.etapa} ${montado}`);
      }
    }
    for (const [e, texto] of [
      [{ etapa: "recusado", motivo: "categoria_nao_permitida", podeRecorrer: true, recurso: "aceite" }, "O seu recurso foi aceite, mas o pedido não foi aprovado por outra razão."],
      [{ etapa: "recusado", motivo: "categoria_nao_permitida", recurso: "mantido" }, "Uma pessoa da KAMBÁ viu o seu recurso, e a decisão mantém-se. É final."],
      [{ etapa: "aprovado", recurso: "aceite" }, "O seu recurso foi aceite."],
    ] as const) {
      const nos = await desenhar(paginaDosDocumentos("ab12", { ligar: true, painel: true, contratos: true }), { ...ESTADO, ...e });
      assert.equal(nos["recurso-decidido"]!.textContent, texto);
    }
    const nos = await desenhar(paginaDosDocumentos("ab12", { ligar: true, painel: true, contratos: true }), null);
    assert.equal(nos["voltar"]!.hidden, false, "sem sessão, diz por onde se volta");
  });

  it("KAM-596: uma fotografia com píxeis a mais encolhe-se, mesmo com poucos MB", async () => {
    const guiao = paginaDosDocumentos("ab12", { ligar: false, painel: false, contratos: false });
    const pecas = [/const LIMITE = [\s\S]*?const PIXEIS_A_MAIS = .*\n/, /async function encolher[\s\S]*?\n}\n/, /async function pixeisDe[\s\S]*?\n}\n/].map((r) => r.exec(guiao)![0]).join("");
    const jpeg = (l: number, a: number): Buffer => {
      const b = Buffer.from("ffd8ffe100080000000000ff" + "ffffc0000b0800000000", "hex"); // APP1, um enchimento, e o SOF0
      b.writeUInt16BE(a, b.length - 4);
      b.writeUInt16BE(l, b.length - 2);
      return Buffer.concat([b, Buffer.alloc(8)]);
    };
    const png = (l: number, a: number): Buffer => {
      const b = Buffer.from("89504e470d0a1a0a0000000d494844520000000000000000", "hex");
      b.writeUInt32BE(l, 16);
      b.writeUInt32BE(a, 20);
      return b;
    };
    const enviado = async (cabeca: Buffer, mb: number, { lados = [8064, 6048], type = "image/jpeg", sai = true }: { lados?: [number, number] | null; type?: string; sai?: boolean } = {}): Promise<unknown> => {
      const ficheiro = { size: mb * 1024 * 1024, type, slice: () => new Blob([new Uint8Array(cabeca)]) };
      let aberta = 0;
      const tela = { width: 0, height: 0, getContext: () => ({ drawImage: () => undefined, fillRect: () => undefined }), toBlob: (r: (b: unknown) => void) => r(sai ? [tela.width, tela.height] : null) };
      const abrir = async () => { aberta += 1; if (lados === null) throw new Error("não abre"); return { width: lados[0], height: lados[1], close: () => undefined }; };
      const corpo = await new Function("document", "createImageBitmap", `${pecas}return encolher;`)({ createElement: () => tela }, abrir)(ficheiro);
      return corpo === ficheiro ? `como veio, aberta ${aberta}` : corpo;
    };
    assert.deepEqual(await enviado(jpeg(8064, 6048), 5), [3000, 2250], "48 megapixels em 5 MB");
    assert.deepEqual(await enviado(png(8064, 6048), 5), [3000, 2250]);
    assert.deepEqual(await enviado(jpeg(4000, 3000), 9, { lados: [4000, 3000] }), [3000, 2250], "poucos píxeis em muitos MB");
    assert.equal(await enviado(jpeg(8000, 5000), 5), "como veio, aberta 0", "no limite certo do conversor, e sem gastar memória");
    assert.equal(await enviado(Buffer.from("ffd8"), 5), "como veio, aberta 0", "não se lê: decide o servidor");
    assert.equal(await enviado(jpeg(8064, 6048), 5, { type: "application/pdf" }), "como veio, aberta 0");
    assert.equal(await enviado(jpeg(4000, 3000), 9, { lados: null }), "como veio, aberta 1");
    for (const o of [{ lados: null }, { sai: false }]) await assert.rejects(enviado(jpeg(8064, 6048), 5, o), /Baixe a resolução da câmara/);
  });

  it("os guiões das páginas são JavaScript válido, e nada neles vem de um pedido", () => {
    const sem = paginaDosDocumentos("ab12", { ligar: false, painel: false, contratos: false });
    assert.ok(!sem.includes('href="/ligar"') && !sem.includes('href="/painel/entrar"'), "o que não está montado não se oferece");
    for (const html of [sem, paginaDosDocumentos("ab12", { ligar: true, painel: true, contratos: true }), paginaDoDocumento("ab12"), paginaDeVolta("ab12", "d.1", 4)]) {
      const guiao = /<script nonce="ab12">([\s\S]*)<\/script>/.exec(html)?.[1];
      assert.ok(guiao !== undefined && guiao.length > 200);
      assert.doesNotThrow(() => new Function(guiao));
      assert.ok(!html.includes("innerHTML"));
    }
  });
});
