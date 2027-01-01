/**
 * O processo que consome a fila de entrada do webhook (KAM-013).
 *
 * É o quarto processo do `worker-canal`, ao lado do `server.ts`, do
 * `publicador.ts` e do `consumidor.ts`, e a razão de ser um processo e não um
 * módulo do servidor é a mesma dos outros dois: escala com réplicas.
 *
 * ## O que faz
 *
 * 1. Levanta um *worker* BullMQ sobre a fila `wa-inbound`.
 * 2. Por cada *job*: descodifica o corpo, explode-o em eventos de canal,
 *    registra cada um em `inbound_events` com `ON CONFLICT DO NOTHING`,
 *    encaminha os novos pelo `kind` e põe em `unrouted_events` o que não
 *    encaixa. A decisão toda está em `@kamba/core-ts/entrada`; aqui monta-se.
 * 3. Serve `/healthz` e `/metrics`, como os outros dois.
 *
 * ## Três dos quatro destinos já encaminham; o outro continua costura
 *
 * O braço `chr` é o **CHR** (KAM-014): resolve o canal, aplica a guarda do
 * ADR-011 e a matriz de estados, resolve o contacto, abre a conversa e entrega
 * ao AGR ou ao dono. O braço `outbound` é o **estágio dos `statuses`**
 * (KAM-235): o `Saida.ingerir` do KAM-015 escreve o estado da mensagem e o
 * `delivered_at`. O braço da **gestão de canal** (KAM-441), com
 * `KAMBA_AVISOS_DA_META=ligada`, põe o aviso na fila `wa-gestao`, que outro
 * trabalhador deste processo trata com as regras do KAM-017 e do KAM-021. A
 * ingestão de coexistência continua costura, e o que o KAM-013
 * entregou e continua a valer é a decisão de **para onde** cada `kind` vai,
 * incluindo as duas propriedades negativas que importam: um `statuses` nunca
 * vai ao AGR, e um `history` nunca dispara resposta.
 *
 * O `EncaminhadorQueSoRegista` fica, e é com ele que o teste do critério 8 do
 * KAM-013 continua a correr. Em produção o que se monta é o
 * `EncaminhadorDoCanal`, que delega `chr` no CHR, `outbound` no estágio dos
 * `statuses` e a gestão na fila dela, e mantém a ingestão a contar.
 *
 * ## Quatro ligações, três papéis, e nenhuma faz o trabalho de outra
 *
 * `kamba_app` para a entrada (`inbound_events`, `unrouted_events`, e agora
 * `conversations`), `kamba_resolver` para a resolução de canal e para a guarda
 * de arranque, e `kamba_identity` para o contacto. É o padrão do
 * `consumidor.ts`, que já abre duas ligações com dois papéis; dar uma só — a de
 * `kamba_batch`, que vê tudo — resolvia tudo e era exactamente o que o ADR-015
 * recusa.
 *
 * `inbound_events` e `unrouted_events` não têm `tenant_id` — o tenant nasce no
 * CHR —, pelo que a escrita delas não leva contexto nem política; a
 * `conversations` tem as duas coisas, e por isso toda a escrita nela passa pelo
 * `comTenant`.
 *
 * ## A guarda do ADR-011 corre **antes** de o processo aceitar trabalho
 *
 * `verificarArranque` é a segunda metade do critério 5: «o arranque falha se
 * existir tal linha em produção». Corre com a ligação de `kamba_resolver` — o
 * único papel que prova que vê todas as linhas sem contornar a RLS — e levanta
 * antes de se criar o *worker* da fila. Com `KAMBA_FASE` ausente ou com outro
 * valor, levanta também: um valor desconhecido não desliga a guarda.
 */

import { createHash } from "node:crypto";

import { serve } from "@hono/node-server";
import { LIMITES_DA_ENTRADA, LIMITES_DO_CONSUMO, LIGACOES_DE_UM_CONSUMIDOR_LEVE, healthz, sairQuandoCair } from "@kamba/core-ts";
import { type AvisoDaMeta, AvisosDaMeta, METRICAS_DOS_AVISOS_DA_META, eDeGestao, lerQualidadeDoNumero } from "@kamba/core-ts/avisos_meta";
import { criarFilaDeGestao, criarTrabalhadorDeGestao } from "@kamba/core-ts/avisos_meta/fila_bullmq";
import { ESPERA_MAXIMA_MS } from "@kamba/core-ts/agr";
import {
  type BotaoComPessoa,
  CONSUMIDOR_DO_CHR,
  Chr,
  type EntregaDoChr,
  METRICAS_DO_CHR,
  type PinDoCliente,
  type RecepcaoDeMidia,
  ResolvedorDeCanal,
  type ResultadoDoChr,
  efeitoDaActivacao,
  emitirContactMerged,
  repontarConversas,
  verificarArranque,
} from "@kamba/core-ts/chr";
import { criarFilaDoAgr } from "@kamba/core-ts/chr/fila";
import {
  type AvisoDeSincronizacao,
  eDeSincronizacao,
  METRICAS_DA_COEXISTENCIA,
  tratarSincronizacao,
} from "@kamba/core-ts/coexistencia";
import {
  ConsentGate,
  type CorpoDoAviso,
  type EnviarAviso,
  METRICAS_DO_CONSENTIMENTO,
  type MudarModo,
  type RepetirAviso,
  TITULOS_DOS_BOTOES,
  chaveDaRepeticao,
} from "@kamba/core-ts/consentimento";
import {
  FILA_ENTRADA,
  METRICAS_DO_WORKER,
  METRICA_EM_QUARENTENA,
  METRICA_ENTRADAS,
  METRICA_FALHAS,
  type Encaminhador,
  type EventoDeEntrada,
  type Registo,
  criarTrabalhadorDeEntrada,
  porEmQuarentena,
  sha256Hex,
  tratarCorpo,
} from "@kamba/core-ts/entrada";
import { METRICAS, filasDe } from "@kamba/core-ts/eventos";
import { type FilaDoEspelho, MOTIVO_SEM_ESCOLHA, TENTATIVAS_DA_PASSAGEM, criarFilaDoEspelho } from "@kamba/core-ts/hnd";
import { criarTrabalhadores } from "@kamba/core-ts/eventos/trabalhador_bullmq";
import { type ClienteDeIdentidade, EnvKeyProvider, Identidade, juntarPin } from "@kamba/core-ts/identity";
import { type Logger, instalar } from "@kamba/core-ts/logger";
import { definicoesLigadas } from "@kamba/core-ts/definicoes";
import {
  type Buscar,
  ClienteDeMidiaDaGraph,
  type ClienteSql as ClienteSqlDoMed,
  type CofreDaMidia,
  Med,
  MetricasDoMed,
  type PedidoDeMidia,
  tokenDaConversa,
} from "@kamba/core-ts/med";
import { type Recuperar, criarFilaDeRecuperar, criarTrabalhadorDeRecuperar } from "@kamba/core-ts/med/fila_bullmq";
import {
  type ClienteSql as ClienteSqlDosModos,
  type EntregaAoDono,
  BOTAO_DO_COLEGA,
  EsperaPorConversa,
  METRICAS_DOS_MODOS,
  MaquinaDeModos,
  consentimentoPelaMaquina,
  silencioDaLoja,
  tratadorDoEcho,
} from "@kamba/core-ts/modos";
import { METRICAS_DA_SAIDA, type ClienteSql as ClienteSqlDaSaida, estagioDosStatuses } from "@kamba/core-ts/outbound";
import {
  CanalSemCredencialError,
  type EnviarResposta,
  clienteDaGraphPorCanal,
  comTenantPorInstrucao,
  destinatarioPelaIdentidade,
  envioPeloSaida,
  tokenPorCanal,
  VARIAVEL_DOS_AVISOS_DA_META,
} from "@kamba/core-ts/resposta";
import {
  type Ambiente,
  ArranqueAbortadoError,
  EnvSecretProvider,
  Secrets,
  cofreDosTokensDoWaba,
  isAmbiente,
} from "@kamba/core-ts/secrets";
import { paragemLigada } from "@kamba/core-ts/pagamentos";
import { type StorageConfig, type StorageProvider, criarStorageS3, lerConfig } from "@kamba/core-ts/storage";
import { METRICAS_DA_GUARDA, comTenant } from "@kamba/core-ts/tenant_guard";
import { Hono } from "hono";
import { Client } from "pg";

import { CABECALHO_INTERNO as CABECALHO_DO_HND } from "./hnd.ts";

import { baseDaGraphNoAmbiente } from "./graph_de_dev.ts";
import { SERVICE, VERSION } from "./meta.ts";
import { BOTOES_POR_CONFIGURAR, TEXTOS_POR_CONFIGURAR } from "./por_configurar.ts";

const log = instalar(SERVICE);

/** A porta do `/metrics` deste processo. As outras são 3011 e 3012. */
export const PORTA_POR_OMISSAO = 3013;

const VARIAVEL_DA_BASE = "KAMBA_ENTRADA_DB_URL";
/**
 * A ligacao do **resolvedor de canal**, que e outro papel (KAM-014).
 *
 * `kamba_resolver`: `NOBYPASSRLS`, politica propria `resolver_leitura`,
 * `SELECT` em dez colunas de `tenant_channels` e de `tenants` e mais nada
 * (`docs/isolamento.md` §3). E o unico papel que pode responder
 * `phone_number_id -> tenant` **antes** de haver contexto, e e tambem com ele
 * que corre a guarda de arranque do ADR-011 — como `kamba_app`, a guarda
 * recusa-se a correr (`GuardaCega`) em vez de contar zero e arrancar.
 */
const VARIAVEL_DO_RESOLVEDOR = "KAMBA_CHR_RESOLVER_DB_URL";
/**
 * A ligacao da **identidade de contacto**, que e o terceiro papel (KAM-008).
 *
 * `kamba_identity` e o unico papel de servico com `SELECT` em
 * `contact_endpoints` e `contact_deks`. E tambem o papel em que corre o gancho
 * de fusao que reaponta conversas, porque a fusao e uma transacao dele.
 */
