/**
 * O *shim* da fila do AGR: `agr-inbound` → `POST /internal/turn` (KAM-025).
 *
 * É casca, como o `entrada/trabalhador.ts` e o `eventos/trabalhador_bullmq.ts`:
 * a decisão toda — tranca por conversa, coalescência, tectos, quem tem a
 * palavra — vive no AGR, em Python, e testa-se sem fila nenhuma. Aqui só se
 * traduz entre o BullMQ e um pedido HTTP.
 *
 * A escolha está em `docs/adr/ADR-L004-fila-e-tranca-do-agr.md` (Decisão 1). Em
 * duas linhas: o AGR tem de saber correr um turno a partir de um pedido HTTP de
 * qualquer forma (é o critério 1, e é a retoma do `docs/tecnica/02` §11 regra
 * 3), e a alternativa — `bullmq` para Python — assentava numa compatibilidade
 * de protocolo entre a versão 3.3.1 e a 6.3.11 que nenhum documento deste
 * conjunto mediu.
 *
 * ## O que se reutiliza, e porque é que não se reutiliza o resto
 *
 * Reutiliza-se tudo o que custou a aprender: a `LIGACAO_QUE_ESPERA` (o BullMQ
 * recusa um `Worker` com `maxRetriesPerRequest` diferente de `null`), o cliente
 * `ioredis` construído à mão e passado como instância (o `require` dinâmico
 * falha em ESM), o ouvinte de `error` que impede uma queda da fila de derrubar
 * o processo, e o `aoFalhar` — **sem ele, um *job* que falha não deixa linha
 * nenhuma**, que é a lição medida na *suite* `tests_entrada`.
 *
 * Não se reutiliza o `criarTrabalhadores` do KAM-006: aquele lê um envelope do
 * `events_log` pelo `event_id` do *job*, põe contexto de tenant e abre DLQ.
 * Um *job* desta fila é um `agent_invocation` que **já traz** o `tenant_id`
 * resolvido pelo CHR, não tem `event_id` e não tem agregado.
 *
 * ## Este ficheiro é a **decisão**; a casca está ao lado
 *
 * O `new Worker` e o cliente `ioredis` vivem em `trabalhador.ts`, e a divisão
 * não é estética: é a de `chr/invocacao.ts` contra `chr/fila.ts`, escrita em
 * `ci/thresholds.yaml`. Casca sobre o BullMQ só se exercita com uma fila real,
 * que não produz cobertura V8; o que **pode errar em silêncio** é a tabela de
 * tradução de estados HTTP abaixo, e essa mede-se sem fila nenhuma.
 *
 * ## A concorrência não é 1, e é a única vez neste repositório
 *
 * Os outros dois *workers* da casa têm concorrência 1, e a razão escrita é a
 * mesma nos dois: o trabalho é uma transacção curta numa ligação à base, e duas
 * transacções da mesma ligação intercalavam `BEGIN`/`COMMIT`. **Aqui não há
 * ligação à base nenhuma**: há um `fetch`. Um *worker* com concorrência 1 a
 * esperar 3–7 s por turno processava, no limite, uns dez turnos por minuto —
 * e o que serializa por conversa é a tranca do AGR, não este número.
 *
 * ## O que o *shim* **nunca** faz
 *
 * **Não valida o `agent_invocation`.** Não lê o `tenant_id`, não reconstrói o
 * `thread_id`, não decide nada com o `modo`. Lê dois campos (KAM-624): o
 * `thread_id`, para escolher a réplica, e o `wamid`, para a linha de um turno
 * falhado. Passa o corpo do *job* como veio e deixa o AGR validá-lo — que é quem tem o contrato
 * (`contexto.ler_invocacao`). Um *shim* que validasse era uma segunda
 * implementação do mesmo contrato, a divergir.
 *
 * **Não registra o `wamid`.** Ele carrega o número do interlocutor codificado
 * em base64 (INDÍCIO, `docs/logs.md` §2.1). O que vai a registo é o desfecho,
 * o estado HTTP e, numa falha, o resumo opaco dele.
 */

