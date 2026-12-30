/**
 * As portas do guia que pedem `kamba_batch`, cumpridas pela rota interna do
 * processo de lote (KAM-239; decisão do fundador de 2026-11-22, A).
 *
 *     ListaPeloLote    o `CapacityGate` e as quatro da lista de espera
 *     GatesPeloLote    os dois *gates* do guia
 *     RevisaoPeloLote  o caso `es_falhado` na fila de revisão
 *
 * O `PassoGuiado` e as rotas do guia não mudam: recebem estas em vez dos duplos em
 * memória. **Síncronas, e é o motivo da escolha**: a reserva decide no mesmo pedido
 * se a página abre o popup ou mostra a lista, e o navegador só abre o popup perto
 * do clique.
 *
 * ## O que sai daqui
 *
 * Só o `onboarding_id` do caso da sessão e os campos que cada operação lê — o
 * convite do dono, o *gate*, a cor, o motivo. **Nunca um tenant**: o lote lê-o do
 * caso. A credencial vai no `x-kamba-interno`.
 *
 * ## O que volta, e como se lê
 *
 *     200   a resposta da operação
 *     409   `{ recusa }` da lista: volta a ser a `ListaRecusadaError` do motivo,
 *           que o `comSessao` traduz como traduzia
 *     outro o lote não respondeu como devia: `LoteIndisponivelError`, que o
 *           `comSessao` deixa subir (500). **Falha fechado**: uma reserva que não
 *           se sabe não abre o popup
 *
 * Um tecto de tempo por pedido (`TECTO_DO_LOTE_MS`): o dono está à espera.
 */

import {
  ListaRecusadaError,
  MOTIVOS_DE_RECUSA,
  type MotivoDeRecusa,
  type Posicao,
} from "@kamba/core-ts/capacidade";
import type {
  CapacityGate,
  FilaDeRevisao,
  GateDoEs,
  GatesDoOnboarding,
  MotivoDeFalha,
} from "@kamba/core-ts/guia";

import type { Certificado, RespostaDoPedido, VistaDaSaida } from "@kamba/core-ts/offboarding";

import { CABECALHO_DO_LOTE, CAMINHO_DA_COPIA_INTERNA, CAMINHO_DO_COMPROVATIVO, CAMINHO_DO_ENCERRAMENTO, PREFIXO_DO_GUIA, type OperacaoDoGuia } from "./lote/interno.ts";
import { type LerComprovativo, TIPOS_DO_COMPROVATIVO } from "./lote/comprovativo.ts";
import type { CopiaDosDados, LerCopia } from "./copia/contrato.ts";
import { EstadoDoEncerramentoError } from "./painel/rotas.ts";
import { PREFIXO_DA_SAIDA, SaidaRecusadaError, TECTO_DO_PACOTE_MS, type OperacaoDaSaida, type Saida } from "./saida/contrato.ts";

/** O tecto de cada pedido ao lote, em ms. ***Proposta***: uma operação é uma transacção curta. */
export const TECTO_DO_LOTE_MS = 5_000;

export { TECTO_DO_PACOTE_MS };

/** O tecto de um cancelamento, que chama a Meta uma vez por número. ***Proposta***. */
export const TECTO_DO_CANCELAR_MS = 30_000;

type OperacaoDoLote = OperacaoDoGuia | "encerramento" | "comprovativo" | "copia" | "saida";

/** O lote não respondeu, ou respondeu fora do contrato. Ver a nota do módulo. */
export class LoteIndisponivelError extends Error {
  override readonly name = "LoteIndisponivelError";
  readonly operacao: OperacaoDoLote;

  constructor(operacao: OperacaoDoLote, motivo: string) {
    super(`o lote nao respondeu a ${operacao}: ${motivo}`);
    this.operacao = operacao;
  }
}

/** O que o `ClienteDoLote` precisa. */
export interface OpcoesDoClienteDoLote {
  /** O endereço da rota interna, sem barra final (`http://onboarding-lote-interno:3015`). */
  readonly base: string;
  /** A credencial, lida a cada pedido: roda. */
  readonly credencial: () => Promise<string>;
  /** O `fetch`. Porta para os ensaios. */
  readonly buscar?: typeof fetch;
}

/** O cliente das oito operações. */
export class ClienteDoLote {
  readonly #o: OpcoesDoClienteDoLote;
  readonly #buscar: typeof fetch;

  constructor(o: OpcoesDoClienteDoLote) {
    this.#o = o;
    this.#buscar = o.buscar ?? fetch;
  }

