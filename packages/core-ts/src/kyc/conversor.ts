/**
 * O cliente do conversor isolado (KAM-531): o `kamba_agr.conversor`, que abre o PDF, o JPEG e o PNG
 * do dono num processo sem rede nem segredos e devolve só píxeis cinzentos.
 *
 * O que chega de lá trata-se como vindo do ficheiro: um conversor tomado por um documento malicioso
 * responde o que quiser. Por isso a forma confere-se toda, e nada dela se interpreta além de tamanhos.
 */

import type { Formato, Pagina, Rasterizado, Rasterizador } from "./contrato.ts";
import { softwareDoJpeg } from "./forense.ts";
import { FicheiroInvalidoError } from "./png.ts";
import type { Executor } from "./tesseract.ts";

/** O maior lado de uma página que o conversor devolve. O mesmo número está no `conversor/filho.py`. */
export const LADO_MAXIMO_DA_PAGINA = 3_000;

/** O conversor não respondeu, ou respondeu o que não se reconhece. O documento não entra, e tenta-se mais tarde. */
export class ConversorIndisponivelError extends Error {
  override readonly name = "ConversorIndisponivelError";
  constructor(motivo: string) {
    super(`conversor indisponivel: ${motivo}`);
  }
}

/** O documento tem mais páginas do que as aceites: abriu-se, e o dono pode mandar outro. */
export class PaginasAMaisError extends Error {
  override readonly name = "PaginasAMaisError";
  constructor() {
    super("documento com paginas a mais");
  }
}

export interface OpcoesDoConversor {
  /** `http://conversor:3018`, sem barra no fim. */
  readonly base: string;
  readonly paginasMaximas: number;
  /** Acima dos 25 s que o conversor dá a cada ficheiro, para ele ter tempo de o dizer. */
  readonly tempoMs?: number;
  readonly buscar?: typeof fetch;
}

/** Lê `[4 octetos: tamanho do cabeçalho][JSON][píxeis de todas as páginas]`. */
export function paginasDe(corpo: Uint8Array, maximo: number): Rasterizado {
  const errado = (): never => {
    throw new ConversorIndisponivelError("resposta nao reconhecida");
  };
  if (corpo.length < 4) return errado();
  const tamanho = new DataView(corpo.buffer, corpo.byteOffset, 4).getUint32(0);
  if (tamanho > 65_536 || corpo.length < 4 + tamanho) return errado();
  let cabeca: unknown;
  try {
    cabeca = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(corpo.subarray(4, 4 + tamanho)));
  } catch {
    return errado();
  }
  const { paginas, software, digital } = (cabeca ?? {}) as { paginas?: unknown; software?: unknown; digital?: unknown };
  if (!Array.isArray(paginas) || paginas.length === 0 || paginas.length > maximo || !Array.isArray(software)) return errado();
  const lidas: Pagina[] = [];
  let onde = 4 + tamanho;
  for (const p of paginas as readonly { largura?: unknown; altura?: unknown }[]) {
    const [largura, altura] = [p?.largura, p?.altura];
    if (!lado(largura) || !lado(altura)) return errado();
    const fim = onde + largura * altura;
    if (fim > corpo.length) return errado();
    lidas.push({ largura, altura, cinzento: corpo.subarray(onde, fim) });
    onde = fim;
  }
  if (onde !== corpo.length) return errado();
  return { paginas: lidas, software: software.filter((s): s is string => typeof s === "string").slice(0, 20), digital: digital === true };
}

function lado(v: unknown): v is number {
  return typeof v === "number" && Number.isInteger(v) && v >= 1 && v <= LADO_MAXIMO_DA_PAGINA;
}

export class ConversorIsolado implements Rasterizador {
  readonly #o: OpcoesDoConversor;

  constructor(opcoes: OpcoesDoConversor) {
    this.#o = opcoes;
  }

  async rasterizar(bytes: Uint8Array, formato: Formato): Promise<Rasterizado> {
    const r = await this.#pedir(`/paginas?formato=${formato}&maximo=${this.#o.paginasMaximas}`, bytes);
    if (r.status === 422 || r.status === 413) {
      const erro = await r.json().then((j) => (j as { erro?: unknown } | null)?.erro, () => null);
      if (erro === "paginas") throw new PaginasAMaisError();
      throw new FicheiroInvalidoError(`o conversor nao abriu o ${formato}`);
    }
    if (r.status !== 200) throw new ConversorIndisponivelError(`HTTP ${r.status}`);
    const lido = paginasDe(await this.#corpo(r), this.#o.paginasMaximas);
    // Os metadados de um JPEG lêem-se aqui também, como no `RasterizadorLocal`: lê-los não descodifica a imagem.
    return formato === "jpeg" ? { ...lido, software: [...lido.software, ...softwareDoJpeg(bytes)] } : lido;
  }

  /** O `Executor` do `MotorTesseract`: a imagem que nós desenhámos, lida pelo tesseract do conversor. */
  readonly tesseract: Executor = async (_programa, _args, entrada) => {
    const r = await this.#pedir("/tsv", entrada);
    // A folha gastou o tempo ou a memória do `tesseract`: é dela, e não da casa. Não se leu nada, e isso é
    // um ilegível, que conta. Dizer «tente mais tarde» deixava o dono a repetir o mesmo ficheiro sem fim.
    if (r.status === 422) return { codigo: 0, saida: "" };
    if (r.status !== 200) throw new ConversorIndisponivelError(`HTTP ${r.status}`);
    return { codigo: 0, saida: new TextDecoder().decode(await this.#corpo(r)) };
  };

  async #corpo(r: Response): Promise<Uint8Array> {
    try {
      return new Uint8Array(await r.arrayBuffer());
    } catch {
      throw new ConversorIndisponivelError("resposta cortada");
    }
  }

  async #pedir(caminho: string, bytes: Uint8Array): Promise<Response> {
    try {
      return await (this.#o.buscar ?? fetch)(`${this.#o.base}${caminho}`, {
        method: "POST",
        headers: { "content-type": "application/octet-stream" },
        body: new Uint8Array(bytes),
        redirect: "error",
        signal: AbortSignal.timeout(this.#o.tempoMs ?? 40_000),
      });
    } catch {
      throw new ConversorIndisponivelError("sem resposta");
    }
  }
}