import { createHash } from "node:crypto";
import dns from "node:dns/promises";
import net from "node:net";

import { DelayedError, UnrecoverableError } from "bullmq";

import { atrasoDaTentativaDoConsumidor } from "../eventos/consumo.ts";
import { idOpaco } from "../logger/index.ts";
import {
  CABECALHO_INTERNO,
  CAMINHO_DO_TURNO,
  ESPERA_MAXIMA_MS,
  ESPERA_PELA_VAGA_MS,
  PRAZO_DA_VAGA_MS,
  TENTATIVAS,
  type DesfechoDoAgr,
  desfechoDe,
} from "./contrato.ts";

/**
 * Os ajustes do *worker*, numa constante para terem teste **sem** fila.
 *
 * O `backoffStrategy` não é opcional: o `addLote` do `filas_bullmq.ts` põe
 * `backoff: { type: "custom" }` em todos os *jobs*, e um *worker* que o não
 * registe lança «Unknown backoff strategy custom» ao calcular o atraso da
 * segunda tentativa — e o *job* fica em `failed` sem passar por tratamento
 * nenhum. Medido na *suite* `tests_entrada`, e vale aqui pela mesma razão.
 *
 * **O `lockDuration` não está aqui**, e o comentário anterior dizia que estava:
 * ele é opção do `new Worker` e vive em `trabalhador.ts`, com a constante
 * `TRANCA_DO_JOB_MS` de `contrato.ts` — que é o que um teste lê sem abrir
 * ligação nenhuma. Achado da revisão adversarial.
 */
/**
 * `true` quando a falha é a última do *job* (KAM-343, decisão 6A): um `UnrecoverableError`, ou
 * as tentativas esgotadas. O `failed` do BullMQ dispara em **cada** tentativa falhada, e só a
 * última deixa o cliente sem resposta.
 */
export function falhaFinal(erro: unknown, feitas: number, tentativas: number): boolean {
  return erro instanceof UnrecoverableError || feitas >= tentativas;
}

/**
 * O *job* da fila do HND que avisa o cliente de um turno perdido (KAM-343, decisão 6A), a partir
 * da invocação do CHR; `null` quando ela não traz o que o aviso precisa. Uma vez por `wamid`.
 */
export function avisoDaFalha(dados: unknown): { readonly jobId: string; readonly carga: Readonly<Record<string, string>> } | null {
  if (typeof dados !== "object" || dados === null) return null;
  const d = dados as Readonly<Record<string, unknown>>;
  const [tenant, conversa, wamid] = [d["tenant_id"], d["conversation_id"], d["wamid"]];
  if (typeof tenant !== "string" || typeof conversa !== "string" || typeof wamid !== "string") return null;
  if (tenant === "" || conversa === "" || wamid === "") return null;
  return {
    jobId: `assistente_falhou:${wamid}`,
    carga: { tenant_id: tenant, conversation_id: conversa, wamid },
  };
}

export const AJUSTES_DO_SHIM = {
  backoffStrategy: (tentativasFeitas: number): number =>
    atrasoDaTentativaDoConsumidor(Math.max(tentativasFeitas, 1)),
} as const;

/** O que falhou ao chamar o AGR, na forma que o *shim* devolve a quem ouve. */
export class AgrIndisponivelError extends Error {
  readonly estado: number | null;
  readonly motivo: string;
  /** O `outcome` que o AGR respondeu, para o registo dizer porque recusou (KAM-624). */
  readonly desfecho: DesfechoDoAgr | "desconhecido";
  constructor(estado: number | null, motivo: string, desfecho: DesfechoDoAgr | "desconhecido" = "desconhecido") {
    super(
      `o AGR nao tratou o turno (${motivo}): o job volta a fila. ` +
        "O AGR e idempotente por turn_id, pelo que a repeticao e segura",
    );
    this.name = "AgrIndisponivelError";
    this.estado = estado;
    this.motivo = motivo;
    this.desfecho = desfecho;
  }
}