const VARIAVEL_DA_IDENTIDADE = "KAMBA_CHR_IDENTITY_DB_URL";
const VARIAVEL_DA_FILA = "KAMBA_QUEUE_URL";
const VARIAVEL_DA_PORTA = "ENTRADA_PORT";
/** O anfitrião do HND (KAM-333). Sem ela, o «Falar com a loja» só muda o modo. */
const VARIAVEL_DO_HND = "KAMBA_HND_URL";
/** KAM-395: guarda o pin do cliente na morada de entrega em recolha. A mesma do COM. */
const BANDEIRA_DA_MORADA = "COM_MORADA_DE_ENTREGA";
/** KAM-384: `ligada` guarda a imagem do cliente e lê a legenda como texto. O AGR desta versão instala-se antes. */
const VARIAVEL_DA_IMAGEM_DO_CLIENTE = "KAMBA_IMAGEM_DO_CLIENTE";
/** KAM-635: `ligada`, em pausa «continuar» escrito vale o botão. Em `prod` espera pelo parecer. */
const VARIAVEL_DO_CONTINUAR_ESCRITO = "KAMBA_CONTINUAR_ESCRITO";
/** KAM-402: com a de cima, guarda o PDF do cliente e insiste na descarga. `ligada` também no AGR e no painel. */
const VARIAVEL_DO_COMPROVATIVO = "KAMBA_COMPROVATIVO_DE_TRANSFERENCIA";
/** De quanto em quanto tempo se conta quantos numeros tem um aviso em vigor. */
const INTERVALO_DA_MEDIDA_MS = 60_000;
/** A credencial que o HND aceita so no `POST /internal/handoff` (decisao «3A», KAM-333). */
const SEGREDO_DO_HND = "hnd_internal_token";
/** O tecto do pedido ao HND: o pior caso dele, três chamadas de 2,5 s. */
const ESPERA_DO_HND_MS = 10_000;

function exigir(nome: string): string {
  const valor = process.env[nome];
  if (valor === undefined || valor.trim() === "") {
    throw new Error(`falta a variável de ambiente ${nome}`);
  }
  return valor;
}

function porta(): number {
  const bruto = process.env[VARIAVEL_DA_PORTA];
  if (bruto === undefined || bruto.trim() === "") return PORTA_POR_OMISSAO;
  const valor = Number(bruto);
  if (!Number.isInteger(valor) || valor < 1 || valor > 65_535) {
    throw new Error(`${VARIAVEL_DA_PORTA} inválida: ${bruto}`);
  }
  return valor;
}

/**
 * O encaminhador do esqueleto: conta por destino e mais nada.
 *
 * Exportado para o teste do critério 8, que é o que prova que `statuses` vai a
 * `outbound` e **não** ao CHR, e que `history` vai a `ingestao` e não dispara
 * resposta nenhuma. Os tratadores a sério são de outros tickets — ver a
 * docstring do módulo.
 */
export class EncaminhadorQueSoRegista implements Encaminhador {
  readonly entregues: EventoDeEntrada[] = [];

  async chr(evento: EventoDeEntrada): Promise<void> {
    this.entregues.push(evento);
  }

  async outbound(evento: EventoDeEntrada): Promise<void> {
    this.entregues.push(evento);
  }

  async ingestao(evento: EventoDeEntrada): Promise<void> {
    this.entregues.push(evento);
  }

  async gestaoDeCanal(evento: EventoDeEntrada): Promise<void> {
    this.entregues.push(evento);
  }
}

/**
 * O encaminhador de producao: o braco `chr` e o CHR, o `outbound` e o estagio
 * dos `statuses` (KAM-235), e a gestao (KAM-441) e a ingestao (KAM-543) vao a
 * fila delas.
 *
 * Herda do esqueleto de proposito, e nao o substitui: os destinos que ainda
 * nao tem tratador continuam a contar exactamente como contavam, e o teste do
 * criterio 8 do KAM-013 — «`statuses` vai a `outbound` e nao ao CHR», «`history`
 * nao dispara resposta» — continua a valer sobre esta classe.
 */
export class EncaminhadorDoCanal extends EncaminhadorQueSoRegista {
  readonly #chr: Chr;
  readonly #statuses: ((evento: EventoDeEntrada) => Promise<unknown>) | null;
  readonly #estatica: SaidaDoEstado | null;
  readonly #gestao: ((evento: EventoDeEntrada) => Promise<unknown>) | null;
  readonly #ingestao: ((evento: EventoDeEntrada) => Promise<unknown>) | null;

  /**
   * `statuses` é o braço `outbound` (KAM-235): o `estagioDosStatuses`, que
   * escreve o estado da mensagem e o `delivered_at` pelo `Saida.ingerir`. Sem
   * ele, o braço conta e mais nada, como antes.
   */
  constructor(
    chr: Chr,
    statuses?: (evento: EventoDeEntrada) => Promise<unknown>,
    estatica?: SaidaDoEstado,
    gestao?: (evento: EventoDeEntrada) => Promise<unknown>,
    ingestao?: (evento: EventoDeEntrada) => Promise<unknown>,
  ) {
    super();
    this.#chr = chr;
    this.#statuses = statuses ?? null;
    this.#estatica = estatica ?? null;
    this.#gestao = gestao ?? null;
    this.#ingestao = ingestao ?? null;
  }

  override async chr(evento: EventoDeEntrada): Promise<void> {
    this.entregues.push(evento);
    const resultado = await this.#chr.tratar(evento);
    // KAM-343, critério 11: a saída automática que a matriz autoriza num tenant ou canal
    // `suspenso`. Antes o resultado ficava por ler e o cliente não recebia nada.
    await this.#estatica?.(resultado, evento);
  }

  override async outbound(evento: EventoDeEntrada): Promise<void> {
    this.entregues.push(evento);
    await this.#statuses?.(evento);
  }

  override async gestaoDeCanal(evento: EventoDeEntrada): Promise<void> {
    this.entregues.push(evento);
    await this.#gestao?.(evento);
  }

  override async ingestao(evento: EventoDeEntrada): Promise<void> {
    this.entregues.push(evento);
    await this.#ingestao?.(evento);
  }
}

/**
 * O braço da gestão de canal (KAM-441): põe o aviso na fila `wa-gestao` e mais nada, para que tratá-lo não atrase a
 * mensagem seguinte. Uma fila em baixo levanta, e a entrada repete o corpo.
 */
export function gestaoPelaFila(
  enfileirar: (aviso: AvisoDaMeta) => Promise<void>,
  agora: () => Date = () => new Date(),
): (evento: EventoDeEntrada) => Promise<void> {
  return async ({ kind, eventKey, gestao }) => {
    if (gestao === undefined || !eDeGestao(kind)) return;
    await enfileirar({ kind, eventKey, recebidoEm: agora().toISOString(), gestao });
  };
}

/** O braço da ingestão (KAM-543), pela mesma fila e pela mesma razão. Vão contagens, e nada do que os avisos trazem. */
export function ingestaoPelaFila(
  enfileirar: (aviso: AvisoDeSincronizacao) => Promise<void>,
): (evento: EventoDeEntrada) => Promise<void> {
  return async ({ kind, wabaId, phoneNumberId, sincronizacao }) => {
    if (sincronizacao === undefined || phoneNumberId === null || !eDeSincronizacao(kind)) return;
    await enfileirar({ kind, wabaId, phoneNumberId, sincronizacao });
  };
}

/** A saída automática de um resultado do CHR (KAM-343, critério 11). */
export type SaidaDoEstado = (resultado: ResultadoDoChr, evento: EventoDeEntrada) => Promise<void>;

/**
 * A «Loja temporariamente indisponível» (`docs/tecnica/01` §7.2). O texto do §7.2, como
 * *proposta*: o fundador ainda não o reviu.
 */
export const MSG_LOJA_INDISPONIVEL = "Loja temporariamente indisponível.";

/** O bloco da regra «uma vez por contacto/24 h» do §7.2. */
const BLOCO_DA_ESTATICA_MS = 24 * 3_600_000;

/**
 * A `mensagem_estatica` que o CHR devolve num tenant ou canal `suspenso`, pelo `Saida`
 * com `estatica: true` e `doBot: false` (a mensagem é da plataforma, não do bot).
 *
 * shortcut: «uma vez por contacto/24 h» faz-se pela chave, por bloco de 24 h desde a época;
 * um contacto que escreva dos dois lados de uma fronteira recebe-a duas vezes em menos de
 * 24 h. Revê-se se o painel mostrar queixas, com uma leitura da última enviada.
 */
export function mensagemEstatica(
  enviar: EnviarResposta,
  log?: Pick<Logger, "info" | "warn">,
  agora: () => number = Date.now,
): SaidaDoEstado {
  return async (r, evento) => {
    if (r.saida !== "mensagem_estatica") return;
    if (r.contexto === null || r.conversationId === null || r.contactId === null || evento.phoneNumberId === null) return;
    const enviado = await enviar({
      tenantId: r.contexto.tenant_id,
      channelId: r.contexto.channel_id,
      contactId: r.contactId,
      conversationId: r.conversationId,
      phoneNumberId: evento.phoneNumberId,
      idempotencyKey: `estatica:${r.contactId}:${Math.floor(agora() / BLOCO_DA_ESTATICA_MS)}`,
      corpo: { tipo: "texto", texto: MSG_LOJA_INDISPONIVEL },
      doBot: false,
      estatica: true,
    }).catch((erro: unknown) => {
      if (erro instanceof CanalSemCredencialError) return null;
      throw erro;
    });
    // shortcut: um `repetido` e a chave do bloco ja gasta, mesmo que o primeiro envio tenha
    // falhado na Meta; o cliente espera pelo bloco seguinte. Revê-se com o estado da linha.
    if (enviado !== null && enviado.ok) log?.info({ outcome: enviado.repetido ? "estatica_repetida" : "estatica_enviada" });
    else log?.warn({ outcome: "estatica_nao_saiu", error_code: enviado === null ? "sem_credencial" : enviado.motivo });
  };
}

/** O que o `encaminhadorDaEntrada` precisa do processo. */
export interface MontagemDaEntrada {
  readonly chr: Chr;
  readonly resolvedor: Pick<ResolvedorDeCanal, "resolver">;
  /** A ligação `kamba_app` do processo: a do CHR, e a do estágio. */
  readonly bd: ClienteSqlDoTenant & ClienteSqlDaSaida;
  readonly log: Logger;
  /** A saída automática de um tenant ou canal `suspenso` (KAM-343, critério 11). */
  readonly estatica?: SaidaDoEstado;
  /** O braço da gestão de canal (KAM-441). Sem ele, conta e mais nada, como antes. */
  readonly gestao?: (evento: EventoDeEntrada) => Promise<unknown>;
  /** O braço da ingestão (KAM-543). Sem ele, conta e mais nada. */
  readonly ingestao?: (evento: EventoDeEntrada) => Promise<unknown>;
}

type ClienteSqlDoTenant = Parameters<typeof comTenant>[0];

