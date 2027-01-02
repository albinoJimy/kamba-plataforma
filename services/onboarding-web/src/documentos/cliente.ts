/**
 * O lado público dos documentos de uma loja nova: fala com o lote, e não decide nada (KAM-531).
 *
 * O `onboarding-web` é o processo da internet. Recebe o ficheiro e passa-o; não o abre, não o guarda, e
 * não tem a chave que o cifra nem a ligação que aprova um registo. O que devolve ao dono é o que o lote
 * disse, conferido contra as listas fechadas daqui.
 */

import type { TipoDeDocumento } from "@kamba/core-ts/kyc";
import { TIPOS_DE_DOCUMENTO } from "@kamba/core-ts/kyc";
import { MOTIVOS_PUBLICOS } from "@kamba/core-ts/revisao";

import { ETAPAS_DO_REGISTO, type EstadoDoRegisto } from "../lote/documentos/estado.ts";
import { CABECALHO_DO_DOCUMENTO, CABECALHO_DO_REGISTO, PREFIXO_DOS_DOCUMENTOS } from "../lote/documentos/rotas.ts";
import type { RecusaDoFicheiro } from "../lote/documentos/servico.ts";
import { CABECALHO_DO_LOTE } from "../lote/interno.ts";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const ESTADOS = ["em_falta", "repetir", "pedido", "recebido"];
const RECUSAS: readonly RecusaDoFicheiro[] = [
  "caso", "formato", "tamanho", "paginas", "antivirus", "ja_recebido", "limite", "esgotado", "chega", "ocupado", "mais_tarde", "demora",
];

/** O lote não respondeu, ou respondeu fora do contrato. */
export class DocumentosIndisponiveisError extends Error {
  override readonly name = "DocumentosIndisponiveisError";
  readonly motivo: string;
  constructor(motivo: string) {
    super(`os documentos nao respondem: ${motivo}`);
    this.motivo = motivo;
  }
}

export type RespostaAoDono =
  | { readonly aceite: false; readonly motivo: RecusaDoFicheiro }
  | { readonly aceite: true; readonly legivel: boolean; readonly estado: EstadoDoRegisto };

export interface OpcoesDoClienteDosDocumentos {
  readonly base: string;
  /** Lida a cada pedido: roda. */
  readonly credencial: () => Promise<string>;
  readonly buscar?: typeof fetch;
}

function estadoDe(v: unknown): EstadoDoRegisto {
  const e = v as EstadoDoRegisto | null;
  const bom =
    typeof e === "object" && e !== null && ETAPAS_DO_REGISTO.includes(e.etapa) && typeof e.podeRecorrer === "boolean" &&
    (e.motivo === null || MOTIVOS_PUBLICOS.includes(e.motivo)) &&
    ((e.recurso ?? null) === null || e.recurso === "aceite" || e.recurso === "mantido") &&
    TIPOS_DE_DOCUMENTO.every((t) => ESTADOS.includes(e.documentos?.[t]) &&
      (e.tentativas?.[t] === undefined || (Number.isInteger(e.tentativas[t]) && e.tentativas[t]! >= 0)));
  if (!bom) throw new DocumentosIndisponiveisError("estado fora do contrato");
  return {
    etapa: e.etapa,
    documentos: Object.fromEntries(TIPOS_DE_DOCUMENTO.map((t) => [t, e.documentos[t]])) as EstadoDoRegisto["documentos"],
    // Um lote de antes do KAM-690 não as diz, e a página cala-se.
    tentativas: Object.fromEntries(TIPOS_DE_DOCUMENTO.flatMap((t) => (e.tentativas?.[t] === undefined ? [] : [[t, e.tentativas[t]]]))),
    motivo: e.motivo,
    podeRecorrer: e.podeRecorrer,
    recurso: e.recurso ?? null,
  };
}

export class ClienteDosDocumentos {
  readonly #o: OpcoesDoClienteDosDocumentos;

  constructor(opcoes: OpcoesDoClienteDosDocumentos) {
    this.#o = opcoes;
  }

