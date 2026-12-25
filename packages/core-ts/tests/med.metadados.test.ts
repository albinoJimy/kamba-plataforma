/**
 * A limpeza da imagem de um cliente (KAM-384), byte a byte.
 *
 * As mesmas regras do `limpar_metadados` do catálogo (`kamba_core/catalogo/exif.py`): o que cada
 * uma apanha está escrito lá. Aqui procura-se o segredo nos bytes que saem.
 */

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { limparMetadados } from "../src/med/metadados.ts";

const SEGREDO = "GPS -8.838 13.234";
const texto = (s: string) => [...Buffer.from(s, "latin1")];
const segmento = (marcador: number, corpo: readonly number[]) => [
  0xff, marcador, (corpo.length + 2) >> 8, (corpo.length + 2) & 0xff, ...corpo,
];
const JFIF = [...texto("JFIF\0"), 1, 2, 0, 0, 72, 0, 72];
const DQT = segmento(0xdb, [0, ...Array<number>(64).fill(1)]);
const SOF = segmento(0xc0, [8, 0, 1, 0, 1, 1, 1, 0x11, 0]);
const DHT = segmento(0xc4, [0, 1, ...Array<number>(15).fill(0), 5]);
const SOS = [...segmento(0xda, [1, 1, 0, 0, 63, 0]), 0x12, 0xff, 0x00, 0xff, 0xd0, 0x34];
const EOI = [0xff, 0xd9];
const jpeg = (extra: readonly number[] = [], fim: readonly number[] = []) =>
  Uint8Array.from([0xff, 0xd8, ...segmento(0xe0, [...JFIF, 0, 0]), ...extra, ...DQT, ...SOF, ...DHT, ...SOS, ...EOI, ...fim]);

const chunk = (tipo: string, corpo: readonly number[]) => [
  0, 0, corpo.length >> 8, corpo.length & 0xff, ...texto(tipo), ...corpo, 9, 9, 9, 9,
];
const png = (extra: readonly number[] = [], fim: readonly number[] = []) =>
  Uint8Array.from([
    0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a,
    ...chunk("IHDR", Array<number>(13).fill(1)), ...extra, ...chunk("IDAT", [1, 2, 3]), ...chunk("IEND", []), ...fim,
  ]);

const semSegredo = (bytes: Uint8Array) => assert.equal(Buffer.from(bytes).includes(SEGREDO), false);

describe("a imagem de um cliente sem metadados (KAM-384)", () => {
  it("uma JPEG limpa sai igual, byte a byte", () => {
    const limpa = limparMetadados(jpeg());
    assert.equal(limpa?.contentType, "image/jpeg");
    assert.deepEqual(limpa?.bytes, jpeg());
  });

  it("numa JPEG saem o EXIF, os outros APPn, o comentario, a miniatura e o que vem depois do fim", () => {
    const s = texto(SEGREDO);
    for (const [nome, suja] of Object.entries({
      exif: jpeg(segmento(0xe1, [...texto("Exif\0\0"), ...s])),
      iptc: jpeg(segmento(0xed, s)),
      icc: jpeg(segmento(0xe2, s)),
      comentario: jpeg(segmento(0xfe, s)),
      jfxx: jpeg(segmento(0xe0, [...texto("JFXX\0"), ...s])),
      adobe: jpeg(segmento(0xee, [...texto("Adobe"), ...s])),
      depois: jpeg([], s),
      miniatura: jpeg(segmento(0xe0, [...JFIF, ...s])),
    })) {
      const limpa = limparMetadados(suja);
      assert.ok(limpa !== null, nome);
      semSegredo(limpa.bytes);
    }
    // A JFIF com miniatura volta a forma curta, e a imagem fica a mesma.
    assert.deepEqual(limparMetadados(jpeg(segmento(0xe1, s)))?.bytes, jpeg());
  });

  it("numa PNG saem os textos, o eXIf e o que vem depois do fim", () => {
    const s = texto(SEGREDO);
    for (const suja of [png(chunk("eXIf", s)), png(chunk("tEXt", s)), png(chunk("iCCP", s)), png([], s)]) {
      const limpa = limparMetadados(suja);
      assert.equal(limpa?.contentType, "image/png");
      assert.deepEqual(limpa?.bytes, png());
    }
  });

  it("o que nao se percorre ate ao fim, ou tem bytes a mais, nao se guarda", () => {
    const s = texto(SEGREDO);
    const inteira = jpeg();
    for (const [nome, corpo] of Object.entries({
      webp: Uint8Array.from(texto("RIFF....WEBPVP8 ")),
      vazia: new Uint8Array(),
      sem_fim: inteira.subarray(0, inteira.length - 2),
      tabela_com_bytes_a_mais: jpeg(segmento(0xdb, [0, ...Array<number>(64).fill(1), ...s])),
      comprimento_impossivel: Uint8Array.from([0xff, 0xd8, 0xff, 0xe1, 0xff, 0xff, 1]),
      png_cortada: png().subarray(0, 30),
      png_com_ihdr_errado: png(chunk("gAMA", s)),
    })) {
      assert.equal(limparMetadados(corpo), null, nome);
    }
  });
});