/**
 * O encaminhador que o processo monta (KAM-235): o CHR no braço `chr`, e o
 * estágio dos `statuses` no `outbound`.
 *
 * **Os `statuses` escrevem o estado da mensagem**: o tenant pelo resolvedor de
 * canal, e o `Saida.ingerir` na ligação `kamba_app` com o contexto dele. O
 * desfecho vai ao registo como `outcome`; o `wamid` não. O `log` chega também
 * ao `Saida`, que avisa um `statuses` sem mensagem (`status_sem_mensagem`).
 * Exportada para se ensaiar a ligação sem levantar o processo.
 */
export function encaminhadorDaEntrada(m: MontagemDaEntrada): EncaminhadorDoCanal {
  const estagio = estagioDosStatuses({
    tenantDe: async (phoneNumberId) =>
      (await m.resolvedor.resolver(phoneNumberId)).resolvido?.contexto.tenant_id ?? null,
    comTenant: (tenant, trabalho) => comTenant(m.bd, tenant, () => trabalho(m.bd)),
    log: m.log,
  });
  return new EncaminhadorDoCanal(
    m.chr,
    async (evento) => {
      m.log.info({ outcome: `estado_${await estagio(evento)}` });
    },
    m.estatica,
    m.gestao,
    m.ingestao,
  );
}

/**
 * A entrega do CHR: o AGR por fila, o dono por contador.
 *
 * O braco do dono **nao envia nada**, e isso e o ambito: o protocolo bot <-> dono
 * e KAM-018 e o espelho no Chatwoot e KAM-019. O que este ticket entrega e a
 * decisao de nao mandar ao AGR, e a prova de que ela se toma — o contador e o
 * que o teste do criterio 7 le. Um tratador inventado aqui era desenho de outro
 * ticket escrito sem o seu criterio de aceitacao, que e a mesma razao pela qual
 * o KAM-013 deixou os quatro destinos a contar.
 */
export class EntregaDoCanal implements EntregaDoChr {
  readonly #publicar: (invocacao: Parameters<EntregaDoChr["agr"]>[0]) => Promise<void>;
  readonly #echo: ((entrega: EntregaAoDono) => Promise<unknown>) | null;
  readonly #espelho: FilaDoEspelho | null;
  readonly #log: Logger | null;
  /** Quantas mensagens foram para o dono/HND em vez do AGR. */
  aoDono = 0;
  /** Quantos turnos foram para o AGR. */
  aoAgr = 0;

  /**
   * `echo` é o `tratadorDoEcho` da máquina de modos (KAM-327): o *echo* do dono
   * transita a conversa. Sem ele, o braço do dono conta e mais nada, como antes.
   */
  constructor(
    publicar: (invocacao: Parameters<EntregaDoChr["agr"]>[0]) => Promise<void>,
    echo?: (entrega: EntregaAoDono) => Promise<unknown>,
    espelho?: { readonly fila: FilaDoEspelho; readonly log?: Logger },
  ) {
    this.#publicar = publicar;
    this.#echo = echo ?? null;
    this.#espelho = espelho?.fila ?? null;
    this.#log = espelho?.log ?? null;
  }

  async agr(invocacao: Parameters<EntregaDoChr["agr"]>[0]): Promise<void> {
    await this.#publicar(invocacao);
    this.aoAgr += 1;
  }

  /**
   * Conta, e **nao registra**: quem registra e o CHR.
   *
   * Escreveu aqui uma linha `chr_ao_dono` enquanto o CHR escrevia
   * `chr_entregue_ao_dono` para o mesmo acontecimento — duas linhas por
   * entrega, com `outcome` diferentes, e um painel que conte por `outcome` a
   * contar a mesma entrega duas vezes. Achado da revisao adversarial.
   */
  async dono(entrega: EntregaAoDono): Promise<void> {
    this.aoDono += 1;
    await this.#espelhar(entrega);
    // O tratador ignora uma `message`: essa já transitou no CHR, pelo
    // `cliente_escreveu` (passo 5b).
    await this.#echo?.(entrega);
  }

  async #espelhar(entrega: EntregaAoDono): Promise<void> {
    const carga = this.#espelho === null ? null : cargaDoEspelho(entrega);
    if (carga === null || this.#espelho === null) return;
    // Sem `throw`: a mensagem ja foi aceite pelo CHR, e repetir o *job* da entrada nao a
    // voltava a entregar. A falha fica no registo, sem o corpo.
    await this.#espelho.enfileirar(`espelho:${entrega.wamid}`, carga).catch(() => {
      this.#log?.warn({ outcome: "espelho_nao_enfileirado", tenant_id: entrega.contexto.tenant_id });
    });
  }
}

/**
 * O espelho no Chatwoot de uma mensagem do cliente em `humano` (KAM-343, corte 1).
 * Enfileira-se em `hnd-espelho`, e o consumidor do anfitrião do HND leva-a à conversa da
 * passagem. Um tipo sem texto vai com o tipo entre parêntesis rectos.
 */
export function cargaDoEspelho(entrega: EntregaAoDono): Readonly<Record<string, unknown>> | null {
  if (entrega.modo !== "humano" || entrega.mensagem === undefined || entrega.conversationId === null) return null;
  return {
    tenant_id: entrega.contexto.tenant_id,
    conversation_id: entrega.conversationId,
    wamid: entrega.wamid,
    wa_type: entrega.mensagem.waType,
    texto: textoDoEspelho(entrega.mensagem),
    criado_em: new Date().toISOString(),
  };
}

/** Os botões que o colega lê pelo nome (KAM-635). O título que a Meta devolve não se lê: o `id` é que é nosso. */
const TITULOS_DO_ESPELHO = new Map<string, string>([...Object.entries(TITULOS_DOS_BOTOES), [BOTAO_DO_COLEGA, "Falar com um colega"]]);

/** Uma imagem com legenda (KAM-384) leva as duas coisas, para o colega saber que havia imagem. */
function textoDoEspelho(mensagem: { readonly waType: string; readonly texto: string | null; readonly botao?: string }): string {
  if (mensagem.texto === null && mensagem.botao !== undefined) {
    const titulo = TITULOS_DO_ESPELHO.get(mensagem.botao);
    return titulo === undefined ? "[o cliente tocou num botão]" : `[o cliente tocou em «${titulo}»]`;
  }
  const tipo = `[${mensagem.waType}]`;
  if (mensagem.texto === null) return tipo;
  return mensagem.waType === "image" ? `${tipo} ${mensagem.texto}` : mensagem.texto;
}

/**
 * Quanto a entrada espera pelo turno do assistente na mesma conversa (KAM-466). *Proposta*: o que o canal espera
 * por um turno. Os 90 s do envio não servem aqui: as mensagens de todas as lojas passam uma a uma, e a fila repete.
 */
export const ESPERA_DA_ENTRADA_PELA_CONVERSA_MS = ESPERA_MAXIMA_MS;

/**
 * Quanto se espera por uma conversa que já esgotou esse prazo há pouco. *Proposta*. Sem isto, cinco mensagens de uma
 * só conversa presa ocupavam a entrada o tempo todo, e as outras lojas não eram atendidas.
 */
export const ESPERA_POR_UMA_CONVERSA_PRESA_MS = 1_000;

/**
 * A máquina de modos deste processo (KAM-327): uma só, sobre a ligação
 * `kamba_app`, a emitir o `conversation.mode_changed` v3 pela omissão
 * (`emitirModoMudado`) e a contar em `METRICAS_DOS_MODOS`, que o `/metrics`
 * serve. É a única escritora do `conversations.mode`.
 *
 * Com `KAMBA_DEFINICOES_DA_LOJA=ligada`, o silêncio do dono é o que a loja escolheu (KAM-425).
 */
export function maquinaDaEntrada(
  bd: ClienteSqlDoTenant & ClienteSqlDosModos,
  log?: Logger,
  env: Readonly<Record<string, string | undefined>> = process.env,
): MaquinaDeModos {
  return new MaquinaDeModos({
    comTenant: (tenant, trabalho) => comTenant(bd, tenant, () => trabalho(bd)),
    esperaPelaConversaMs: new EsperaPorConversa(ESPERA_DA_ENTRADA_PELA_CONVERSA_MS, ESPERA_POR_UMA_CONVERSA_PRESA_MS),
    metricas: METRICAS_DOS_MODOS,
    ...(definicoesLigadas(env) ? { silencioDoDonoMs: silencioDaLoja(log) } : {}),
    ...(log === undefined ? {} : { log }),
  });
}

/**
 * O «Falar com a loja» do `ConsentGate` abre uma passagem no HND (KAM-333,
 * critério 8), como o pedido de humano do AGR: o HND cria a conversa no
 * Chatwoot e só então dispara o `handoff_pedido`. Antes, a porta só mudava o
 * modo, e a conversa ficava em `humano` sem ninguém do outro lado.
 *
 * **Recai na porta antiga quando o HND não abre** (sem resposta, degradada,
 * recusa): o cliente pediu a loja, e o assistente calado é melhor do que o
 * assistente a responder a quem pediu uma pessoa. O `sem_humano_24h` tira-a de
 * lá, como antes. A pausa (`pausada`) não passa pelo HND.
 *
 * O `handoff_id` deriva do `wamid`: a repetição do *job* da mesma mensagem cai
 * na mesma passagem, e o HND não abre segunda conversa no Chatwoot.
 *
 * **Quando o HND não abre, o cliente sabe-o** (KAM-343, critério 10): recebe o
 * `MSG_LOJA_RESPONDE_QUANDO_PUDER`, com `doBot: false`, uma vez por mensagem. A
 * passagem fica na fila do corte 3: numa degradada (503) já lá está, pelo
 * `abertura:<handoff_id>` que o HND enfileirou; com o HND inalcançável (sem
 * resposta, 5xx, recusa), a entrada enfileira o pedido inteiro em
 * `passagem:<handoff_id>`, e o consumidor do anfitrião do HND abre-o quando voltar.
 *
 * **Numa loja sem o atendimento configurado** (KAM-447, `por_configurar` no 503) ninguém vai
 * responder até alguém o configurar: a conversa fica em `pausada`, e o texto di-lo com o «Continuar».
 */
