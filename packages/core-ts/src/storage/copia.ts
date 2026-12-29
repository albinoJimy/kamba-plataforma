/**
 * A cópia dos ficheiros para outro sítio, e o restauro (KAM-568).
 *
 * ```text
 * origem  t/{tenant}/{classe}/{aaaa}/{mm}/{uuid}          o SeaweedFS do servidor
 * cópia   ficheiros/{início do ciclo}/{hmac da chave}     o fornecedor; cifrado antes de sair daqui
 * ```
 *
 * **Quem escreve não apaga.** As credenciais do servidor só acrescentam, e quem leva o servidor não leva a cópia.
 * **Quem leva também a chave da cópia pode ocupar os nomes dos ciclos seguintes**, e aí só o alerta o mostra.
 * Então o que se apagou na origem só sai da cópia porque o destino apaga sozinho tudo o que tenha mais de
 * `RETENCAO_DA_COPIA_DIAS`. E para que essa regra não apague o que está vivo, cada ciclo copia tudo outra vez:
 * o que existe tem sempre uma cópia com menos de um ciclo, e o que deixou de existir não ganha mais nenhuma.
 *
 * Isto atravessa tenants, e por isso fala com os motores e não com a porta. Não sai pelo índice do módulo:
 * só um processo de operação o importa. **Ainda nenhum o faz**: falta o fornecedor.
 */

import { createCipheriv, createDecipheriv, createHmac, hkdfSync, randomBytes } from "node:crypto";

import type { InfoBruta, Motor } from "./motor.ts";
import { ObjectoInexistenteError } from "./port.ts";

const DIA_MS = 86_400_000;

/** O destino apaga o que passar disto. O prazo da cópia da base (`infra/backup/cobertura.yaml`). */
export const RETENCAO_DA_COPIA_DIAS = 35;

/** De quantos em quantos dias se copia tudo de novo. Parada, a cópia aguenta 21 dias sem perder nada. ***Proposta***. */
export const CICLO_DA_COPIA_DIAS = 14;

/**
 * As classes que não se copiam: a voz apaga-se em 24 horas e as exportações dos dados saem outra vez da base; na
 * cópia ficavam 35 dias. Decide a classe e não o prazo, porque um prazo vencido pode ser uma retenção legal.
 * ***Proposta***.
 */
export const CLASSES_DE_FORA: ReadonlySet<string> = new Set(["media_audio", "dsar"]);

const PREFIXO = "ficheiros/";
const FORMATO = Buffer.from("KFC1");
const SAL = 32;
const NONCE = 12;
const TAG = 16;
const CABECA = FORMATO.length + SAL + NONCE + TAG;

/** Até onde o restauro procura ciclos, a contar de hoje: um ano. O destino só devia ter três. */
const CICLOS_PROCURADOS = 26;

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
function prefixoDoCiclo(agora: Date, salto = 0): string {
  const ciclo = CICLO_DA_COPIA_DIAS * DIA_MS;
  return `${PREFIXO}${new Date((Math.floor(agora.getTime() / ciclo) + salto) * ciclo).toISOString().slice(0, 10)}/`;
}

/**
 * O nome não diz a loja nem a classe, e muda em cada ciclo: sem a chave não se adivinha o nome seguinte, nem se
 * segue um ficheiro de ciclo em ciclo. O número de ficheiros, o tamanho e a hora vêem-se.
 */