/** Uma recusa do AGR que nenhuma retentativa conserta, com o que a linha do registo precisa de dizer (KAM-624). */
export class TurnoRecusadoError extends UnrecoverableError {
  readonly estado: number;
  readonly desfecho: DesfechoDoAgr | "desconhecido";
  constructor(estado: number, desfecho: DesfechoDoAgr | "desconhecido", mensagem: string) {
    super(mensagem);
    this.name = "TurnoRecusadoError";
    this.estado = estado;
    this.desfecho = desfecho;
  }
}

/** Um campo de texto do corpo do *job*, ou `null`. */
function campoDe(dados: unknown, campo: string): string | null {
  const valor = typeof dados === "object" && dados !== null ? (dados as Readonly<Record<string, unknown>>)[campo] : null;
  return typeof valor === "string" && valor !== "" ? valor : null;
}

/**
 * O que a linha de um turno falhado diz (KAM-624): o estado HTTP no código, a razão que o AGR deu e o turno, para se
 * ligar às outras linhas da mesma mensagem. O `wamid` sai pelo `idOpaco`, porque carrega o número do cliente.
 *
 * Sem estado, `agr_shim_tempo` é um AGR que pode ainda estar a tratar o turno, e `agr_shim_rede` um que não se alcançou
 * ou caiu a meio.
 */
export function linhaDaFalha(
  erro: unknown,
  dados: unknown,
): { readonly codigo: string; readonly campos: { readonly outcome?: string; readonly turn_id?: string } } {
  const wamid = campoDe(dados, "wamid");
  const doAgr = erro instanceof AgrIndisponivelError || erro instanceof TurnoRecusadoError ? erro : null;
  let codigo = "agr_shim";
  if (doAgr !== null && doAgr.estado !== null) codigo = `agr_shim_http_${doAgr.estado}`;
  else if (erro instanceof AgrIndisponivelError) codigo = erro.motivo === "TimeoutError" ? "agr_shim_tempo" : "agr_shim_rede";
  return {
    codigo,
    campos: {
      ...(doAgr === null ? {} : { outcome: doAgr.desfecho }),
      ...(wamid === null ? {} : { turn_id: idOpaco(wamid) }),
    },
  };
}

/** Um 401 do AGR: a credencial do *shim* não serve. Não se retenta. */
export class CredencialRecusadaError extends Error {
  constructor() {
    super(
      "o AGR respondeu 401 ao x-kamba-interno deste shim: nenhuma " +
        "retentativa corrige uma credencial errada. Confirme o segredo " +
        "agr_internal_token nos dois lados (ops/secrets-inventory.yaml)",
    );
    this.name = "CredencialRecusadaError";
  }
}

export interface OpcoesDoShim {
  /** `redis://anfitriao:porta`. */
  readonly url: string;
  /** A URL base do AGR na rede interna, sem barra final. */
  readonly agr: string;
  /** A credencial interna. Lida a cada *job*, porque o segredo roda. */
  readonly credencial: () => Promise<string> | string;
  readonly fila?: string;
  readonly concorrencia?: number;
  /** Chamado por cada *job* tratado, com o desfecho e o estado HTTP. */
  readonly aoTratar?: (
    desfecho: DesfechoDoAgr | "desconhecido",
    estado: number,
  ) => void;
  /**
   * Chamado quando um *job* falha, com o erro.
   *
   * **Sem isto, um *job* que falha não deixa linha nenhuma**: o BullMQ não
   * escreve nada por si quando ninguém ouve o acontecimento `failed`, e o
   * silêncio é a pior forma de perder uma conversa.
   */
  readonly aoFalhar?: (erro: unknown, tentativa: number, final: boolean, dados: unknown) => void;
  /** Injectável para teste. Por omissão, o `fetch` global. */
  readonly buscar?: typeof fetch;
  /** Os endereços por trás do nome do AGR, um por réplica. Injectável para teste. */
  readonly resolver?: (nome: string) => Promise<readonly string[]>;
  /** Se uma réplica aceita ligações. Injectável para teste. */
  readonly abre?: (endereco: string, porta: number) => Promise<boolean>;
}

export const resolverNoDns = async (nome: string): Promise<readonly string[]> =>
  (await dns.lookup(nome, { all: true })).map((e) => e.address);