export function modoPeloHnd(d: {
  readonly hnd: string;
  readonly credencial: () => Promise<string>;
  readonly porta: MudarModo;
  readonly buscar?: typeof fetch;
  readonly log?: Logger;
  /** Põe a conversa em `pausada` quando falta à loja o atendimento configurado (KAM-447). */
  readonly pausar?: (tenantId: string, conversationId: string) => Promise<void>;
  /** Para o aviso ao cliente quando a passagem não abre (critério 10). */
  readonly avisar?: EnviarAviso;
  /** A fila `hnd-espelho`, para o pedido que o HND não recebeu (critério 10). */
  readonly fila?: Pick<FilaDoEspelho, "enfileirar">;
}): MudarModo {
  const buscar = d.buscar ?? fetch;
  return async (tenantId, conversationId, modo, origem) => {
    if (modo === "humano" && origem !== undefined) {
      const h = createHash("sha256").update(`consentimento:${tenantId}:${origem.wamid}`).digest("hex");
      const handoffId = `${h.slice(0, 8)}-${h.slice(8, 12)}-4${h.slice(13, 16)}-8${h.slice(17, 20)}-${h.slice(20, 32)}`;
      const pedido = {
        tenant_id: tenantId,
        contact_id: origem.contactId,
        conversation_id: conversationId,
        handoff_id: handoffId,
        // O mesmo motivo nos dois botões: a passagem nasce na entrada, sem grafo do AGR
        // (`MOTIVOS_SEM_GRAFO`). O de quem não pediu é outro (KAM-635): a ficha dizia que pedira.
        motivo: origem.pedido === "sem_escolha" ? MOTIVO_SEM_ESCOLHA : "falar_com_a_loja",
        resumo:
          origem.pedido === "sem_escolha" ? RESUMO_SEM_ESCOLHA : origem.pedido === "colega" ? RESUMO_DO_COLEGA : RESUMO_DA_LOJA,
      };
      const pedidoEm = new Date().toISOString();
      let porConfigurar = false;
      const estado = await buscar(`${d.hnd}/internal/handoff`, {
        method: "POST",
        headers: { "content-type": "application/json", [CABECALHO_DO_HND]: await d.credencial() },
        body: JSON.stringify(pedido),
        signal: AbortSignal.timeout(ESPERA_DO_HND_MS),
      }).then(
        // Um 200 sem `external_id` e uma passagem repetida que nunca abriu no Chatwoot
        // (a linha ficou `waiting` sem conversa): nao e uma passagem aberta.
        async (r) => {
          const corpo = (await r.json().catch(() => null)) as { external_id?: unknown; por_configurar?: unknown } | null;
          porConfigurar = r.status === 503 && corpo?.por_configurar === true;
          const aberta = typeof corpo?.external_id === "string" && corpo.external_id !== "";
          return r.status === 200 && !aberta ? -1 : r.status;
        },
        () => 0,
      );
      if (estado === 200) return;
      d.log?.warn({ outcome: "passagem_do_consentimento_recaiu", error_code: `hnd_${estado}` });
      // O modo primeiro: o assistente calado é o que o cliente pediu, mesmo que o aviso falhe. Numa
      // loja sem o atendimento configurado (KAM-447) espera em pausa: de lá sai quando escrever.
      if (porConfigurar && d.pausar !== undefined) await d.pausar(tenantId, conversationId);
      else await d.porta(tenantId, conversationId, modo, origem);
      // 503 é uma passagem degradada, já na fila; -1 uma que existe sem conversa lá fora.
      if (estado !== 503 && estado !== -1 && d.fila !== undefined) {
        // `pedido_em`: um «PARAR» depois dele cancela a abertura (achado 1 da revisão da fase 4).
        // Tentativas para lá das 23 h da passagem (achado 2).
        await d.fila.enfileirar(`passagem:${handoffId}`, { ...pedido, pedido_em: pedidoEm }, { tentativas: TENTATIVAS_DA_PASSAGEM }).catch(() => {
          d.log?.error({ outcome: "passagem_do_consentimento_perdida", tenant_id: tenantId });
        });
      }
      if (d.avisar !== undefined && origem.channelId !== undefined && origem.phoneNumberId !== undefined) {
        const saiu = await d
          .avisar(
            {
              tenantId,
              contactId: origem.contactId,
              conversationId,
              channelId: origem.channelId,
              phoneNumberId: origem.phoneNumberId,
              idempotencyKey: `hnd:loja_quando_puder:${origem.wamid}`,
            },
            porConfigurar
              ? { texto: TEXTOS_POR_CONFIGURAR.noConsentimento, botoes: BOTOES_POR_CONFIGURAR }
              : { texto: MSG_LOJA_RESPONDE_QUANDO_PUDER, botoes: [] },
          )
          .catch(() => null);
        if (saiu === null) d.log?.warn({ outcome: "aviso_da_loja_nao_saiu", tenant_id: tenantId });
      }
      return;
    }
    await d.porta(tenantId, conversationId, modo, origem);
  };
}

/** O resumo da passagem do «Falar com a loja» do aviso, como o agente o lê no Chatwoot. */
export const RESUMO_DA_LOJA = "O cliente pediu para falar com a loja no aviso de consentimento.";
/** O do «Falar com um colega» do assistente, com a conversa em pausa (KAM-343, decisão 3A). */
export const RESUMO_DO_COLEGA = "O cliente pediu para falar com um colega, com a conversa em pausa.";

/** O de quem não pediu ninguém: escreveu em vez de tocar num botão, depois do tecto dos avisos (KAM-635). */
export const RESUMO_SEM_ESCOLHA =
  "O cliente não pediu uma pessoa. Escreveu sem escolher entre Continuar e Falar com a loja, e o assistente não pode responder sem essa escolha.";

/**
 * O que o cliente recebe ao tocar num botão do aviso com a conversa já com a loja (KAM-635). *Proposta*,
 * como os outros textos novos: `canon/textos-ao-cliente.yaml`.
 */
export const TEXTO_JA_COM_A_LOJA =
  "Esta conversa já está com a loja, que lhe responde aqui assim que puder. Pode escrever o que precisa.";

/** A resposta a esse toque. Uma por toque, e a falha fica no registo. */
export function respostaAoBotaoMudo(avisar: EnviarAviso, log?: Logger): BotaoComPessoa {
  return async ({ wamid, ...destino }) => {
    const saiu = await avisar({ ...destino, idempotencyKey: `chr:ja_com_a_loja:${wamid}` }, { texto: TEXTO_JA_COM_A_LOJA, botoes: [] }).catch(
      () => null,
    );
    if (saiu === null) log?.warn({ outcome: "botao_sem_resposta", tenant_id: destino.tenantId });
  };
}

/**
 * O que o cliente recebe quando o «Falar com a loja» não abre a passagem (KAM-343,
 * critério 10). O mesmo texto do `MSG_DEGRADADO` do HND e do AGR (`vendedor/textos.py`).
 */
export const MSG_LOJA_RESPONDE_QUANDO_PUDER =
  "Não consigo passar a conversa a um colega agora. A loja responde-lhe aqui assim que puder.";

/** A credencial do HND, do cofre deste processo. Só se pede com o `KAMBA_HND_URL`. */
async function credencialDoHnd(env: Readonly<Record<string, string | undefined>>): Promise<() => Promise<string>> {
  const cofre = await Secrets.arrancar({
    servico: SERVICO_DO_COFRE,
    provider: new EnvSecretProvider({ ambiente: ambienteDaMidia(env), env }),
    obrigatorios: [SEGREDO_DO_HND],
  });
  return () => cofre.get(SEGREDO_DO_HND); // kamba:secrets-inventory dinamico a constante SEGREDO_DO_HND deste ficheiro e a dona do nome; alcanca hnd_internal_token
}

export function criarApp(registo?: Logger): Hono {
  const app = new Hono();

  // Sem isto, o tratador de erro por omissao do Hono faz `console.error(err)`:
  // a mensagem e a pilha de qualquer erro iam em claro para o `stderr`, sem
  // passar pelo *logger* (KAM-068, `docs/logs.md` §3.3). O `publicador.ts` e o
  // `consumidor.ts` **nao** o tem, e sao anteriores a este ticket: ficam na
  // linha 46 de `docs/dividas-documentais.md`, com a do `hostname`.
  app.onError((erro, c) => {
    registo?.excepcao(erro, "tratador_falhou");
    return c.json({ error: "internal" }, 500);
  });

  app.get("/healthz", (c) => c.json(healthz(SERVICE, VERSION)));
  // **As metricas do *worker*, e nao as do GWY.** Serviam-se antes as cinco
  // de `entrada/metricas.ts`, que o GWY incrementa e este processo nao: saiam
  // `gwy_sig_fail 0` e `inbound_queue_depth -1` permanentes, a diluir qualquer
  // media e a por um `-1` ao lado do valor real do GWY — e do trabalho que
  // este processo faz de verdade nao saia nada. Achado da revisao adversarial.
  // **As do *worker* e as do CHR**, nesta ordem. Os dois conjuntos sao de
  // dominios diferentes e nenhum sabe do outro (`entrada/metricas.ts` e
  // `chr/metricas.ts`), e o formato de exposicao do Prometheus e so texto: a
  // concatenacao e valida desde que nenhum nome apareca nas duas — e nao
  // aparece, `inbound_*` contra `chr_*`. Um registo central para os juntar e o
  // KAM-080.
  app.get("/metrics", (c) =>
    // KAM-219: e a recusa da base sobre o tecto, que o `comTenant` deste processo ve.
    // KAM-231: e as do MED, que corre neste processo desde que recebe a foto do dono.
    // KAM-327: e as da maquina de modos e da coexistencia, que correm aqui.
    // KAM-329: e as do `ConsentGate`, cujo `consent_blocked_total` diz «sem texto».
    c.text(`${METRICAS_DO_WORKER.exposicao()}${METRICAS_DO_CHR.exposicao()}${METRICAS_DA_GUARDA.exposicao()}${METRICAS_DA_MIDIA.exposicao()}${METRICAS_DOS_MODOS.exposicao()}${METRICAS_DA_COEXISTENCIA.exposicao()}${METRICAS_DO_CONSENTIMENTO.exposicao()}${METRICAS_DA_SAIDA.exposicao()}${METRICAS_DOS_AVISOS_DA_META.exposicao()}`, 200, {
      "content-type": "text/plain; version=0.0.4; charset=utf-8",
    }),
  );
  return app;
}

/**
 * O ambiente do provedor de chaves de identidade, lido do `KAMBA_ENV`.
 *
 * **Era `KAMBA_ENV === "prod" ? "prod" : "dev"`, e isso impedia o arranque em
 * *staging* (KAM-187).** O `exigirAmbienteDoKeyProvider` do KAM-008 exige que o
 * ambiente declarado e o do provedor coincidam: `KAMBA_ENV=staging` dava um
 * provedor de `dev` e o processo saía com `AmbienteDeIdentidadeError`. Nenhum
 * compose corria este processo, pelo que ninguém o tinha visto.
 *
 * Um valor fora de `dev`/`staging`/`prod` devolve `dev` e **não** liga nada: o
 * `exigirAmbienteDoKeyProvider` recusa-o na mesma, porque compara com o valor
 * declarado e não com este.
 */