function nomeNaCopia(chave: Buffer, prefixo: string): (original: string) => string {
  const derivada = derivar(chave, Buffer.alloc(0), "nome");
  return (original) => prefixo + createHmac("sha256", derivada).update(prefixo + original).digest("hex");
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

export interface VoltaDaCopia {
  readonly listados: number;
  readonly copiados: number;
  /** Já estavam na cópia deste ciclo. */
  readonly presentes: number;
  /** São de uma classe que não se copia, ou apagaram-se durante a volta. */
  readonly deFora: number;
  /** As chaves que não se leram ou não se escreveram; a volta seguinte tenta outra vez. Levam a loja: não são para métricas. */
  readonly falhados: readonly string[];
  /** O início do ciclo mais antigo que o destino ainda guarda. Com mais de 49 dias, ele não está a apagar. */
  readonly cicloMaisAntigo: string | null;
}

/**
 * Uma volta: copia o que ainda não está no ciclo corrente, a começar pelo que ainda não tem cópia nenhuma.
 * Interrompida, a seguinte continua de onde ficou, porque o que já está no destino é o único estado. Uma chave da
 * origem não muda de conteúdo: cada `put` cunha um UUID.
 */
export async function copiarFicheiros(o: {
  readonly origem: Motor;
  readonly copia: Motor;
  readonly chave: Buffer;
  readonly agora: Date;
}): Promise<VoltaDaCopia> {
  const prefixos = [prefixoDoCiclo(o.agora), prefixoDoCiclo(o.agora, -1)] as const;
  const [nome, nomeAnterior] = [nomeNaCopia(o.chave, prefixos[0]), nomeNaCopia(o.chave, prefixos[1])];
  const originais = await listar(o.origem, "t/");
  const feitos = new Set(await listar(o.copia, prefixos[0]));
  const antes = new Set(await listar(o.copia, prefixos[1]));
  const maisAntigo = (await o.copia.list(PREFIXO, 1)).itens[0]?.chave.split("/")[1] ?? null;
  const falhados: string[] = [];
  let [copiados, presentes, deFora] = [0, 0, 0];
  const [novos, outraVez]: [string[], string[]] = [[], []];
  for (const original of originais) {
    if (CLASSES_DE_FORA.has(original.split("/")[2] ?? "")) deFora += 1;
    else if (feitos.has(nome(original))) presentes += 1;
    else (antes.has(nomeAnterior(original)) ? outraVez : novos).push(original);
  }
  for (const original of [...novos, ...outraVez]) {
    try {
      const lido = await lerDaOrigem(o.origem, original);
      if (lido === null) {
        deFora += 1;
        continue;
      }
      const fechado = fechar(o.chave, nome(original), lido.etiqueta, lido.corpo);
      await o.copia.put(nome(original), umSo(fechado), { contentType: "application/octet-stream", metadados: {} });
      copiados += 1;
    } catch {
      falhados.push(original);
    }
  }
  return { listados: originais.length, copiados, presentes, deFora, falhados, cicloMaisAntigo: maisAntigo };
}

/** `null` se se apagou entretanto. Só a origem o pode dizer: um 404 do destino é uma falha. */
async function lerDaOrigem(origem: Motor, original: string): Promise<{ readonly etiqueta: Etiqueta; readonly corpo: Buffer } | null> {
  let info: InfoBruta;
  let corpo: Buffer;
  try {
    info = await origem.head(original);
    corpo = await inteiro(await origem.get(original));
  } catch (erro) {
    if (erro instanceof ObjectoInexistenteError) return null;
    throw erro;
  }
  if (corpo.length !== info.tamanho) throw new RangeError("a leitura veio incompleta");
  return { etiqueta: { chave: original, contentType: info.contentType, metadados: info.metadados }, corpo };
}

export interface Restauro {
  readonly restaurados: number;
  /**
   * Nomes na cópia que não abrem, e que nenhum ciclo mais antigo substituiu. **Vazio não prova que está completo**:
   * o que o destino perdeu não aparece aqui. Só o prova a comparação com os registos da base.
   */
  readonly ilegiveis: readonly string[];
}

/**
 * Repõe num servidor vazio a cópia mais recente de cada ficheiro, ciclo a ciclo. O que não abre num procura-se no anterior.
 *
 * **Volta também o que se apagou nos últimos 35 dias**, porque a cópia não sabe porque é que um ficheiro deixou de
 * estar na origem. A purga não chega para o apagar outra vez: ela parte da base, e a linha também já lá não está.
 * Quem restaura tem de apagar todo o objecto que nenhuma linha da base refira. O que tem o prazo vencido repõe-se,
 * e decide a purga, que conhece as retenções legais.
 */
export async function restaurarFicheiros(o: {
  readonly copia: Motor;
  readonly destino: Motor;
  readonly chave: Buffer;
  readonly agora: Date;
}): Promise<Restauro> {
  const repostos: string[] = [];
  const ilegiveis = new Set<string>();
  const recentes: ((original: string) => string)[] = [];
  // Começa no ciclo seguinte: o relógio desta máquina pode estar atrasado.
  for (let salto = 1; salto > -CICLOS_PROCURADOS; salto -= 1) {
    const prefixo = prefixoDoCiclo(o.agora, salto);
    const nome = nomeNaCopia(o.chave, prefixo);
    const nomes = await listar(o.copia, prefixo);
    if (nomes.length === 0) continue;
    const jaRepostos = new Set(repostos.map(nome));
    for (const n of nomes) {
      if (jaRepostos.has(n)) continue;
      let aberto: ReturnType<typeof abrir>;
      try {
        aberto = abrir(o.chave, n, await inteiro(await o.copia.get(n)));
      } catch (erro) {
        // Só o que não abre se salta. Um destino que não responde pára o restauro.
        if (!(erro instanceof CopiaIlegivelError)) throw erro;
        ilegiveis.add(n);
        continue;
      }
      const { etiqueta, corpo } = aberto;
      await o.destino.put(etiqueta.chave, umSo(corpo), etiqueta);
      repostos.push(etiqueta.chave);
      for (const recente of recentes) ilegiveis.delete(recente(etiqueta.chave));
    }
    recentes.push(nome);
  }
  return { restaurados: repostos.length, ilegiveis: [...ilegiveis] };
}