/** Quanto se espera que uma réplica abra a ligação antes de tentar a outra. *Proposta*, sem calibração. */
const ESPERA_DA_LIGACAO_MS = 500;

/** Se o endereço aceita uma ligação. Sem isto, uma réplica muda custava os 10 s de espera do `fetch` em cada turno. */
export async function abreLigacao(endereco: string, porta: number): Promise<boolean> {
  return await new Promise((resolve) => {
    const ligacao = net.connect({ host: endereco, port: porta });
    const acabar = (abriu: boolean) => (): void => {
      ligacao.destroy();
      resolve(abriu);
    };
    ligacao.setTimeout(ESPERA_DA_LIGACAO_MS, acabar(false));
    ligacao.once("connect", acabar(true));
    ligacao.once("error", acabar(false));
  });
}

/**
 * A URL da réplica do AGR que trata **este contacto** (KAM-624).
 *
 * O nome `agr` dá um endereço por réplica, sempre pela mesma ordem, e quem liga usa o primeiro: a segunda não recebia
 * turnos. Repartir mensagem a mensagem não serve. A junção das mensagens seguidas e o ritmo por contacto vivem na
 * memória de um processo do AGR (`turno.py`, `admissao.py`), e o cliente que escreve em duas mensagens levava duas
 * respostas. Por isso a réplica sai do `thread_id`: um contacto fica sempre na mesma, e os contactos dividem-se.
 *
 * O resumo é por par (contacto, endereço), para que uma réplica que sai só mude os contactos que eram dela.
 */
async function replicaPara(opcoes: OpcoesDoShim, dados: unknown): Promise<string> {
  const contacto = campoDe(dados, "thread_id");
  if (contacto === null) return opcoes.agr;
  const url = new URL(opcoes.agr);
  let enderecos: readonly string[];
  try {
    enderecos = await (opcoes.resolver ?? resolverNoDns)(url.hostname);
  } catch {
    // O nome não se resolveu: o `fetch` falha pela mesma razão, e é ele que a diz.
    return opcoes.agr;
  }
  if (enderecos.length < 2) return opcoes.agr;
  const peso = (e: string): string => createHash("sha256").update(`${contacto}|${e}`).digest("hex");
  const porta = Number(url.port || 80);
  for (const e of [...enderecos].sort((a, b) => (peso(a) < peso(b) ? -1 : 1))) {
    if (await (opcoes.abre ?? abreLigacao)(e, porta)) return `${url.protocol}//${net.isIPv6(e) ? `[${e}]` : e}:${porta}`;
  }
  return opcoes.agr;
}

/**
 * Chama `POST /internal/turn` e traduz a resposta em «repete» ou «não repete».
 *
 * A tradução é a tabela de `api_interna.py`, e está aqui porque é o único
 * sítio onde a decisão do *shim* vive:
 *
 * | Estado | O que isto faz |
 * |---|---|
 * | 2xx | devolve: o *job* completa |
 * | 400 | `UnrecoverableError`: nenhuma retentativa conserta um corpo |
 * | 401 | `UnrecoverableError`: nenhuma retentativa conserta a credencial |
 * | 503, 5xx, rede, *timeout* | lança: o *job* volta à fila com atraso |
 *
 * Um 503 por falta de vaga na loja é o `tratarOTurno` que o trata: espera, e não falha.
 *
 * O 400 e o 401 são `UnrecoverableError` pela razão que o
 * `entrada/trabalhador.ts` escreveu: gastar as seis tentativas da escada —
 * cerca de treze minutos — num *job* que se sabe irrecuperável à primeira
 * leitura é desperdício que atrasa os outros.
 */