export function ambienteDasChaves(env: NodeJS.ProcessEnv): Ambiente {
  const declarado = (env.KAMBA_ENV ?? "").trim();
  return isAmbiente(declarado) ? declarado : "dev";
}

/**
 * O módulo de identidade deste processo, ou a recusa do arranque.
 *
 * As chaves vêm do ambiente que o lançador do cofre enche (ADR-L002), também em
 * `prod`: decisão do fundador, 2026-11-20, que emendou o critério 9 do KAM-008.
 * Em `prod` o `Identidade.arrancar` recusa sem a KEK ou sem a chave de pesquisa
 * — este processo resolve contactos, e usa as duas. Exportada para se medir o
 * arranque sem levantar o processo.
 */
export async function identidadeDaEntrada(env: NodeJS.ProcessEnv): Promise<Identidade> {
  return Identidade.arrancar({
    chaves: new EnvKeyProvider({ ambiente: ambienteDasChaves(env), env }),
    env,
  });
}

// ------------------------------------------------------------------ o MED
//
// KAM-231. A foto do dono passa pelo MED do KAM-020 **neste** processo: o CHR
// chama-o no braco do dono (`chr.ts`, passo 6b) e a invocacao leva o
// `asset_id`. Decisao do fundador de 2026-11-21 (P4, opcao A): o
// `worker-canal-entrada` recebe os segredos de que precisa, e em `staging` e
// `prod` recusa arrancar sem eles, como o consumidor do KAM-227. Recusadas: uma
// fila `med-inbound` propria, e a foto so pelo painel.

/** O nome com que este processo se apresenta ao cofre. */
export const SERVICO_DO_COFRE = "worker-canal-entrada";

/**
 * As metricas do MED deste processo. **Uma instancia**, e nao uma por `Med`: o
 * `recepcaoDeMidia` monta um `Med` por pedido, e cada um contava para o seu.
 */
export const METRICAS_DA_MIDIA = new MetricasDoMed();

/** A ligacao `kamba_app` do processo, como o `pg` a da. */
export interface LigacaoDaEntrada {
  query(texto: string, valores?: unknown[]): Promise<{ rows: unknown[] }>;
}

/**
 * O ambiente do MED, lido do `KAMBA_ENV`.
 *
 * Vazio e `dev`, como para as chaves de identidade (`ambienteDasChaves`). Um
 * valor desconhecido **recusa**, como o `ambienteDoOutbound` do consumidor: um
 * `producao` ou um `PROD` lido como `dev` desligava as recusas de arranque em
 * silencio.
 */
export function ambienteDaMidia(env: Readonly<Record<string, string | undefined>>): Ambiente {
  const declarado = (env["KAMBA_ENV"] ?? "").trim();
  if (declarado === "") return "dev";
  if (!isAmbiente(declarado)) {
    throw new Error(`KAMBA_ENV tem de ser dev, staging ou prod para a midia do ${SERVICO_DO_COFRE}`);
  }
  return declarado;
}

/**
 * A base do MED, com o contexto do tenant em **cada** instrucao.
 *
 * O MED nao poe o `app.tenant_id` (ver o `medDe` de `tests_bd/media.bd.test.ts`),
 * e a `media_assets` tem RLS com `FORCE`. **Uma transaccao por instrucao, e nao
 * uma a volta do `receber`**, por tres razoes:
 *
 * 1. a reserva em `pendente` tem de ficar confirmada **antes** da descarga — e
 *    ela que outro *worker* le para devolver `pendente` sem descarregar
 *    (`pipeline.ts`, passo 2); dentro de uma transaccao so, ele ficava a
 *    espera do *lock* da linha durante a descarga inteira;
 * 2. se o `put` correr e a marcacao falhar, a linha fica em `pendente` e e
 *    recuperavel, que e a ordem que o `pipeline.ts` escreve (passo 6 antes do
 *    7); um `ROLLBACK` da transaccao inteira apagava a reserva e deixava o
 *    objecto orfao;
 * 3. nenhuma transaccao fica aberta durante as idas a Meta.
 *
 * Corre na ligacao do processo, que o *worker* usa um *job* de cada vez
 * (`CONCORRENCIA = 1`), e **fora** de qualquer `comTenant` do CHR: o passo 6b
 * do `chr.ts` chama a midia depois de a transaccao da conversa fechar. Um
 * `comTenant` dentro de outro na mesma ligacao recusava (`LigacaoEmUsoError`).
 */
export function sqlDoTenant(ligacao: LigacaoDaEntrada, tenantId: string): ClienteSqlDoMed {
  return {
    query: async <T,>(texto: string, valores?: readonly unknown[]) => {
      const resultado = await comTenant(ligacao, tenantId, () =>
        ligacao.query(texto, valores === undefined ? [] : [...valores]),
      );
      return { rows: resultado.rows as readonly T[] };
    },
  };
}

export interface PortasDaMidia {
  readonly ligacao: LigacaoDaEntrada;
  readonly cofre: CofreDaMidia;
  readonly armazenamento: StorageProvider;
  /** O `fetch` da Graph. Porta para os ensaios. */
  readonly buscar?: Buscar;
  readonly log?: Logger;
  readonly metricas?: MetricasDoMed;
  /** KAM-402: a fila do ficheiro que ficou por guardar. So se chama com o `insiste` do pedido. */
  readonly porRecuperar?: (assetId: string, pedido: PedidoDeMidia) => Promise<void>;
}

/** O `Med` de um pedido: ver a nota da `recepcaoDeMidia`. */
function medDoPedido(o: PortasDaMidia, pedido: PedidoDeMidia): Med {
  const bd = sqlDoTenant(o.ligacao, pedido.tenantId);
  return new Med({
    bd,
    armazenamento: o.armazenamento,
    midia: new ClienteDeMidiaDaGraph({
      token: tokenDaConversa({ cofre: o.cofre, bd, conversationId: pedido.conversationId }),
      ...(o.buscar === undefined ? {} : { buscar: o.buscar }),
      ...(pedido.doCliente === true ? { esperaMaximaMs: ESPERA_DA_IMAGEM_DO_CLIENTE_MS } : {}),
    }),
    avisarAgr: async () => {},
    metricas: o.metricas ?? METRICAS_DA_MIDIA,
    ...(o.log === undefined ? {} : { log: o.log }),
  });
}

/**
 * A recepcao de midia que o CHR chama: um `Med` por pedido.
 *
 * Por pedido porque o *token* e o do **canal da conversa** do pedido
 * (`tokenDaConversa`), e a base e a do **tenant** do pedido (`sqlDoTenant`):
 * as duas portas fecham sobre o pedido, e o `Med` nao guarda estado entre
 * chamadas — as metricas, que guardavam, sao partilhadas.
 *
 * **O `avisarAgr` nao faz nada, e e de proposito.** O sinal do criterio 6 do
 * KAM-020 existe para o caminho em que a descarga corre **fora** do turno, e o
 * AGR nao sabe que a midia falhou. Aqui ela corre **dentro** do turno: o CHR
 * espera pelo resultado, e um `falhou` vai ao AGR na propria invocacao, sem
 * `asset_id` (`chr.ts`, passo 6b). Avisar tambem era um segundo *job* ao AGR
 * pela mesma mensagem — o dono recebia duas respostas. O MED regista o
 * `media_descarga_falhou` na mesma.
 */
export function recepcaoDeMidia(o: PortasDaMidia): RecepcaoDeMidia {
  return async (pedido) => {
    const resultado = await medDoPedido(o, pedido).receber(pedido);
    if (pedido.insiste === true && resultado.estado === "pendente" && o.porRecuperar !== undefined) {
      try {
        await o.porRecuperar(resultado.assetId, pedido);
      } catch (erro) {
        // Ninguem o volta a tentar, e a linha fica `pendente`: ao fim de tres horas o painel diz ao dono que
        // nao chegou. A mensagem segue.
        o.log?.excepcao(erro, "media_por_recuperar_sem_fila");
      }
    }
    return resultado;
  };
}

/** O que a recuperacao de midia usa: as portas da `recepcaoDeMidia`, e uma ligacao por ficheiro. */
export interface PortasDaRecuperacao extends Omit<PortasDaMidia, "ligacao" | "porRecuperar"> {
  readonly ligar: () => Promise<LigacaoDaEntrada & { end(): Promise<void> }>;
}

/**
 * Volta a tentar o ficheiro de um cliente (KAM-402), numa ligacao propria: a do processo trata
 * uma mensagem de cada vez, e uma transaccao dentro de outra recusava-se.
 */
export function recuperacaoDeMidia(o: PortasDaRecuperacao): Recuperar {
  return async (pedido, ultima) => {
    const ligacao = await o.ligar();
    try {
      const resultado = await medDoPedido({ ...o, ligacao }, pedido).recuperar(pedido, ultima);
      o.log?.info({ outcome: `media_recuperada_${resultado?.estado ?? "sem_efeito"}`, tenant_id: pedido.tenantId });
    } finally {
      await ligacao.end().catch(() => {});
    }
  };
}

/** Cada pedido à Graph pela imagem de um cliente, em ms (***proposta***): a fila de entrada espera por ele. */
export const ESPERA_DA_IMAGEM_DO_CLIENTE_MS = 5_000;

export interface ArranqueDaMidia {
  readonly env: Readonly<Record<string, string | undefined>>;
  readonly ligacao: LigacaoDaEntrada;
  readonly porRecuperar?: PortasDaMidia["porRecuperar"];
  readonly log?: Logger;
  readonly buscar?: Buscar;
}

/**
 * A recepcao de midia deste processo, `undefined` em `dev` sem ela, ou a
 * recusa do arranque.
 *
 * - **`staging` e `prod`**: os tres segredos sao obrigatorios no
 *   `Secrets.arrancar` (`ArranqueAbortadoError` sem eles), e o armazenamento
 *   sem configuracao tambem aborta. Nunca se cai para «sem midia» em silencio.
 * - **`dev`**: sem a configuracao do armazenamento ou sem um dos tres
 *   segredos, o processo arranca **sem** midia — a foto vai ao AGR sem
 *   `asset_id`, como antes do KAM-231 — e regista **um** aviso.
 *
 * Exportada para se medir o arranque sem levantar o processo.
 *
 * @throws {ArranqueAbortadoError} em `staging`/`prod`, sem um dos segredos ou
 *   sem a configuracao do armazenamento.
 */