  async chamar(operacao: OperacaoDoGuia, corpo: Record<string, unknown>): Promise<Record<string, unknown>> {
    const { estado, json } = await this.#post(operacao, `${PREFIXO_DO_GUIA}/${operacao}`, corpo);
    if (estado === 409) {
      const motivo = json["recusa"];
      if (typeof motivo === "string" && (MOTIVOS_DE_RECUSA as readonly string[]).includes(motivo)) {
        throw new ListaRecusadaError(motivo as MotivoDeRecusa);
      }
    }
    if (estado !== 200) throw new LoteIndisponivelError(operacao, `http_${estado}`);
    return json;
  }

  /**
   * O pedido de encerramento do titular (KAM-332): o lote abre-o depois de
   * conferir, na base, que as duas provas foram consumidas. Um 409 é o tenant
   * num estado de onde não se encerra; o resto é o lote indisponível.
   */
  async abrirEncerramento(tenantId: string): Promise<RespostaDoPedido> {
    const { estado, json } = await this.#post("encerramento", CAMINHO_DO_ENCERRAMENTO, { tenant_id: tenantId });
    if (estado === 409) throw new EstadoDoEncerramentoError("o tenant nao se encerra neste estado");
    const d0 = typeof json["d0"] === "string" ? new Date(json["d0"]) : null;
    if (estado !== 200 || typeof json["aberto"] !== "boolean" || typeof json["aviso"] !== "string" || d0 === null || Number.isNaN(d0.getTime())) {
      throw new LoteIndisponivelError("encerramento", `http_${estado}`);
    }
    return { aberto: json["aberto"], d0, aviso: json["aviso"] };
  }

  /** O ficheiro que um cliente mandou como comprovativo (KAM-402). `null` se não há nenhum para mostrar. */
  readonly lerComprovativo: LerComprovativo = async (tenantId, orderId, assetId) => {
    const r = await this.#pedir("comprovativo", CAMINHO_DO_COMPROVATIVO, { tenant_id: tenantId, order_id: orderId, asset_id: assetId });
    if (r.status === 404) return null;
    const contentType = r.headers.get("content-type") ?? "";
    if (r.status !== 200 || !TIPOS_DO_COMPROVATIVO.includes(contentType)) throw new LoteIndisponivelError("comprovativo", `http_${r.status}`);
    try {
      return { bytes: new Uint8Array(await r.arrayBuffer()), contentType };
    } catch (erro) {
      throw new LoteIndisponivelError("comprovativo", erro instanceof Error ? erro.name : "desconhecido");
    }
  };

  /** A cópia dos dados de quem tem esta chave (KAM-576). `null` se já não abre. */
  readonly lerCopia: LerCopia = async (chave) => {
    const r = await this.#pedir("copia", CAMINHO_DA_COPIA_INTERNA, { chave });
    if (r.status === 404) return null;
    if (r.status !== 200) throw new LoteIndisponivelError("copia", `http_${r.status}`);
    try {
      return (await r.json()) as CopiaDosDados;
    } catch (erro) {
      throw new LoteIndisponivelError("copia", erro instanceof Error ? erro.name : "desconhecido");
    }
  };

  /** O que o dono vê e pede depois de encerrar (KAM-098). */
  readonly saida: Saida = {
    estado: async (tenantId) => vistaDoJson((await this.#daSaida("estado", { tenant_id: tenantId }))["saida"]),
    cancelar: async (tenantId) => {
      await this.#daSaida("cancelar", { tenant_id: tenantId }, TECTO_DO_CANCELAR_MS);
    },
    gerar: async (tenantId) => {
      await this.#daSaida("gerar", { tenant_id: tenantId });
    },
    pacote: async (tenantId) => {
      const r = await this.#pedir("saida", `${PREFIXO_DA_SAIDA}/pacote`, { tenant_id: tenantId }, TECTO_DO_PACOTE_MS);
      if (r.status === 404) return null;
      if (r.status !== 200 || r.body === null) throw new LoteIndisponivelError("saida", `http_${r.status}`);
      return r.body as ReadableStream<Uint8Array>;
    },
    certificado: async (tenantId) => {
      const c = (await this.#daSaida("certificado", { tenant_id: tenantId }))["certificado"];
      return typeof c === "object" && c !== null ? (c as Certificado) : null;
    },
    entregue: async (tenantId, canal) => {
      await this.#daSaida("entregue", { tenant_id: tenantId, canal });
    },
  };

  async #daSaida(operacao: OperacaoDaSaida, corpo: Record<string, unknown>, tectoMs?: number): Promise<Record<string, unknown>> {
    const { estado, json } = await this.#post("saida", `${PREFIXO_DA_SAIDA}/${operacao}`, corpo, tectoMs);
    if (estado === 409) throw new SaidaRecusadaError(`o lote recusou ${operacao}`);
    if (estado !== 200) throw new LoteIndisponivelError("saida", `http_${estado}`);
    return json;
  }

  async #pedir(operacao: OperacaoDoLote, caminho: string, corpo: Record<string, unknown>, tectoMs = TECTO_DO_LOTE_MS): Promise<Response> {
    try {
      return await this.#buscar(`${this.#o.base}${caminho}`, {
        method: "POST",
        headers: { "content-type": "application/json", [CABECALHO_DO_LOTE]: await this.#o.credencial() },
        body: JSON.stringify(corpo),
        signal: AbortSignal.timeout(tectoMs),
      });
    } catch (erro) {
      throw new LoteIndisponivelError(operacao, erro instanceof Error ? erro.name : "desconhecido");
    }
  }