export async function chamarOTurno(
  opcoes: OpcoesDoShim,
  dados: unknown,
): Promise<{ desfecho: DesfechoDoAgr | "desconhecido"; estado: number }> {
  const buscar = opcoes.buscar ?? fetch;
  const credencial = await opcoes.credencial();
  // `AbortSignal.timeout` e nao um `setTimeout` a mao: sem corte, um AGR que
  // aceita a ligacao e nunca responde segura o *job* para alem do
  // `lockDuration`, e o BullMQ declara-o `stalled` com este *worker* vivo — o
  // turno corria duas vezes em dois processos.
  let resposta: Response;
  try {
    resposta = await buscar(`${await replicaPara(opcoes, dados)}${CAMINHO_DO_TURNO}`, {
      method: "POST",
      headers: {
        "content-type": "application/json",
        [CABECALHO_INTERNO]: credencial,
      },
      body: JSON.stringify(dados),
      signal: AbortSignal.timeout(ESPERA_MAXIMA_MS),
    });
  } catch (erro) {
    // Rede, DNS, ligacao recusada, ou o corte acima. Todos se retentam.
    throw new AgrIndisponivelError(null, (erro as Error).name || "rede");
  }

  if (resposta.status === 401) {
    throw new TurnoRecusadoError(401, "nao_autorizado", new CredencialRecusadaError().message);
  }

  let corpo: unknown = null;
  try {
    corpo = await resposta.json();
  } catch {
    // Um corpo que nao e JSON nao muda a decisao, que e do estado HTTP.
    corpo = null;
  }
  const desfecho = desfechoDe(corpo);

  if (resposta.status === 400) {
    throw new TurnoRecusadoError(
      400,
      desfecho,
      `o AGR recusou o corpo do job (400, ${desfecho}): nenhuma retentativa ` +
        "acrescenta um campo que falta. O job vem do CHR (KAM-014)",
    );
  }
  if (resposta.status >= 500 || resposta.status === 429) {
    throw new AgrIndisponivelError(resposta.status, `http_${resposta.status}`, desfecho);
  }
  if (!resposta.ok) {
    // 3xx e os 4xx que sobram. Nao se retentam: nao melhoram.
    throw new TurnoRecusadoError(
      resposta.status,
      desfecho,
      `o AGR respondeu ${resposta.status} (${desfecho}), que este shim nao sabe tratar`,
    );
  }
  return { desfecho, estado: resposta.status };
}

/** O bocado do `Job` do BullMQ de que o `tratarOTurno` precisa. */
export interface JobDoTurno {
  readonly data: unknown;
  readonly timestamp: number;
  readonly attemptsMade: number;
  /** Conta também as voltas adiadas, que o `attemptsMade` não conta. */
  readonly attemptsStarted: number;
  moveToDelayed(quando: number, token?: string): Promise<unknown>;
}

/**
 * Trata um *job*. **Esperar por vaga na loja não é uma falha** (KAM-625): o *job* volta daí a um segundo sem gastar
 * tentativas, até `PRAZO_DA_VAGA_MS`. Pela escada das falhas, o sexto cliente de uma loja cheia esperava 1, 5, 30,
 * 120 e 600 s com vagas abertas pelo meio, e à sexta recusa perdia o turno.
 *
 * shortcut: as voltas não guardam a ordem de chegada entre clientes, e de um mesmo cliente a segunda mensagem pode
 * entrar antes da primeira se a vaga abrir entre as duas voltas; revê-se se a medição em staging o mostrar.
 */
export async function tratarOTurno(
  opcoes: OpcoesDoShim,
  job: JobDoTurno,
  token?: string,
  agora: () => number = Date.now,
): Promise<void> {
  try {
    const { desfecho, estado } = await chamarOTurno(opcoes, job.data);
    opcoes.aoTratar?.(desfecho, estado);
  } catch (erro) {
    const semVaga = erro instanceof AgrIndisponivelError && erro.desfecho === "tecto_do_tenant";
    if (!semVaga || agora() + ESPERA_PELA_VAGA_MS >= job.timestamp + PRAZO_DA_VAGA_MS) throw erro;
    // Só na primeira volta, e o BullMQ não dá o adiamento por falha: conta os turnos que esperaram, e não as voltas.
    if (job.attemptsStarted <= job.attemptsMade + 1) opcoes.aoTratar?.(erro.desfecho, 503);
    await job.moveToDelayed(agora() + ESPERA_PELA_VAGA_MS, token);
    throw new DelayedError();
  }
}

export { TENTATIVAS };
