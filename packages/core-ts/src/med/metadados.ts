/**
 * Tirar o EXIF, o GPS e o resto dos metadados à imagem de um cliente (KAM-384).
 *
 * É o `limpar_metadados` de `libs/py-core/src/kamba_core/catalogo/exif.py` (KAM-049), com as
 * mesmas regras, no processo que recebe a imagem: a do cliente limpa-se **antes** de se guardar,
 * e a do dono continua a limpar-se antes de sair para o modelo. As duas versões têm de aceitar e
 * recusar o mesmo; o porquê de cada segmento está escrito lá.
 *
 * Lista branca por marcador **e por conteúdo**: fica só o que é preciso para descodificar a
 * imagem, com o comprimento exacto da sua estrutura, e sai tudo o que vem depois do fim dela. Uma
 * imagem que não se percorre até ao fim, ou que não é JPEG nem PNG, dá `null` e não se guarda.
 *
 * Não tira o que está nos píxeis: um rosto, uma matrícula, um número escrito num papel.
 */

export interface ImagemLimpa {
  readonly bytes: Uint8Array;
  /** O tipo que os bytes dizem, e não o que a resposta anunciou. */
  readonly contentType: "image/jpeg" | "image/png";
}

const ASSINATURA_PNG = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a];
const DHT = 0xc4;
const DAC = 0xcc;
const EOI = 0xd9;
const SOS = 0xda;
const DQT = 0xdb;
const DNL = 0xdc;
const DRI = 0xdd;
const APP0 = 0xe0;
const APP14 = 0xee;
const JFIF = [0x4a, 0x46, 0x49, 0x46, 0x00];
const ADOBE = [0x41, 0x64, 0x6f, 0x62, 0x65];
const TAMANHO_DO_ADOBE = 12;

/** Os *chunks* PNG que ficam, com os comprimentos que podem ter (`null`: livre). */
const PNG_FICAM: ReadonlyMap<string, readonly number[] | null> = new Map([
  ["IHDR", [13]],
  ["PLTE", null],
  ["IDAT", null],
  ["IEND", [0]],
  ["tRNS", null],
  ["gAMA", [4]],
  ["cHRM", [32]],
  ["sRGB", [1]],
  ["sBIT", [1, 2, 3, 4]],
  ["pHYs", [9]],
  ["bKGD", [1, 2, 6]],
]);

/** A imagem sem metadados, ou `null` se não for uma JPEG ou PNG inteira. */
export function limparMetadados(corpo: Uint8Array): ImagemLimpa | null {
  if (comeca(corpo, [0xff, 0xd8])) {
    const bytes = limparJpeg(corpo);
    return bytes === null ? null : { bytes, contentType: "image/jpeg" };
  }
  if (comeca(corpo, ASSINATURA_PNG)) {
    const bytes = limparPng(corpo);
    return bytes === null ? null : { bytes, contentType: "image/png" };
  }
  return null;
}

function comeca(corpo: Uint8Array, prefixo: readonly number[]): boolean {
  return corpo.length >= prefixo.length && prefixo.every((byte, i) => corpo[i] === byte);
}

function eSof(marcador: number): boolean {
  // Entre `C0` e `CF`, menos o DHT, o JPG (reservado) e o DAC.
  return marcador >= 0xc0 && marcador <= 0xcf && marcador !== DHT && marcador !== 0xc8 && marcador !== DAC;
}

/** RSTn e TEM: marcadores sem comprimento. */
function semCorpo(marcador: number): boolean {
  return (marcador >= 0xd0 && marcador <= 0xd7) || marcador === 0x01;
}