  async #post(
    operacao: OperacaoDoGuia | "encerramento" | "saida",
    caminho: string,
    corpo: Record<string, unknown>,
    tectoMs?: number,
  ): Promise<{ readonly estado: number; readonly json: Record<string, unknown> }> {
    const resposta = await this.#pedir(operacao, caminho, corpo, tectoMs);
    let lido: unknown = null;
    try {
      lido = await resposta.json();
    } catch {
      lido = null;
    }
    const json = typeof lido === "object" && lido !== null && !Array.isArray(lido) ? (lido as Record<string, unknown>) : {};
    return { estado: resposta.status, json };
  }
}

/** O estado que o lote devolveu em JSON, com as datas de volta. Uma data ilegível é o lote fora do contrato. */
export function vistaDoJson(bruto: unknown): VistaDaSaida | null {
  if (bruto === null) return null;
  if (typeof bruto !== "object" || !Array.isArray((bruto as { fases?: unknown }).fases)) throw new LoteIndisponivelError("saida", "estado");
  const v = bruto as VistaDaSaida;
  const ou = (d: unknown): Date | null => (d === null ? null : data(d, "saida"));
  return {
    ...v,
    d0: data(v.d0, "saida"),
    canceladoAt: ou(v.canceladoAt),
    cancelavelAte: ou(v.cancelavelAte),
    fases: v.fases.map((f) => ({ ...f, prazoAt: data(f.prazoAt, "saida") })),
    dados: { ...v.dados, geradoAt: ou(v.dados.geradoAt) },
  };
}

function data(valor: unknown, operacao: OperacaoDoLote): Date {
  const d = typeof valor === "string" ? new Date(valor) : null;
  if (d === null || Number.isNaN(d.getTime())) throw new LoteIndisponivelError(operacao, "data");
  return d;
}

/** A posição que o lote devolveu em JSON, de volta à forma do domínio. O inverso do `posicaoEmJson`. */
export function posicaoDoJson(bruto: unknown): Posicao | null {
  if (bruto === null || bruto === undefined) return null;
  const p = (typeof bruto === "object" ? bruto : {}) as Record<string, unknown>;
  const estado = p["estado"];
  if (estado === "aguardando") {
    const e = (typeof p["estimativa"] === "object" && p["estimativa"] !== null ? p["estimativa"] : {}) as Record<
      string,
      unknown
    >;
    const dias = (v: unknown): number => (typeof v === "number" ? v : Number.POSITIVE_INFINITY);
    const posicao = p["posicao"];
    if (typeof posicao !== "number" || !Number.isInteger(posicao) || posicao < 1) {
      throw new LoteIndisponivelError("posicao", "posicao");
    }
    return {
      estado,
      posicao,
      estimativa: {
        rotulo: "estimativa",
        minimoDias: dias(e["minimo_dias"]),
        maximoDias: dias(e["maximo_dias"]),
      },
    };
  }
  if (estado === "convidado") return { estado, expiraEm: data(p["expira_em"], "posicao") };
  if (estado === "concluido" || estado === "expirado" || estado === "desistiu") return { estado };
  throw new LoteIndisponivelError("posicao", "estado");
}

/** O `CapacityGate` e as quatro da lista, pelo lote. */
export class ListaPeloLote implements CapacityGate {
  readonly #cliente: ClienteDoLote;

  constructor(cliente: ClienteDoLote) {
    this.#cliente = cliente;
  }