export async function midiaDaEntrada(a: ArranqueDaMidia): Promise<RecepcaoDeMidia | undefined> {
  const portas = await portasDaMidia(a);
  return portas === undefined ? undefined : recepcaoDeMidia(portas);
}

/** As portas da `midiaDaEntrada`, que a recuperacao (KAM-402) tambem usa. Recusa e avisa como ela. */
export async function portasDaMidia(a: ArranqueDaMidia): Promise<PortasDaMidia | undefined> {
  const ambiente = ambienteDaMidia(a.env);
  // KAM-332: o token de cada WABA pelo projecto Doppler dele, se o token de
  // leitura estiver no ambiente; sem ele, o cofre do ambiente, como antes.
  const { cofre: provider } = await cofreDosTokensDoWaba({ base: new EnvSecretProvider({ ambiente, env: a.env }), env: a.env });
  const cofre = await Secrets.arrancar({
    servico: SERVICO_DO_COFRE,
    provider,
    // A KEK abre o criptograma do `token_ref` do canal; as duas do
    // armazenamento assinam o `put` no STO. Obrigatorias onde o inventario as
    // declara obrigatorias; em `dev` o processo arranca sem elas.
    obrigatorios: ambiente === "dev" ? [] : ["kek_token_cliente", "storage_access_key_id", "storage_secret_access_key"],
  });

  let config: StorageConfig;
  try {
    config = lerConfig({ ambiente, env: a.env });
  } catch (erro) {
    if (ambiente !== "dev") {
      // A mensagem do `lerConfig` nomeia as variaveis e nunca os valores.
      const motivo = erro instanceof Error ? erro.message : "configuracao ilegivel";
      throw new ArranqueAbortadoError(SERVICO_DO_COFRE, `armazenamento da midia: ${motivo}`);
    }
    a.log?.warn({ outcome: "midia_desligada_em_dev" });
    return undefined;
  }

  if (ambiente === "dev") {
    // Em `dev` nada e obrigatorio no arranque, e por isso pergunta-se aqui: um
    // processo que ligasse o MED sem a KEK falhava a primeira foto do dono em
    // vez de arrancar sem ela.
    const presentes = await Promise.all(
      [
        cofre.getRing("kek_token_cliente"),
        cofre.getRing("storage_access_key_id"),
        cofre.getRing("storage_secret_access_key"),
      ].map((leitura) => leitura.then(() => true, () => false)),
    );
    if (presentes.includes(false)) {
      a.log?.warn({ outcome: "midia_desligada_em_dev" });
      return undefined;
    }
  }

  return {
    ligacao: a.ligacao,
    cofre,
    armazenamento: criarStorageS3({ config, secrets: cofre }),
    ...(a.porRecuperar === undefined ? {} : { porRecuperar: a.porRecuperar }),
    ...(a.buscar === undefined ? {} : { buscar: a.buscar }),
    ...(a.log === undefined ? {} : { log: a.log }),
  };
}

// ------------------------------------------------------- o consentimento
//
// KAM-329, criterios 3 e 4. O `ConsentGate` do KAM-022 corre no CHR (passo 5c)
// para a mensagem do cliente, e o aviso sai pelo `Saida` do KAM-015 com a
// credencial do canal e o destinatario da identidade, como a resposta do AGR no
// consumidor. **Sem texto em `consent_texts` o gate falha fechado** e a loja
// fica muda: e a decisao do fundador de 2026-12-10 (opcao C), com o texto v1
// semeado so em `staging` (`db/loja_staging.py`).

/** O corpo do `Saida` de uma mensagem do gate: texto, ou texto com os botões do aviso. */
export function corpoDoEnvio(corpo: CorpoDoAviso): Parameters<EnviarResposta>[0]["corpo"] {
  return corpo.botoes.length === 0
    ? { tipo: "texto", texto: corpo.texto }
    : {
        tipo: "botoes",
        texto: corpo.texto,
        botoes: corpo.botoes.map((id) => ({ id, titulo: TITULOS_DOS_BOTOES[id] })),
      };
}

/**
 * As repetições de uma mensagem do gate que não saiu (KAM-343, critério 8, decisão 4A):
 * um *job* com atraso por repetição na fila `hnd-espelho`, todos de uma vez, que o
 * consumidor do anfitrião do HND envia com `doBot: false` (`repeticao/<k>/<chave>`).
 * Enfileirados juntos, e não um depois do outro: um processo que caia entre duas
 * repetições não perde as seguintes. Cada um verifica antes de enviar se alguma coisa já
 * chegou ao cliente depois da falha.
 *
 * A carga leva o corpo: é o texto do aviso, da plataforma, e nunca o do cliente.
 */
export function repeticaoPelaFila(fila: Pick<FilaDoEspelho, "enfileirar">): RepetirAviso {
  return async (destino, corpo, atrasosMs, versao) => {
    let k = 0;
    for (const atrasoMs of atrasosMs) {
      k += 1;
      await fila.enfileirar(
        `repeticao:${k}:${destino.idempotencyKey}`,
        {
          tenant_id: destino.tenantId,
          contact_id: destino.contactId,
          conversation_id: destino.conversationId,
          channel_id: destino.channelId,
          phone_number_id: destino.phoneNumberId,
          // A chave da original: o consumidor conta dela o que saiu e o «PARAR» (a linha falhada).
          original: destino.idempotencyKey,
          chave: chaveDaRepeticao(destino.idempotencyKey, k),
          repeticao: k,
          ultima: k === atrasosMs.length,
          ...(versao === null ? {} : { versao_do_aviso: versao }),
          corpo: corpoDoEnvio(corpo),
        },
        { atrasoMs },
      );
    }
  };
}

/** O `EnviarAviso` do gate sobre um `EnviarResposta`. Um envio recusado e `null`. */
export function avisoPeloEnvio(enviar: EnviarResposta): EnviarAviso {
  return async (destino, corpo) => {
    // Um canal sem credencial que abra recusa o envio, e não o *job*: sem isto o
    // BullMQ repetia a mensagem do cliente até esgotar (achado 3 da revisão).
    const r = await enviar({
      tenantId: destino.tenantId,
      channelId: destino.channelId,
      contactId: destino.contactId,
      conversationId: destino.conversationId,
      phoneNumberId: destino.phoneNumberId,
      idempotencyKey: destino.idempotencyKey,
      corpo: corpoDoEnvio(corpo),
      // Não é o bot: o aviso é da plataforma, e o `PreSendGuard` calava-o numa
      // conversa em `pausada`, que é onde o critério 4 o pede.
      doBot: false,
    }).catch((erro: unknown) => {
      if (erro instanceof CanalSemCredencialError) return null;
      throw erro;
    });
    // KAM-466: uma linha que já existia sem resposta da Meta não prova que saiu. Numa mensagem repetida a chave é a
    // mesma, e dá-la por enviada deixava o cliente sem nada; `null` agenda a repetição, que confere o que já saiu.
    return r !== null && r.ok && !(r.repetido && r.wamid === null) ? (r.wamid ?? r.id) : null;
  };
}

export interface ArranqueDoAviso {
  readonly env: Readonly<Record<string, string | undefined>>;
  readonly ligacao: LigacaoDaEntrada & ClienteSqlDaSaida;
  readonly identidade: Identidade;
  readonly ligacaoDeIdentidade: ClienteDeIdentidade;
  readonly log?: Logger;
}

/**
 * O enviador do aviso deste processo. Em `staging` e `prod` exige a KEK do
 * *token* do canal (o mesmo `Secrets.arrancar` do MED); em `dev` sem ela, o
 * aviso não sai — o gate regista `aviso_nao_saiu` e o AGR não corre.
 */
export async function avisoDaEntrada(a: ArranqueDoAviso): Promise<EnviarAviso> {
  const enviar = await envioDaEntrada(a);
  return enviar === null ? async () => null : avisoPeloEnvio(enviar);
}

/**
 * O `EnviarResposta` deste processo, ou `null` em `dev` sem a KEK: o do aviso do
 * consentimento e o da `mensagem_estatica` (KAM-343).
 */
export async function envioDaEntrada(a: ArranqueDoAviso): Promise<EnviarResposta | null> {
  const ambiente = ambienteDaMidia(a.env);
  // KAM-346: em `dev`, o Graph falso das jornadas do cliente; fora dele a variável recusa.
  const base = baseDaGraphNoAmbiente(ambiente, a.env);
  // KAM-332: o token de cada WABA pelo projecto Doppler dele, se o token de
  // leitura estiver no ambiente; sem ele, o cofre do ambiente, como antes.
  const { cofre: provider } = await cofreDosTokensDoWaba({ base: new EnvSecretProvider({ ambiente, env: a.env }), env: a.env });
  const cofre = await Secrets.arrancar({
    servico: SERVICO_DO_COFRE,
    provider,
    obrigatorios: ambiente === "dev" ? [] : ["kek_token_cliente"],
  });
  if (ambiente === "dev" && !(await cofre.getRing("kek_token_cliente").then(() => true, () => false))) {
    a.log?.warn({ outcome: "aviso_desligado_em_dev" });
    return null;
  }
  // Uma ligação só, a do processo: o CHR trata um *job* de cada vez, e o gate
  // corre fora de qualquer transacção (cada instrução tem a sua).
  return envioPeloSaida({
      tomar: async () => a.ligacao,
      devolver: () => {},
      meta: clienteDaGraphPorCanal({ cofre, ...(base === undefined ? {} : { base }) }),
      destinatario: destinatarioPelaIdentidade({
        identidade: a.identidade,
        tomar: async () => a.ligacaoDeIdentidade,
        devolver: () => {},
      }),
      ...(a.log === undefined ? {} : { log: a.log }),
      // KAM-353: as desistências e a janela fechada dos avisos contam no registo que o `/metrics` expõe.
      metricas: METRICAS_DA_SAIDA,
    });
}

/**
 * O tratamento dos avisos da Meta (KAM-441) e da sincronização (KAM-543): a fila, quem a trata, a volta de hora a hora
 * e a medida de cada minuto.
 *
 * Cada transacção tem a sua ligação, como a do ficheiro do cliente: a do processo é a da entrada, e um canal trancado
 * por outro parava as mensagens de todas as lojas.
 */