function limparJpeg(corpo: Uint8Array): Uint8Array | null {
  const fim = corpo.length;
  const partes: Uint8Array[] = [corpo.subarray(0, 2)];
  let i = 2;
  for (;;) {
    if (corpo[i] !== 0xff) return null;
    while (i < fim && corpo[i] === 0xff) i += 1; // os `FF` a mais são enchimento
    const marcador = corpo[i];
    if (marcador === undefined) return null;
    i += 1;
    if (marcador === EOI) {
      partes.push(Uint8Array.of(0xff, EOI));
      return juntar(partes);
    }
    if (semCorpo(marcador)) {
      partes.push(Uint8Array.of(0xff, marcador));
      continue;
    }
    if (i + 2 > fim) return null;
    const comprimento = (corpo[i]! << 8) | corpo[i + 1]!;
    if (comprimento < 2 || i + comprimento > fim) return null;
    const segmento = corpo.subarray(i + 2, i + comprimento);
    i += comprimento;
    const inicioDosDados = i;
    if (marcador === SOS) {
      // Os dados entrópicos: até ao marcador que não seja `FF 00`, RSTn nem enchimento.
      for (;;) {
        if (i >= fim) return null;
        if (corpo[i] !== 0xff || i + 1 >= fim) {
          i += 1;
          continue;
        }
        const seguinte = corpo[i + 1]!;
        if (seguinte === 0x00 || (seguinte >= 0xd0 && seguinte <= 0xd7)) i += 2;
        else if (seguinte === 0xff) i += 1;
        else break;
      }
    }
    if (eEstrutural(marcador)) {
      if (!formaExacta(marcador, segmento)) return null;
      partes.push(cabecalho(marcador, segmento.length), segmento, corpo.subarray(inicioDosDados, i));
    } else if (marcador === APP0 && comeca(segmento, JFIF) && segmento.length >= 12) {
      // Reescrito: versão, unidades e densidades, com a miniatura a zero.
      partes.push(cabecalho(APP0, 14), segmento.subarray(0, 12), Uint8Array.of(0, 0));
    } else if (marcador === APP14 && comeca(segmento, ADOBE) && segmento.length === TAMANHO_DO_ADOBE) {
      partes.push(cabecalho(APP14, segmento.length), segmento);
    }
    // Tudo o resto sai: os outros APPn (EXIF, GPS, XMP, IPTC, ICC), o COM e o que não se conhece.
  }
}

function eEstrutural(marcador: number): boolean {
  return eSof(marcador) || [DHT, DAC, DQT, DNL, DRI, SOS].includes(marcador);
}

/** O segmento tem o comprimento exacto que a sua estrutura dá. */
function formaExacta(marcador: number, segmento: Uint8Array): boolean {
  const n = segmento.length;
  if (eSof(marcador)) return n >= 6 && n === 6 + 3 * segmento[5]!;
  if (marcador === SOS) return n >= 1 && n === 4 + 2 * segmento[0]!;
  if (marcador === DRI || marcador === DNL) return n === 2;
  if (marcador === DAC) return n > 0 && n % 2 === 0;
  let i = 0;
  while (i < n) {
    if (marcador === DQT) {
      i += 1 + 64 * (1 + (segmento[i]! >> 4));
    } else {
      if (i + 17 > n) return false;
      let codigos = 0;
      for (let k = i + 1; k < i + 17; k += 1) codigos += segmento[k]!;
      i += 17 + codigos;
    }
  }
  return n > 0 && i === n;
}

function cabecalho(marcador: number, tamanho: number): Uint8Array {
  const comprimento = tamanho + 2;
  return Uint8Array.of(0xff, marcador, comprimento >> 8, comprimento & 0xff);
}

function limparPng(corpo: Uint8Array): Uint8Array | null {
  const vista = new DataView(corpo.buffer, corpo.byteOffset, corpo.byteLength);
  const partes: Uint8Array[] = [corpo.subarray(0, ASSINATURA_PNG.length)];
  let i = ASSINATURA_PNG.length;
  for (;;) {
    if (i + 8 > corpo.length) return null;
    const comprimento = vista.getUint32(i);
    const tipo = String.fromCharCode(...corpo.subarray(i + 4, i + 8));
    const fim = i + 12 + comprimento;
    if (fim > corpo.length) return null;
    const tamanhos = PNG_FICAM.get(tipo);
    if (tamanhos !== undefined) {
      if (tamanhos !== null && !tamanhos.includes(comprimento)) return null;
      partes.push(corpo.subarray(i, fim));
    }
    if (tipo === "IEND") return juntar(partes); // o que vem depois do IEND sai
    i = fim;
  }
}

function juntar(partes: readonly Uint8Array[]): Uint8Array {
  const total = new Uint8Array(partes.reduce((soma, parte) => soma + parte.length, 0));
  let posicao = 0;
  for (const parte of partes) {
    total.set(parte, posicao);
    posicao += parte.length;
  }
  return total;
}
