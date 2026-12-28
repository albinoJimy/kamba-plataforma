/**
 * A cópia dos ficheiros para outro sítio, e o restauro (KAM-568).
 *
 * ```text
 * origem  t/{tenant}/{classe}/{aaaa}/{mm}/{uuid}          o SeaweedFS do servidor
 * cópia   ficheiros/{início do ciclo}/{hmac da chave}     o fornecedor; cifrado antes de sair daqui
 * ```
 *
 * **Quem escreve não apaga.** As credenciais do servidor só acrescentam, e quem leva o servidor não leva a cópia.
 * Então o que se apagou na origem só sai da cópia porque o destino apaga sozinho tudo o que tenha mais de
 * `RETENCAO_DA_COPIA_DIAS`. E para que essa regra não apague o que está vivo, cada ciclo copia tudo outra vez:
 * o que existe tem sempre uma cópia com menos de um ciclo, e o que deixou de existir não ganha mais nenhuma.
 *
 * Isto atravessa tenants, e por isso fala com os motores e não com a porta. Não sai pelo índice do módulo:
 * só um processo de operação o importa. **Ainda nenhum o faz**: falta o fornecedor.
 */

import { createCipheriv, createDecipheriv, createHmac, hkdfSync, randomBytes } from "node:crypto";

import { partesDaChave } from "./chave.ts";
import { META_RETAIN_UNTIL } from "./guarda.ts";
import type { InfoBruta, Motor } from "./motor.ts";
import { ObjectoInexistenteError } from "./port.ts";

const DIA_MS = 86_400_000;

/** O destino apaga o que passar disto. O prazo da cópia da base (`infra/backup/cobertura.yaml`). */
export const RETENCAO_DA_COPIA_DIAS = 35;

/** De quantos em quantos dias se copia tudo de novo. Parada, a cópia aguenta 21 dias sem perder nada. ***Proposta***. */
export const CICLO_DA_COPIA_DIAS = 14;

/** O que se apaga em menos disto não se copia: a voz e as exportações ficariam lá 35 dias. ***Proposta***. */
export const PRAZO_MINIMO_MS = 72 * 3_600_000;

const PREFIXO = "ficheiros/";
const FORMATO = Buffer.from("KFC1");
const SAL = 32;
const NONCE = 12;
const TAG = 16;
const CABECA = FORMATO.length + SAL + NONCE + TAG;

/** shortcut: uma listagem inteira em memória, até um milhão de objectos; revê-se quando `listados` passar de metade. */
const MAXIMO_LISTADO = 1_000_000;

export class CopiaIlegivelError extends Error {
  override readonly name = "CopiaIlegivelError";
  constructor() {
    super("um ficheiro da cópia não abre com esta chave, ou foi alterado");
  }
}

/** A chave da cópia: 32 octetos em hexadecimal, própria, e nunca a `storage_sse_kek`. */
export function lerChaveDaCopia(hex: string): Buffer {
  if (!/^[0-9a-f]{64}$/.test(hex)) throw new RangeError("a chave da cópia são 32 octetos em 64 caracteres hexadecimais");
  return Buffer.from(hex, "hex");
}

function derivar(chave: Buffer, sal: Uint8Array, uso: string): Buffer {
  return Buffer.from(hkdfSync("sha256", chave, sal, `kamba/copia/${uso}`, 32));
}

/** `ficheiros/{início do ciclo}/`, contado do dia zero do relógio: dois processos chegam ao mesmo. */
function prefixoDoCiclo(agora: Date): string {
  const ciclo = CICLO_DA_COPIA_DIAS * DIA_MS;
  return `${PREFIXO}${new Date(Math.floor(agora.getTime() / ciclo) * ciclo).toISOString().slice(0, 10)}/`;
}

/** O nome na cópia não diz a loja nem a classe a quem só vê o destino. */
function nomeNaCopia(chave: Buffer, original: string): string {
  return createHmac("sha256", derivar(chave, Buffer.alloc(0), "nome")).update(original).digest("hex");
}

interface Etiqueta {
  readonly chave: string;
  readonly contentType: string;
  readonly metadados: Readonly<Record<string, string>>;
}

// shortcut: cada ficheiro vai inteiro em memória, até aos 100 MB da Meta; revê-se se entrar vídeo maior.
function fechar(chave: Buffer, nome: string, etiqueta: Etiqueta, corpo: Uint8Array): Buffer {
  const sal = randomBytes(SAL);
  const nonce = randomBytes(NONCE);
  const cifra = createCipheriv("aes-256-gcm", derivar(chave, sal, "ficheiro"), nonce);
  cifra.setAAD(Buffer.from(nome));
  const rotulo = Buffer.from(JSON.stringify(etiqueta));
  const tamanho = Buffer.alloc(4);
  tamanho.writeUInt32BE(rotulo.length);
  const cifrado = [cifra.update(tamanho), cifra.update(rotulo), cifra.update(corpo), cifra.final()];
  return Buffer.concat([FORMATO, sal, nonce, cifra.getAuthTag(), ...cifrado]);
}

function abrir(chave: Buffer, nome: string, fechado: Buffer): { readonly etiqueta: Etiqueta; readonly corpo: Buffer } {
  try {
    if (!fechado.subarray(0, FORMATO.length).equals(FORMATO)) throw new CopiaIlegivelError();
    const sal = fechado.subarray(FORMATO.length, FORMATO.length + SAL);
    const nonce = fechado.subarray(FORMATO.length + SAL, CABECA - TAG);
    const cifra = createDecipheriv("aes-256-gcm", derivar(chave, sal, "ficheiro"), nonce, { authTagLength: TAG });
    cifra.setAAD(Buffer.from(nome));
    cifra.setAuthTag(fechado.subarray(CABECA - TAG, CABECA));
    const claro = Buffer.concat([cifra.update(fechado.subarray(CABECA)), cifra.final()]);
    const fim = 4 + claro.readUInt32BE(0);
    return { etiqueta: JSON.parse(claro.subarray(4, fim).toString("utf8")) as Etiqueta, corpo: claro.subarray(fim) };
  } catch {
    throw new CopiaIlegivelError();
  }
}