async function gestaoDaEntrada(o: {
  readonly urlDaBase: string;
  readonly urlDaFila: string;
  readonly resolvedorBd: Client;
  readonly resolvedor: Pick<ResolvedorDeCanal, "invalidarCanal">;
  readonly log: Logger;
  readonly env: NodeJS.ProcessEnv;
}): Promise<{
  encaminhar(evento: EventoDeEntrada): Promise<void>;
  ingerir(evento: EventoDeEntrada): Promise<void>;
  fechar(): Promise<void>;
}> {
  const fabrica = {
    ligar: async () => {
      const deUmAviso = new Client({
        ...LIMITES_DO_CONSUMO,
        connectionString: o.urlDaBase,
        application_name: "worker-canal:entrada-gestao",
      });
      deUmAviso.on("error", () => {});
      await deUmAviso.connect();
      return deUmAviso;
    },
  };
  const comLigacao = async <T>(trabalho: (bd: Client) => Promise<T>): Promise<T> => {
    const bd = await fabrica.ligar();
    try {
      return await trabalho(bd);
    } finally {
      await bd.end().catch(() => {});
    }
  };
  const naLoja = <T>(tenantId: string, trabalho: (bd: Client) => Promise<T>): Promise<T> =>
    comLigacao((bd) => comTenant(bd, tenantId, () => trabalho(bd)));
  const avisos = new AvisosDaMeta({
    resolvedor: o.resolvedorBd,
    naLoja,
    invalidar: (channelId) => o.resolvedor.invalidarCanal(channelId),
    log: o.log,
    metricasDaCoexistencia: METRICAS_DA_COEXISTENCIA,
  });
  const ambiente = ambienteDaMidia(o.env);
  const base = baseDaGraphNoAmbiente(ambiente, o.env);
  // O mesmo cofre do envio: o token de cada WABA pode viver no projecto Doppler dele (KAM-332).
  const { cofre } = await cofreDosTokensDoWaba({ base: new EnvSecretProvider({ ambiente, env: o.env }), env: o.env });
  const tokenDe = tokenPorCanal(cofre);
  const fila = criarFilaDeGestao(o.urlDaFila);
  await fila.marcarVolta();
  const trabalhador = criarTrabalhadorDeGestao(o.urlDaFila, {
    aviso: (aviso) => avisos.tratar(aviso),
    sincronizacao: async (aviso) => {
      const desfecho = await tratarSincronizacao(
        { resolvedor: o.resolvedorBd, naLoja, log: o.log, metricas: METRICAS_DA_COEXISTENCIA },
        aviso,
      );
      o.log.info({ outcome: `sincronizacao_${desfecho}` });
    },
    volta: () =>
      avisos.volta(async (canal) =>
        lerQualidadeDoNumero({
          token: await comLigacao((bd) => tokenDe(bd, canal)),
          phoneNumberId: canal.phoneNumberId,
          ...(base === undefined ? {} : { base }),
        }),
      ),
    aoFalhar: (erro, carga, ultima) => {
      o.log.excepcao(erro, ultima ? "aviso_da_meta_por_tratar" : "aviso_da_meta_tentativa");
      const kind = (carga as Partial<AvisoDaMeta> | undefined)?.kind;
      if (ultima && kind !== undefined && eDeGestao(kind)) METRICAS_DOS_AVISOS_DA_META.contarAviso(kind, "por_tratar");
    },
  });
  await avisos.medir();
  const medida = setInterval(() => void avisos.medir(), INTERVALO_DA_MEDIDA_MS);
  o.log.info({ outcome: "avisos_da_meta_ligados" });
  return {
    encaminhar: gestaoPelaFila((aviso) => fila.enfileirar(aviso)),
    ingerir: ingestaoPelaFila((aviso) => fila.enfileirarSincronizacao(aviso)),
    async fechar() {
      clearInterval(medida);
      await trabalhador.fechar();
      await fila.fechar().catch(() => {});
    },
  };
}