  async estado(onboardingId: string): Promise<EstadoDoRegisto> {
    return estadoDe(await this.#json(await this.#pedir("estado", { [CABECALHO_DO_REGISTO]: onboardingId }, null, 15_000)));
  }

  /** Noventa segundos: o antivírus, o conversor e a leitura das páginas, com a vez de outros pelo meio. *Proposta*. */
  async enviar(onboardingId: string, tipo: TipoDeDocumento, bytes: Uint8Array): Promise<RespostaAoDono> {
    let r: Response;
    try {
      r = await this.#pedir(
        "enviar",
        { [CABECALHO_DO_REGISTO]: onboardingId, [CABECALHO_DO_DOCUMENTO]: tipo, "content-type": "application/octet-stream" },
        bytes,
        90_000,
      );
    } catch (erro) {
      // O lote pode ainda estar a ler, e acabar por guardar: dizer «não ficou guardado» podia ser falso.
      if (erro instanceof DocumentosIndisponiveisError && erro.motivo === "TimeoutError") return { aceite: false, motivo: "demora" };
      throw erro;
    }
    const j = (await this.#json(r)) as { aceite?: unknown; motivo?: unknown; legivel?: unknown; estado?: unknown };
    if (j.aceite === true) return { aceite: true, legivel: j.legivel === true, estado: estadoDe(j.estado) };
    const motivo = RECUSAS.find((m) => m === j.motivo);
    if (j.aceite !== false || motivo === undefined) throw new DocumentosIndisponiveisError("resposta fora do contrato");
    return { aceite: false, motivo };
  }

  async recorrer(onboardingId: string): Promise<boolean> {
    const j = await this.#json(await this.#pedir("recorrer", { [CABECALHO_DO_REGISTO]: onboardingId }, null, 15_000));
    return (j as { aberto?: unknown }).aberto === true;
  }

  /** O registo recusado de que quem tem este NIF ainda pode recorrer. Vai o HMAC, e não o NIF. */
  async recusado(nifHmacs: readonly string[]): Promise<string | null> {
    return this.#registoDoNif("recusado", nifHmacs);
  }

  /** O registo a que este NIF pertence, vivo ou não. */
  async ultimo(nifHmacs: readonly string[]): Promise<string | null> {
    return this.#registoDoNif("ultimo", nifHmacs);
  }

  async #registoDoNif(operacao: "recusado" | "ultimo", nifHmacs: readonly string[]): Promise<string | null> {
    const r = await this.#pedir(operacao, { "content-type": "application/json" }, JSON.stringify({ nif: nifHmacs }), 10_000);
    const registo = ((await this.#json(r)) as { registo?: unknown } | null)?.registo;
    if (registo === null) return null;
    if (typeof registo !== "string" || !UUID.test(registo)) throw new DocumentosIndisponiveisError("resposta fora do contrato");
    return registo;
  }

  /** As páginas de um documento, tal como o lote as empacotou. `null` se a chave não serve. */
  async abrir(chave: string): Promise<Response | null> {
    const r = await this.#pedir("abrir", { "content-type": "application/json" }, JSON.stringify({ chave }), 60_000);
    if (r.status === 404) return null;
    if (r.status !== 200) throw new DocumentosIndisponiveisError(`http_${r.status}`);
    return r;
  }

  async #json(r: Response): Promise<unknown> {
    if (r.status !== 200) throw new DocumentosIndisponiveisError(`http_${r.status}`);
    return r.json().catch(() => null);
  }

  async #pedir(operacao: string, cabecalhos: Record<string, string>, corpo: Uint8Array | string | null, tectoMs: number): Promise<Response> {
    try {
      return await (this.#o.buscar ?? fetch)(`${this.#o.base}${PREFIXO_DOS_DOCUMENTOS}/${operacao}`, {
        method: "POST",
        headers: { ...cabecalhos, [CABECALHO_DO_LOTE]: await this.#o.credencial() },
        body: corpo === null || typeof corpo === "string" ? corpo : new Uint8Array(corpo),
        redirect: "error",
        signal: AbortSignal.timeout(tectoMs),
      });
    } catch (erro) {
      throw new DocumentosIndisponiveisError(erro instanceof Error ? erro.name : "desconhecido");
    }
  }
}