async function inteiro(corpo: AsyncIterable<Uint8Array>): Promise<Buffer> {
  const blocos: Uint8Array[] = [];
  for await (const bloco of corpo) blocos.push(bloco);
  return Buffer.concat(blocos);
}

async function* umSo(bytes: Uint8Array): AsyncIterable<Uint8Array> {
  yield bytes;
}

async function listar(motor: Motor, prefixo: string): Promise<readonly string[]> {
  const { itens, truncada } = await motor.list(prefixo, MAXIMO_LISTADO);
  if (truncada) throw new RangeError(`mais de ${MAXIMO_LISTADO} objectos: a lista não se corta em silêncio`);
  return itens.map((i) => i.chave);
}

/** Um prazo ilegível não é um prazo curto: copia-se e restaura-se. */
function apagaSeAntesDe(info: Pick<InfoBruta, "metadados">, instante: number): boolean {
  return Date.parse(info.metadados[META_RETAIN_UNTIL] ?? "") <= instante;
}

export interface VoltaDaCopia {
  readonly listados: number;
  readonly copiados: number;
  /** Já estavam na cópia deste ciclo. */
  readonly presentes: number;
  /** Apagam-se em menos de `PRAZO_MINIMO_MS`, ou apagaram-se durante a volta. */
  readonly deFora: number;
  /** Não se leram ou não se escreveram. A volta seguinte tenta outra vez. */
  readonly falhados: number;
}

/**
 * Uma volta: copia o que ainda não está no ciclo corrente. Interrompida, a seguinte continua de onde ficou, porque
 * o que já está no destino é o único estado. Uma chave da origem não muda de conteúdo: cada `put` cunha um UUID.
 */
export async function copiarFicheiros(o: {
  readonly origem: Motor;
  readonly copia: Motor;
  readonly chave: Buffer;
  readonly agora: Date;
}): Promise<VoltaDaCopia> {
  const prefixo = prefixoDoCiclo(o.agora);
  const originais = await listar(o.origem, "t/");
  const feitos = new Set(await listar(o.copia, prefixo));
  let [copiados, presentes, deFora, falhados] = [0, 0, 0, 0];
  for (const original of originais) {
    const nome = prefixo + nomeNaCopia(o.chave, original);
    if (feitos.has(nome)) {
      presentes += 1;
      continue;
    }
    try {
      const info = await o.origem.head(original);
      if (apagaSeAntesDe(info, o.agora.getTime() + PRAZO_MINIMO_MS)) {
        deFora += 1;
        continue;
      }
      const corpo = await inteiro(await o.origem.get(original));
      if (corpo.length !== info.tamanho) throw new RangeError("a leitura veio incompleta");
      const etiqueta = { chave: original, contentType: info.contentType, metadados: info.metadados };
      const fechado = fechar(o.chave, nome, etiqueta, corpo);
      await o.copia.put(nome, umSo(fechado), { contentType: "application/octet-stream", metadados: {} });
      copiados += 1;
    } catch (erro) {
      if (erro instanceof ObjectoInexistenteError) deFora += 1;
      else falhados += 1;
    }
  }
  return { listados: originais.length, copiados, presentes, deFora, falhados };
}

export interface Restauro {
  readonly restaurados: number;
  /** O prazo deles passou desde a cópia. */
  readonly vencidos: number;
  /** Nomes na cópia de que nenhum ciclo abriu. Um restauro com isto acima de zero não está completo. */
  readonly ilegiveis: readonly string[];
}

/**
 * Repõe num servidor vazio a cópia mais recente de cada ficheiro. O que não abre num ciclo procura-se no anterior.
 *
 * **Volta também o que se apagou nos últimos 35 dias**, porque a cópia não sabe porque é que um ficheiro deixou de
 * estar na origem. Quem restaura volta a correr a purga e as eliminações a pedido, como na base.
 */
export async function restaurarFicheiros(o: {
  readonly copia: Motor;
  readonly destino: Motor;
  readonly chave: Buffer;
  readonly agora: Date;
}): Promise<Restauro> {
  const nomes = [...(await listar(o.copia, PREFIXO))].sort().reverse();
  const vistos = new Set<string>();
  const ilegiveis = new Map<string, string>();
  let [restaurados, vencidos] = [0, 0];
  for (const nome of nomes) {
    const curto = nome.slice(nome.lastIndexOf("/") + 1);
    if (vistos.has(curto)) continue;
    let aberto: ReturnType<typeof abrir>;
    try {
      aberto = abrir(o.chave, nome, await inteiro(await o.copia.get(nome)));
      partesDaChave(aberto.etiqueta.chave);
    } catch (erro) {
      // Só o que não abre se salta. Um destino que não responde pára o restauro.
      if (!(erro instanceof CopiaIlegivelError)) throw erro;
      ilegiveis.set(curto, nome);
      continue;
    }
    vistos.add(curto);
    ilegiveis.delete(curto);
    const { etiqueta, corpo } = aberto;
    if (apagaSeAntesDe(etiqueta, o.agora.getTime())) {
      vencidos += 1;
      continue;
    }
    await o.destino.put(etiqueta.chave, umSo(corpo), etiqueta);
    restaurados += 1;
  }
  return { restaurados, vencidos, ilegiveis: [...ilegiveis.values()] };
}