async function principal(): Promise<void> {
  const urlDaBase = exigir(VARIAVEL_DA_BASE);
  const urlDaFila = exigir(VARIAVEL_DA_FILA);

  const urlDoResolvedor = exigir(VARIAVEL_DO_RESOLVEDOR);
  const urlDaIdentidade = exigir(VARIAVEL_DA_IDENTIDADE);

  // O `application_name` e o `produtor` do `contact.merged` que esta ligacao
  // emite (KAM-282): sem ele o publicador bloqueia o evento.
  const bd = new Client({ connectionString: urlDaBase, ...LIMITES_DA_ENTRADA, application_name: "worker-canal:entrada" });
  // As tres ligacoes vivem o processo inteiro e nao religam: se uma cair, sai-se
  // com o desfecho proprio, e nao pela `excepcao_nao_tratada` (KAM-322).
  sairQuandoCair(bd, "ligacao_da_base_caiu", log);
  await bd.connect();
  const resolvedorBd = new Client({
    connectionString: urlDoResolvedor,
    ...LIMITES_DA_ENTRADA,
    application_name: "worker-canal:entrada-resolvedor",
  });
  sairQuandoCair(resolvedorBd, "ligacao_do_resolvedor_caiu", log);
  await resolvedorBd.connect();
  const identidadeBd = new Client({
    connectionString: urlDaIdentidade,
    ...LIMITES_DA_ENTRADA,
    application_name: "worker-canal:entrada-identidade",
  });
  sairQuandoCair(identidadeBd, "ligacao_da_identidade_caiu", log);
  await identidadeBd.connect();

  // **A guarda do ADR-011, antes de tudo.** E a segunda metade do criterio 5 do
  // KAM-014, e corre antes de se criar o *worker*: um processo que aceite
  // trabalho e so depois descubra que ha Fluxo B na base ja tratou mensagens
  // por um canal que o Piloto nao autoriza. Levanta tambem se `KAMBA_FASE`
  // faltar ou tiver outro valor — um valor desconhecido nao desliga a guarda.
  await verificarArranque(resolvedorBd, process.env);

  const identidade = await identidadeDaEntrada(process.env);
  // O gancho que reaponta conversas numa fusao de contactos. Corre **dentro** da
  // transacao da fusao, com a ligacao e o contexto que o modulo de identidade
  // abriu — e e por isso que o `kamba_identity` tem privilegios por coluna na
  // `conversations` (revisao `0009`). Se lancar, a fusao inteira e desfeita.
  identidade.onContactMerge(async ({ cliente, tenantId, de, para }) => {
    await repontarConversas(cliente, tenantId, de, para);
  });

  // KAM-231: o MED, **antes** de o processo aceitar trabalho. Em `staging` e
  // `prod` recusa aqui sem os segredos ou sem o armazenamento; em `dev` sem
  // eles devolve `undefined`, e o CHR corre sem midia, como antes.
  const imagemDoCliente = process.env[VARIAVEL_DA_IMAGEM_DO_CLIENTE]?.trim() === "ligada";
  const comprovativos = imagemDoCliente && process.env[VARIAVEL_DO_COMPROVATIVO]?.trim() === "ligada";
  const filaDeRecuperar = comprovativos ? criarFilaDeRecuperar(urlDaFila) : undefined;
  const portas = await portasDaMidia({
    env: process.env,
    ligacao: bd,
    log,
    ...(filaDeRecuperar === undefined ? {} : { porRecuperar: filaDeRecuperar.enfileirar }),
  });
  const midia = portas === undefined ? undefined : recepcaoDeMidia(portas);
  if (midia !== undefined) log.info({ outcome: "midia_ligada" });
  // KAM-402: com a flag desligada nao ha fila nem trabalhador.
  const recuperacao =
    portas === undefined || !comprovativos
      ? undefined
      : criarTrabalhadorDeRecuperar(
          urlDaFila,
          recuperacaoDeMidia({
            ...portas,
            ligar: async () => {
              const deUmFicheiro = new Client({
                connectionString: urlDaBase,
                ...LIMITES_DO_CONSUMO,
                application_name: "worker-canal:entrada-ficheiro",
              });
              deUmFicheiro.on("error", () => {});
              await deUmFicheiro.connect();
              return deUmFicheiro;
            },
          }),
          // So a classe e a mensagem de um erro nosso: o `MidiaIndisponivelError` nao leva o endereco.
          (erro) => log.excepcao(erro, "media_por_recuperar_tentativa"),
        );

  const resolvedor = new ResolvedorDeCanal(resolvedorBd);
  // **O consumidor `chr` do `tenant.activated`** (KAM-201): corre aqui, e não
  // no `consumidor.ts`, porque a *cache* que ele esquece é a deste processo. O
  // consumo é `kamba_app` (a marca em `events_consumed` sob a RLS do tenant do
  // envelope), numa ligação por entrega, como no `consumidor.ts`. Cada evento
  // chega a **uma** réplica: ver a nota do `chr/activacao.ts`.
  const activacoes = criarTrabalhadores({
    ligar: async () => {
      const cliente = new Client({
        connectionString: urlDaBase,
        ...LIMITES_DO_CONSUMO,
        application_name: "worker-canal:entrada-activacao",
      });
      await cliente.connect();
      return cliente;
    },
    maximoDeLigacoes: LIGACOES_DE_UM_CONSUMIDOR_LEVE,
    subscricao: { consumer: CONSUMIDOR_DO_CHR, exigeOrdem: false },
    filas: filasDe(CONSUMIDOR_DO_CHR),
    efeito: efeitoDaActivacao(resolvedor),
    metricas: METRICAS,
    url: urlDaFila,
    log: (dados) => log.info({ outcome: `activacao_${String(dados.desfecho)}` }),
  });
  const filaDoAgr = criarFilaDoAgr(urlDaFila);
  // KAM-327: a maquina de modos, antes de o processo aceitar trabalho.
  const maquina = maquinaDaEntrada(bd, log);
  // KAM-329: o enviador do aviso do consentimento, tambem antes.
  // KAM-343: o mesmo envio leva a `mensagem_estatica` de um tenant ou canal suspenso.
  const envio = await envioDaEntrada({
    env: process.env,
    ligacao: bd,
    identidade,
    ligacaoDeIdentidade: identidadeBd,
    log,
  });
  const enviarAviso: EnviarAviso = envio === null ? async () => null : avisoPeloEnvio(envio);
  // KAM-343: a fila `hnd-espelho` (o espelho, as repeticoes do aviso, o pedido que o HND
  // nao recebeu), sobre o mesmo Redis da entrada.
  const filaDoEspelho = criarFilaDoEspelho(urlDaFila);
  // KAM-333: com o HND, o «Falar com a loja» abre uma passagem nele.
  const hnd = process.env[VARIAVEL_DO_HND]?.trim().replace(/\/+$/, "");
  const modoDoConsentimento: MudarModo = hnd
    ? modoPeloHnd({
        hnd,
        credencial: await credencialDoHnd(process.env),
        porta: maquina.portaDoConsentGate(),
        pausar: async (tenantId, conversationId) => {
          await maquina.disparar({ tenantId, conversationId }, "pausa_do_assistente");
        },
        log,
        avisar: enviarAviso,
        fila: filaDoEspelho,
      })
    : maquina.portaDoConsentGate();
  const entrega = new EntregaDoCanal(
    (invocacao) => filaDoAgr.publicar(invocacao),
    tratadorDoEcho({
      bd,
      maquina,
      metricas: METRICAS_DA_COEXISTENCIA,
      log,
      contacto: async (pedido) => {
        const resolvido = await identidade.resolveContact(identidadeBd, pedido);
        // Dentro da transacao do *echo*, que ja tem o contexto deste tenant.
        if (resolvido.evento !== null) {
          await emitirContactMerged(bd, resolvido.evento);
          log.info({ outcome: "contact_merged" });
        }
        return { contactId: resolvido.contactId };
      },
    }),
    // KAM-343: o espelho no Chatwoot.
    { fila: filaDoEspelho, log },
  );

  const chr = new Chr({
    resolvedor,
    contacto: async (pedido) => {
      const resolvido = await identidade.resolveContact(identidadeBd, pedido);
      // O evento `contact.merged` que a fusao devolve e emitido por **quem
      // chama** (KAM-008, `docs/identidade.md` §4), e esse somos nos. Vai para
      // o outbox do KAM-005 com o papel `kamba_app` e contexto de tenant, e o
      // payload e mapeado para o contrato publicado — os nomes divergem, e o
      // `chr/eventos.ts` escreve porque.
      //
      // Emite-se **depois** da transacao da fusao ter confirmado, e o limite
      // esta dito em `docs/chr.md` §5: um `kill -9` entre o `COMMIT` da fusao e
      // esta emissao perde o evento. Pagar a atomicidade exigia dar ao
      // `kamba_identity` o `EXECUTE` do `evt_emitir`, isto e, deixar a
      // identidade emitir qualquer evento.
      if (resolvido.evento !== null) {
        const fusao = resolvido.evento;
        await comTenant(bd, fusao.tenant_id, () => emitirContactMerged(bd, fusao));
        log.info({ outcome: "contact_merged" });
      }
      return { contactId: resolvido.contactId };
    },
    entrega,
    quarentena: async (evento, motivo) =>
      porEmQuarentena(
        bd,
        {
          kind: "desconhecido",
          eventKey: evento.eventKey,
          motivo,
          wabaId: evento.wabaId,
          phoneNumberId: evento.phoneNumberId,
        },
        // **Sem corpo.** A quarentena do KAM-013 guarda o corpo porque sem ele
        // nao se diagnostica um JSON ilegivel; aqui o corpo e legivel e o que
        // falta e o canal — e guardar conteudo de conversa por causa de um
        // canal removido era guardar dados pessoais sem necessidade (ADR-010).
        null,
      ),
    metricas: METRICAS_DO_CHR,
    registar: (campos) => log.info(campos),
    // A ligacao fecha-se aqui e passa-se nos dois sitios: o `comTenant` poe o
    // contexto nela e o trabalho corre nela. Ver a nota de `ComTenant` — e a
    // forma que resolve a variancia dos dois `ClienteSql`, e deixa o CHR sem
    // nenhuma ligacao a mao fora de uma transacao com contexto.
    comTenant: (tenant, trabalho) => comTenant(bd, tenant, () => trabalho(bd)),
    ...(midia === undefined ? {} : { midia }),
    // KAM-384: a imagem do cliente guarda-se, e a legenda dela lê-se como texto.
    imagemDoCliente,
    // KAM-402: o PDF e a nova tentativa, de quem tem uma transferencia por pagar.
    comprovativos,
    // KAM-534: o assistente de uma loja que não pagou a mensalidade cala-se. Desligada por omissão.
    paragem: paragemLigada(process.env),
    continuarEscrito: process.env[VARIAVEL_DO_CONTINUAR_ESCRITO]?.trim() === "ligada",
    botaoComPessoa: respostaAoBotaoMudo(enviarAviso, log),
    // KAM-395: o pin do cliente entra, cifrado, na morada que se esta a recolher.
    ...(process.env[BANDEIRA_DA_MORADA]?.trim() === "1"
      ? {
          pin: async (pedido: Parameters<PinDoCliente>[0]) => {
            // Só o desfecho: nem o contacto nem as coordenadas.
            const guardado = await juntarPin(identidade, identidadeBd, pedido);
            log.info({ outcome: guardado ? "pin_guardado" : "pin_sem_morada" });
          },
        }
      : {}),
    // KAM-327: a mensagem do cliente fora de `bot` e o `cliente_escreveu`.
    modos: async (alvo) => (await maquina.disparar(alvo, "cliente_escreveu")).modo,
    // KAM-329: o `ConsentGate` antes do AGR, e a reactivacao de `pausada`.
    consentimento: consentimentoPelaMaquina({
      gate: (tenantId) =>
        new ConsentGate({
          bd: comTenantPorInstrucao(bd, tenantId),
          enviar: enviarAviso,
          modo: modoDoConsentimento,
          // KAM-343, critério 8: só com o HND, que é quem drena a fila e envia.
          ...(hnd ? { repetir: repeticaoPelaFila(filaDoEspelho) } : {}),
          log,
          metricas: METRICAS_DO_CONSENTIMENTO,
        }),
      maquina,
      // KAM-343, decisão 3A: o «Falar com um colega» em `pausada` abre a passagem pela
      // mesma porta do «Falar com a loja», sem prova de consentimento.
      colega: modoDoConsentimento,
    }),
  });

  // KAM-441: com a flag desligada nao ha fila nem trabalhador.
  const gestao =
    process.env[VARIAVEL_DOS_AVISOS_DA_META]?.trim() === "ligada"
      ? await gestaoDaEntrada({ urlDaBase, urlDaFila, resolvedorBd, resolvedor, log, env: process.env })
      : undefined;

  const encaminhador = encaminhadorDaEntrada({
    chr,
    resolvedor,
    bd,
    log,
    ...(envio === null ? {} : { estatica: mensagemEstatica(envio, log) }),
    ...(gestao === undefined ? {} : { gestao: gestao.encaminhar, ingestao: gestao.ingerir }),
  });
  // O `log` da biblioteca tem *allowlist* de campos (`docs/tecnica/08` §7.3), e
  // é o `tratarCorpo` que escolhe o que lá cabe: o `outcome`, o `msg_id` já
  // opaco e o `wa_type` da lista fechada. **Nada do corpo passa por aqui**.
  const registar: Registo = (campos) => log.info(campos);

  const consumo = criarTrabalhadorDeEntrada({
    url: urlDaFila,
    tratar: async (trabalho) => {
      // O resumo recalcula-se a partir do corpo, e não se lê do *job*: o
      // `jobId` é o mesmo valor, mas vem do BullMQ, e a `event_key` de um
      // corpo sem `entry` utilizável não deve depender de a fila ter
      // preservado o identificador do *job*.
      const resumo = sha256Hex(Buffer.from(trabalho.corpo, "base64"));
      await tratarCorpo(
        bd,
        trabalho,
        encaminhador,
        resumo,
        registar,
        (desfecho) => {
          // `quarentena` nao chega aqui: o `tratarCorpo` so chama este contador
          // para o que passou pelo `registarEvento`.
          if (desfecho !== "quarentena") {
            METRICAS_DO_WORKER.contar(METRICA_ENTRADAS, desfecho);
          }
        },
        (motivo) => METRICAS_DO_WORKER.contar(METRICA_EM_QUARENTENA, motivo),
      );
    },
    // Sai o codigo e a classe do erro, nunca a mensagem: um
    // `permission denied for table unrouted_events` nao leva conteudo, mas um
    // erro de `pg` pode levar a instrucao com os parametros, e os parametros
    // deste caminho sao o corpo do webhook.
    aoFalhar: (erro) => {
      METRICAS_DO_WORKER.contar(METRICA_FALHAS);
      log.excepcao(erro, "entrada_falhou");
    },
  });

  // `hostname` explicito, e nao a omissao do Node — que e `::`/`0.0.0.0`.
  // O `services/gwy/src/server.ts` fixa a regra e escreve a razao: `specs/01`
  // §6 principio 7 e o DoD do KAM-001, «nada alem de localhost». Correr este
  // processo a mao numa rede partilhada nao pode abrir o `/metrics` a essa
  // rede; dentro de um contentor e o `Dockerfile` que poe `HOST=0.0.0.0`.
  //
  // O `publicador.ts` e o `consumidor.ts` tem o defeito (sao anteriores a este
  // ticket, e esta na revisao adversarial do KAM-013); aqui segue-se o
  // `server.ts` e nao o padrao deles.
  const servidor = serve({
    fetch: criarApp(log).fetch,
    hostname: process.env.HOST?.trim() || "127.0.0.1",
    port: porta(),
  });
  log.info({ outcome: "service_started" });

  const paragem = new AbortController();
  for (const sinal of ["SIGTERM", "SIGINT"] as const) {
    process.on(sinal, () => paragem.abort());
  }
  await new Promise<void>((resolver) => {
    paragem.signal.addEventListener("abort", () => resolver(), { once: true });
  });

  // Os *workers* primeiro: fechar a ligação debaixo de um *job* a correr fazia
  // a escrita dele morrer a meio, e o evento voltava à fila. É a mesma ordem do
  // `trabalhador_bullmq.ts`, e pela mesma razão.
  await consumo.fechar();
  await activacoes.fechar();
  await recuperacao?.fechar();
  await gestao?.fechar();
  servidor.close();
  await filaDoAgr.fechar().catch(() => {});
  await filaDoEspelho.fechar().catch(() => {});
  await filaDeRecuperar?.fechar().catch(() => {});
  await bd.end().catch(() => {});
  await identidadeBd.end().catch(() => {});
  await resolvedorBd.end().catch(() => {});
}

if (import.meta.main) {
  try {
    await principal();
  } catch (erro) {
    // O kubelet religa o contentor que o `sairQuandoCair` fez sair, e a base pode
    // ainda estar em baixo: o `connect` recusado sai com desfecho proprio, e nao
    // pela `excepcao_nao_tratada` (KAM-322, criterio 6).
    log.excepcao(erro, "arranque_falhou");
    process.exit(1);
  }
}
