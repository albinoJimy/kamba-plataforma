/**
 * Os documentos da loja nova, do lado público (KAM-531): quem entra, o que se recusa antes de chegar ao lote,
 * a flag, a configuração, e a categoria decidida pela lista. O caminho inteiro, com os processos e a base,
 * mede-se em `db/tests_integracao/test_documentos_da_loja.py`.
 */

import assert from "node:assert/strict";
import { Buffer } from "node:buffer";
import { describe, it } from "node:test";

import { cunharReferencia } from "@kamba/core-ts/inscricao";
import { politicaCorrente } from "@kamba/core-ts/screening";

import { createApp } from "../src/app.ts";
import { ClienteDosDocumentos, DocumentosIndisponiveisError } from "../src/documentos/cliente.ts";
import { paginaDoDocumento, paginaDosDocumentos } from "../src/documentos/pagina.ts";
import { ENVIOS_AO_MESMO_TEMPO, ENVIOS_POR_HORA, rotasDosDocumentosDoDono, type OpcoesDosDocumentosDoDono } from "../src/documentos/rotas.ts";
import { soTermosPermitidos } from "../src/lote/documentos/categoria.ts";
import { DocumentosPorConfigurarError, VARIAVEIS_DOS_DOCUMENTOS as V, entregaFechada, lerDocumentos } from "../src/lote/documentos/configuracao.ts";
import { estadoDoRegisto, type EstadoDoRegisto, type LeituraDoRegisto } from "../src/lote/documentos/estado.ts";
import { portasDosDocumentos } from "../src/lote/documentos/montagem.ts";

const CHAVE = Buffer.alloc(32, 7);
const REGISTO = "0b8e7a52-6a0f-4a86-9f7c-3f1d2c4b5a69";
const COOKIE = { cookie: `kamba_onboarding=${cunharReferencia("sessao", REGISTO, CHAVE)}` };
const ESTADO: EstadoDoRegisto = {
  etapa: "documentos",
  documentos: { nif: "em_falta", alvara: "em_falta", bi: "em_falta", banco: "em_falta" },
  motivo: null,
  podeRecorrer: false,
};

function montar(o: { enviar?: OpcoesDosDocumentosDoDono["cliente"]["enviar"]; notas?: number; telefone?: unknown; prazo?: number } = {}) {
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
      registo: { telefoneDoCaso: async () => (o.telefone === undefined ? { revelar: () => "+244923000111" } : o.telefone) as never },
      sms: { send: async (...x: unknown[]) => void sms.push(x) } as never,
      pepperDoDestino: Buffer.alloc(32, 9),
      credencial: async () => "a-credencial-do-lote",
    },
  });
  return { app, visto, sms };
}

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
    for (const corpo of [null, {}, { ...ESTADO, etapa: "outra" }, { ...ESTADO, motivo: "o nome do dono" }, { ...ESTADO, documentos: { nif: "recebido" } }]) {
      await assert.rejects(responder(corpo).estado(REGISTO), DocumentosIndisponiveisError);
    }
    await assert.rejects(responder(ESTADO, 503).estado(REGISTO), DocumentosIndisponiveisError);
    await assert.rejects(responder({ aceite: false, motivo: "RITA" }).enviar(REGISTO, "bi", new Uint8Array(1)), DocumentosIndisponiveisError);
    assert.deepEqual(await responder({ ...ESTADO, nome: "RITA" }).estado(REGISTO), ESTADO);
  });
});

describe("KAM-531: a pessoa que abre um documento e o aviso ao dono", () => {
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
    const { app, sms } = montar();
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
    assert.equal((await montar({ telefone: null }).app.request("/interno/aviso-do-registo", {
      method: "POST", body: JSON.stringify(corpo), headers: { "x-kamba-interno": "a-credencial-do-lote" } })).status, 409);
  });
});

describe("KAM-531: a flag e a configuração", () => {
  it("desligada, as rotas não existem e a página de registo não promete os documentos", async () => {
    const app = createApp();
    for (const caminho of ["/entrar/documentos", "/api/documentos", "/entrar/documento"]) assert.equal((await app.request(caminho)).status, 404);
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

describe("KAM-531: o que o dono vê", () => {
  const base: LeituraDoRegisto = {
    tenantId: REGISTO, fase: "kyc_pendente", documentos: {}, ficheiros: 0, pedidos: [], comPessoa: false, emFalta: ["kyc", "screening", "aceite"],
    emRecurso: false, recorrivel: null, recusaAutomatica: true, apagado: false, motivo: null,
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
    assert.equal(etapa({ fase: "aguarda_es" }), "aprovado");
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

  it("os guiões das páginas são JavaScript válido, e nada neles vem de um pedido", () => {
    for (const html of [paginaDosDocumentos("ab12"), paginaDoDocumento("ab12")]) {
      const guiao = /<script nonce="ab12">([\s\S]*)<\/script>/.exec(html)?.[1];
      assert.ok(guiao !== undefined && guiao.length > 200);
      assert.doesNotThrow(() => new Function(guiao));
      assert.ok(!html.includes("innerHTML"));
    }
  });
});