  async reserve(onboardingId: string): Promise<"granted" | "lista_espera"> {
    const r = (await this.#cliente.chamar("reservar", { onboarding_id: onboardingId }))["resultado"];
    if (r === "granted" || r === "lista_espera") return r;
    throw new LoteIndisponivelError("reservar", "resultado");
  }

  async release(onboardingId: string): Promise<void> {
    await this.#cliente.chamar("libertar", { onboarding_id: onboardingId });
  }

  async posicao(onboardingId: string): Promise<Posicao | null> {
    return posicaoDoJson((await this.#cliente.chamar("posicao", { onboarding_id: onboardingId }))["posicao"]);
  }

  async validarConvite(onboardingId: string, convite: unknown): Promise<{ readonly expiraEm: Date }> {
    const r = await this.#cliente.chamar("convite", { onboarding_id: onboardingId, convite });
    return { expiraEm: data(r["expira_em"], "convite") };
  }

  async recusar(onboardingId: string, convite: unknown): Promise<void> {
    await this.#cliente.chamar("recusar", { onboarding_id: onboardingId, convite });
  }

  async desistir(onboardingId: string): Promise<void> {
    await this.#cliente.chamar("desistir", { onboarding_id: onboardingId });
  }
}

/** Os dois *gates* do guia, pelo lote. */
export class GatesPeloLote implements GatesDoOnboarding {
  readonly #cliente: ClienteDoLote;

  constructor(cliente: ClienteDoLote) {
    this.#cliente = cliente;
  }

  async marcar(onboardingId: string, gate: GateDoEs, verde: boolean, motivo: string): Promise<void> {
    await this.#cliente.chamar("gate", { onboarding_id: onboardingId, gate, verde, motivo });
  }
}

/** O caso `es_falhado`, pelo lote. */
export class RevisaoPeloLote implements FilaDeRevisao {
  readonly #cliente: ClienteDoLote;

  constructor(cliente: ClienteDoLote) {
    this.#cliente = cliente;
  }

  async abrir(onboardingId: string, _tipo: "es_falhado", motivo: MotivoDeFalha): Promise<void> {
    await this.#cliente.chamar("revisao", { onboarding_id: onboardingId, motivo });
  }
}

/**
 * Levantado em `prod` com o guia configurado e sem a rota interna do lote. **Falha
 * fechado**, pela razão do `BaseEmFaltaEmProducaoError`: o guia em memória perdia o
 * estado no reinício, e a lista, os *gates* e a fila em memória eram de um processo
 * só — um caso posto `verificado` aqui não chegava ao `onboarding_gate` que a
 * activação lê.
 */
export class LoteEmFaltaEmProducaoError extends Error {
  override readonly name = "LoteEmFaltaEmProducaoError";

  constructor() {
    super(
      "o onboarding-web nao monta o guia em prod sem a ONBOARDING_LOTE_INTERNO_URL: a lista, " +
        "os gates e a fila do guia correm no processo de lote, como kamba_batch",
    );
  }
}

/** As portas do guia que pedem `kamba_batch`, e se o processo corre a volta dos 30 minutos. */
export interface PortasDoGuia<L> {
  readonly lista: L | ListaPeloLote;
  readonly gates: GatesDoOnboarding;
  readonly revisao: FilaDeRevisao;
  /**
   * `true` quando a volta (o abandono e a lista) corre **neste** processo: só com
   * as portas em memória. Pelo lote, quem a corre é o `onboarding-lote`.
   */
  readonly voltaNoProcesso: boolean;
}

/**
 * **A escolha das portas**, fora do `server.ts` para que os ensaios a alcancem.
 *
 * Com a rota interna do lote: as três pelo lote, e nenhuma volta aqui. Sem ela:
 * em `prod`, recusa (`LoteEmFaltaEmProducaoError`); em `dev` e `staging`, os
 * duplos em memória que quem chama dá, com a volta no processo — o fluxo continua
 * exercitável ponta a ponta sem o lote.
 */
export function portasDoGuia<L>(o: {
  readonly ambiente: "dev" | "staging" | "prod";
  readonly lote: ClienteDoLote | null;
  readonly emMemoria: () => { readonly lista: L; readonly gates: GatesDoOnboarding; readonly revisao: FilaDeRevisao };
}): PortasDoGuia<L> {
  if (o.lote !== null) {
    return {
      lista: new ListaPeloLote(o.lote),
      gates: new GatesPeloLote(o.lote),
      revisao: new RevisaoPeloLote(o.lote),
      voltaNoProcesso: false,
    };
  }
  if (o.ambiente === "prod") throw new LoteEmFaltaEmProducaoError();
  return { ...o.emMemoria(), voltaNoProcesso: true };
}
