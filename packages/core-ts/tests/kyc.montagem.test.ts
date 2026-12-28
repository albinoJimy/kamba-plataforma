/**
 * As portas do KYC que correm no lote (KAM-531): o cliente do conversor isolado, a cifra com anel, e o
 * armazenamento cifrado. O conversor verdadeiro mede-se em `services/agr/tests/test_conversor.py`, e o
 * caminho inteiro em `db/tests_integracao/test_documentos_da_loja.py`.
 */

import assert from "node:assert/strict";
import { randomBytes, randomUUID } from "node:crypto";
import { describe, it } from "node:test";

import {
  ArmazemCifrado,
  ChaveDoDocumentoError,
  CifraComAnel,
  ConversorIndisponivelError,
  ConversorIsolado,
  DocumentoSemUrlError,
  FicheiroInvalidoError,
  LADO_MAXIMO_DA_PAGINA,
  PaginasAMaisError,
  dataDasAssinaturas,
  paginasDe,
} from "../src/kyc/index.ts";
import { criarStorageFake, novaChave } from "../src/storage/index.ts";

function pacote(cabeca: unknown, pixeis: number): Uint8Array {
  const json = Buffer.from(typeof cabeca === "string" ? cabeca : JSON.stringify(cabeca));
  const tamanho = Buffer.alloc(4);
  tamanho.writeUInt32BE(json.length);
  return Buffer.concat([tamanho, json, Buffer.alloc(pixeis, 9)]);
}

const responder = (status: number, corpo: BodyLike, visto: string[] = []): typeof fetch =>
  (async (url: string) => (visto.push(url), new Response(corpo as never, { status }))) as never;
type BodyLike = string | Uint8Array;

describe("KAM-531: o que chega do conversor não é de confiança", () => {
  it("lê as páginas pelos tamanhos que elas têm", () => {
    const r = paginasDe(pacote({ paginas: [{ largura: 3, altura: 2 }, { largura: 1, altura: 1 }], software: ["GIMP", 7] }, 7), 3);
    assert.deepEqual(r.paginas.map((p) => [p.largura, p.altura, p.cinzento.length]), [[3, 2, 6], [1, 1, 1]]);
    assert.deepEqual(r.software, ["GIMP"]);
  });

  it("recusa tudo o que não bate certo", () => {
    const uma = { largura: 2, altura: 2 };
    const maus: [string, Uint8Array][] = [
      ["vazio", new Uint8Array()],
      ["cabeçalho maior do que o corpo", new Uint8Array([0, 0, 9, 9, 1])],
      ["cabeçalho gigante", new Uint8Array([255, 255, 255, 255, 1])],
      ["sem JSON", pacote("nao", 4)],
      ["nulo", pacote("null", 0)],
      ["sem páginas", pacote({ paginas: [], software: [] }, 0)],
      ["páginas a mais", pacote({ paginas: [uma, uma, uma, uma], software: [] }, 16)],
      ["sem software", pacote({ paginas: [uma] }, 4)],
      ["píxeis a menos", pacote({ paginas: [uma], software: [] }, 3)],
      ["píxeis a mais", pacote({ paginas: [uma], software: [] }, 5)],
      ["lado zero", pacote({ paginas: [{ largura: 0, altura: 2 }], software: [] }, 0)],
      ["lado negativo", pacote({ paginas: [{ largura: -2, altura: -2 }], software: [] }, 4)],
      ["lado partido", pacote({ paginas: [{ largura: 1.5, altura: 2 }], software: [] }, 3)],
      ["lado enorme", pacote({ paginas: [{ largura: LADO_MAXIMO_DA_PAGINA + 1, altura: 1 }], software: [] }, LADO_MAXIMO_DA_PAGINA + 1)],
    ];
    for (const [nome, corpo] of maus) assert.throws(() => paginasDe(corpo, 3), ConversorIndisponivelError, nome);
  });

  it("separa a culpa do ficheiro da avaria da casa", async () => {
    const com = (status: number, corpo: BodyLike) =>
      new ConversorIsolado({ base: "http://conversor", paginasMaximas: 3, buscar: responder(status, corpo) }).rasterizar(new Uint8Array(4), "pdf");
    await assert.rejects(com(422, '{"erro":"paginas"}'), PaginasAMaisError);
    await assert.rejects(com(422, '{"erro":"formato"}'), FicheiroInvalidoError);
    await assert.rejects(com(413, "x"), FicheiroInvalidoError);
    for (const status of [500, 503, 404]) await assert.rejects(com(status, "x"), ConversorIndisponivelError);
    const semRede = new ConversorIsolado({ base: "http://conversor", paginasMaximas: 3, buscar: (async () => { throw new TypeError("rede"); }) as never });
    await assert.rejects(semRede.rasterizar(new Uint8Array(4), "png"), ConversorIndisponivelError);
    // Uma folha que esgota o tesseract não é avaria: não se leu nada.
    const esgotada = new ConversorIsolado({ base: "http://conversor", paginasMaximas: 3, buscar: responder(422, '{"erro":"ilegivel"}') });
    assert.deepEqual(await esgotada.tesseract("tesseract", [], new Uint8Array(1)), { codigo: 0, saida: "" });
    await assert.rejects(semRede.tesseract("tesseract", [], new Uint8Array(1)), ConversorIndisponivelError);
  });

  it("o que o conversor corre não sai do nosso pedido: o programa e os argumentos não viajam", async () => {
    const visto: string[] = [];
    const c = new ConversorIsolado({ base: "http://conversor", paginasMaximas: 2, buscar: responder(200, "a\tb", visto) });
    assert.deepEqual(await c.tesseract("rm", ["-rf"], new Uint8Array(1)), { codigo: 0, saida: "a\tb" });
    assert.deepEqual(visto, ["http://conversor/tsv"]);
  });
});

describe("KAM-531: a idade das assinaturas do antivírus", () => {
  it("lê a data que o clamd diz, em UTC, e recusa o que não a traz", () => {
    assert.equal(dataDasAssinaturas("ClamAV 1.4.7/28210/Sun Dec 13 06:26:32 2026").toISOString(), "2026-12-13T06:26:32.000Z");
    for (const mau of ["", "ClamAV 1.4.7", "ClamAV 1.4.7/28210/ontem"]) assert.throws(() => dataDasAssinaturas(mau));
  });
});

describe("KAM-531: a cifra dos documentos", () => {
  const anel = (kid: string, ...chaves: [string, Uint8Array][]) => new CifraComAnel({ kid, chaves: new Map(chaves) });
  const [a, b] = [new Uint8Array(randomBytes(32)), new Uint8Array(randomBytes(32))];
  const claro = new TextEncoder().encode("BI de ensaio");

  it("roda a chave sem perder o que já lá estava", async () => {
    const antes = await anel("k1", ["k1", a]).cifrar(claro, "x");
    const rodado = anel("k2", ["k2", b], ["k1", a]);
    assert.deepEqual(await rodado.decifrar(antes, "x"), claro);
    assert.deepEqual(await rodado.decifrar(await rodado.cifrar(claro, "x"), "x"), claro);
    await assert.rejects(anel("k2", ["k2", b]).decifrar(antes, "x"), ChaveDoDocumentoError);
  });

  it("não abre noutro contexto, nem com um octeto mudado, nem com outro kid", async () => {
    const cifra = anel("k1", ["k1", a], ["k2", a]);
    const cifrado = await cifra.cifrar(claro, "x");
    await assert.rejects(cifra.decifrar(cifrado, "y"));
    const mexido = Uint8Array.from(cifrado);
    mexido[mexido.length - 1]! ^= 1;
    await assert.rejects(cifra.decifrar(mexido, "x"));
    const outroKid = Uint8Array.from(cifrado);
    outroKid[2] = "2".charCodeAt(0);
    await assert.rejects(cifra.decifrar(outroKid, "x"));
    await assert.rejects(cifra.decifrar(new Uint8Array(), "x"), ChaveDoDocumentoError);
  });

  it("o armazenamento só vê ruído, um objecto trocado não abre, e não há URL", async () => {
    const agora = new Date();
    const { storage } = criarStorageFake({ agora: () => agora });
    const armazem = new ArmazemCifrado(storage, anel("k1", ["k1", a]));
    const ctx = { tenantId: randomUUID() };
    const meta = { contentType: "image/jpeg", classe: "kyc_documento", retainUntil: new Date(agora.getTime() + 86_400_000) } as const;
    const juntar = async (s: AsyncIterable<Uint8Array>): Promise<Buffer> => {
      const partes: Uint8Array[] = [];
      for await (const p of s) partes.push(p);
      return Buffer.concat(partes);
    };
    const [k1, k2] = [novaChave(ctx, "kyc_documento", agora), novaChave(ctx, "kyc_documento", agora)];
    const ref = await armazem.put(ctx, k1, claro, meta);
    assert.equal(Buffer.from(await juntar(await armazem.get(ctx, { ...ref, sha256: "do original" }))).toString(), "BI de ensaio");
    const guardado = await juntar(await storage.get(ctx, { ...ref, sha256: null }));
    assert.ok(!guardado.includes("BI de ensaio"));
    assert.equal((await armazem.head(ctx, ref)).contentType, "application/octet-stream");
    const trocado = await storage.put(ctx, k2, guardado, { ...meta, contentType: "application/octet-stream" });
    await assert.rejects(armazem.get(ctx, trocado));
    await assert.rejects(armazem.signUrl(ctx, ref, { ttlSeconds: 60 }), DocumentoSemUrlError);
    await armazem.delete(ctx, ref);
    await assert.rejects(armazem.get(ctx, ref));
  });
});
