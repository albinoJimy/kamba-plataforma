/**
 * O processo do consumidor de eventos (KAM-006).
 *
 * É o terceiro processo do `worker-canal`, ao lado do `server.ts` e do
 * `publicador.ts`, e a razão de ser um processo e não um módulo do servidor é a
 * mesma do publicador: escala com réplicas, não com concorrência por fila.
 *
 * ## O que faz, por esta ordem
 *
 * 0. **Liga-se duas vezes, com dois papéis.** O consumo é `kamba_app`, sob
 *    RLS; o reconciliador e o *gauge* da DLQ são `kamba_batch`, que vê todos os
 *    tenants. Ver `VARIAVEL_DA_OPERACAO`.
 * 1. **Verifica o arranque** (critério 7): se houver uma subscrição de
 *    `payment.*` com `exige_ordem = false`, **não arranca**. A restrição
 *    `evt_subscricoes_payment_exige_ordem` da revisão 0005 faz a configuração
 *    errada ser recusada pela base; esta verificação é a outra metade, e
 *    continua a valer se alguém largar a restrição.
 * 2. Levanta um *worker* por partição da sua subscrição (16 filas, §6.5).
 * 3. Corre o **reconciliador** a cada cinco minutos, com o seu próprio *lock*
 *    consultivo (§6.5), e publica a métrica `evt_dlq_open` na mesma passagem —
 *    é a ligação de operação que lê a DLQ, e não a de consumo.
 * 4. Serve `/metrics`, como o publicador, na sua porta.
 *
 * ## O efeito, escolhido pelo nome do consumidor
 *
 * Até ao KAM-224 o processo trazia só o **esqueleto**, com um efeito que
 * registava e mais nada. Hoje o `KAMBA_CONSUMER` escolhe-o (`efeitoDoConsumidor`):
 *
 * - `outbound` — a resposta do AGR de canal `whatsapp` (`agent.replied`), pelo
 *   `Saida` do KAM-015 (`@kamba/core-ts/resposta`), com as duas portas de
 *   produção do KAM-227 (`portasDoOutbound`): o cliente da Graph de cada canal,
 *   pelo `token_ref` e pela `kek_token_cliente`, e o destinatário pela
 *   identidade do KAM-008, numa terceira ligação, `kamba_identity`.
 * - qualquer outro — o esqueleto, que regista e mais nada.
 *
 * ## O arranque do `outbound` em `prod`, medido
 *
 * As portas montam-se **antes** de levantar *workers*, e cada uma recusa o que
 * não deve servir: o `Secrets.arrancar` recusa sem a `kek_token_cliente`, e o
 * `Identidade.arrancar` recusa, com `KAMBA_ENV=prod`, sem a KEK das DEK de
 * contacto (`ChavesDeIdentidadeEmFaltaError`). As chaves vêm do ambiente que o
 * lançador do cofre enche (ADR-L002): é a decisão do fundador de 2026-11-20, que
 * fechou a contradição 2 do `docs/identidade.md` §8 e emendou o critério 9 do
 * KAM-008. Com o cofre completo, **arranca em `prod`**.
 */

import { serve } from '@hono/node-server';
import {
  ESPERA_PELA_CONVERSA_MS,
  LIMITES_DA_IDENTIDADE,
  LIMITES_DO_CONSUMO,
  LIMITES_DO_ENVIO,
  healthz,
  sairQuandoCair,
  vigiarConjunto,
} from '@kamba/core-ts';
import { type Logger, instalar } from '@kamba/core-ts/logger';
import { Hono } from 'hono';
import pg, { Client } from 'pg';

import { BaseDaGraphRecusadaError, VARIAVEL_DA_BASE_DA_GRAPH, baseDaGraph } from './graph_de_dev.ts';
import { SERVICE, VERSION } from './meta.ts';
import {
  INTERVALO_POR_OMISSAO,
  LOCK_DO_RECONCILIADOR,
  METRICAS,
  METRICA_RETENTATIVAS,
  SQL_ELEGER,
  SQL_LARGAR,
  SQL_PAYMENT_SEM_ORDEM,
  esperar,
  filasDe,
  publicarAbertas,
  publicarLigacoes,
  reporUmaVez,
} from '@kamba/core-ts/eventos';
import type { Efeito } from '@kamba/core-ts/eventos';
import { FilasBullmq } from '@kamba/core-ts/eventos/filas_bullmq';
import { criarTrabalhadores } from '@kamba/core-ts/eventos/trabalhador_bullmq';
import { EnvKeyProvider, Identidade, type ClienteDeIdentidade } from '@kamba/core-ts/identity';
import { REF_DA_KEK } from '@kamba/core-ts/onboarding';
import { METRICAS_DOS_MODOS, type MetricasDosModos } from '@kamba/core-ts/modos';
import { METRICAS_DA_SAIDA, type MetricasDaSaida, type ObterDestinatario } from '@kamba/core-ts/outbound';
import {
  CONSUMIDOR_DO_OUTBOUND,
  MarcasPorGravar,
  arteDoSto,
  clienteDaGraphPorCanal,
  destinatarioPelaIdentidade,
  efeitoDoOutbound,
  envioPeloSaida,
  moradaPelaIdentidade,
  nomePelaIdentidade,
  origemDasPaginas,
  type ClienteDoCanal,
  type DesfechoDaResposta,
  type LerArte,
  type LerMoradaDoResumo,
  type LerNome,
  type LigacaoDoEnvio,
} from '@kamba/core-ts/resposta';
import {
  ArranqueAbortadoError,
  EnvSecretProvider,
  Secrets,
  cofreDosTokensDoWaba,
  isAmbiente,
  type Ambiente,
} from '@kamba/core-ts/secrets';
import { criarStorageS3, lerConfig } from '@kamba/core-ts/storage';

export { BaseDaGraphRecusadaError, VARIAVEL_DA_BASE_DA_GRAPH } from './graph_de_dev.ts';

const log = instalar(SERVICE);

/** A porta do `/metrics` deste processo. A do publicador é a 3011. */
export const PORTA_POR_OMISSAO = 3012;

const VARIAVEL_DA_BASE = 'KAMBA_CONSUMIDOR_DB_URL';
/**
 * A ligação de **operação**, que é outro papel.
 *
 * O consumo corre como `kamba_app`: tem `INSERT` em `events_consumed` e na DLQ,
 * está sujeito à RLS e vê só o tenant do evento que tem em mão. O
 * reconciliador e o *gauge* da DLQ são outra coisa — leem `evt_subscricoes`, o
 * arquivo e a DLQ **de todos os tenants** para descobrir o que se perdeu —, e
 * isso é trabalho de `kamba_batch`, que tem `BYPASSRLS` e é auditado
 * (`docs/tecnica/08` §3.3). Dar à ligação do consumo os privilégios da
 * operação era dar ao caminho do dinheiro a visão de toda a plataforma.
 */
const VARIAVEL_DA_OPERACAO = 'KAMBA_CONSUMIDOR_OPS_DB_URL';
const VARIAVEL_DA_FILA = 'KAMBA_QUEUE_URL';
/**
 * A ligação da **identidade de contacto**, só do `outbound` (KAM-227).
 *
 * `kamba_identity` é o único papel de serviço com `SELECT` na
 * `contact_endpoints` e na `contact_deks`: é por ela que se lê o BSUID ou o
 * telefone de quem recebe a resposta. O consumo (`kamba_app`) não os vê.
 */
const VARIAVEL_DA_IDENTIDADE = 'KAMBA_CONSUMIDOR_IDENTITY_DB_URL';
/** O ambiente do cofre e das chaves de identidade. Sem omissão para o `outbound`. */
const VARIAVEL_DO_AMBIENTE = 'KAMBA_ENV';
const VARIAVEL_DO_CONSUMER = 'KAMBA_CONSUMER';
const VARIAVEL_DA_PORTA = 'CONSUMIDOR_PORT';

function exigir(nome: string): string {
  const valor = process.env[nome];
  if (valor === undefined || valor.trim() === '') {
    throw new Error(`falta a variável de ambiente ${nome}`);
  }
  return valor;
}

function porta(): number {
  const bruto = process.env[VARIAVEL_DA_PORTA];
  if (bruto === undefined || bruto.trim() === '') return PORTA_POR_OMISSAO;
  const valor = Number(bruto);
  if (!Number.isInteger(valor) || valor < 1 || valor > 65_535) {
    throw new Error(`${VARIAVEL_DA_PORTA} inválida: ${bruto}`);
  }
  return valor;
}

export class ArranqueRecusadoError extends Error {
  readonly subscricoes: readonly string[];

  constructor(subscricoes: readonly string[]) {
    super(
      'arranque recusado: há subscrições de pagamento sem ordem — ' +
        `${subscricoes.join(', ')}. Aplicar «paga» antes de «aguarda_pagamento» é ` +
        'uma transição inválida, e sem ordem ela é possível (KAM-006, critério 7)',
    );
    this.name = 'ArranqueRecusadoError';
    this.subscricoes = subscricoes;
  }
}

/**
 * O consumidor `outbound` sem o cliente da Meta ou sem o destinatário.
 *
 * Arrancar sem eles era consumir as respostas e recusá-las todas — ou pior,
 * enviá-las sem destinatário. Sai antes de levantar *workers*, e os eventos
 * esperam nas filas (KAM-224). Desde o KAM-227 o processo monta as duas de
 * produção (`portasDoOutbound`), e esta recusa fica como a guarda da ligação:
 * um `outbound` montado sem elas não chega a consumir.
 */
export class SaidaSemPortasError extends Error {
  readonly emFalta: readonly string[];

  constructor(emFalta: readonly string[]) {
    super(
      `o consumidor ${CONSUMIDOR_DO_OUTBOUND} precisa de ${emFalta.join(' e ')}: ` +
        'sem eles nenhuma resposta do AGR sai pelo WhatsApp (as de producao: portasDoOutbound, KAM-227)',
    );
    this.name = 'SaidaSemPortasError';
    this.emFalta = emFalta;
  }
}

/** As portas que o `outbound` precisa. Uma `null` é uma porta por ligar. */
export interface PortasDoOutbound {
  readonly meta: ClienteDoCanal | null;
  readonly destinatario: ObterDestinatario | null;
  /** O nome do cliente no resumo do pedido (KAM-398). */
  readonly nome?: LerNome | undefined;
  /** A morada de entrega no mesmo resumo (KAM-398). */
  readonly morada?: LerMoradaDoResumo | undefined;
  /** A origem das páginas públicas, para o endereço da cópia dos dados (KAM-576). */
  readonly origem?: string | null | undefined;
  /**
   * O leitor da arte no STO (KAM-246). `null` só em `dev` sem armazenamento: uma
   * resposta com imagem recua então pela escada (`ArteSemLeitorError`), e o texto
   * não sai sem ela. Em `staging` e `prod` o `portasDoOutbound` recusa sem ele.
   */
  readonly arte?: LerArte | null;
  /** Toma uma ligação `kamba_app` própria para o `Saida`. */
  readonly tomar: () => Promise<LigacaoDoEnvio>;
  readonly devolver: (ligacao: LigacaoDoEnvio, erro?: unknown) => Promise<void> | void;
  readonly aoTratar?: (desfecho: DesfechoDaResposta, motivo?: string) => void;
  /**
   * O rasto do `Saida` e do guarda (KAM-353, I1 e I3): o registo e as métricas que o
   * `/metrics` deste processo expõe. Sem eles a janela fechada, a desistência da Graph e a
   * supressão sem substituta não deixavam rasto nenhum fora da base.
   */
  readonly log?: Logger;
  readonly metricas?: MetricasDaSaida;
  readonly metricasDosModos?: MetricasDosModos;
  /** Os envios cuja marca a base recusou (KAM-462): sem ela, um limite repetia a mensagem. */
  readonly marcas?: MarcasPorGravar;
}

/**
 * O efeito do consumidor, pelo nome. Exportada para se ensaiar sem processo.
 *
 * O `outbound` monta o `Saida` (`envioPeloSaida`) e recusa sem as duas portas;
 * os outros nomes ficam com o efeito do esqueleto.
 */
export function efeitoDoConsumidor(consumer: string, portas: PortasDoOutbound): Efeito {
  if (consumer !== CONSUMIDOR_DO_OUTBOUND) return async () => {};
  const emFalta = [
    ...(portas.meta === null ? ['o cliente da Meta'] : []),
    ...(portas.destinatario === null ? ['o destinatario'] : []),
  ];
  if (portas.meta === null || portas.destinatario === null) {
    throw new SaidaSemPortasError(emFalta);
  }
  return efeitoDoOutbound(
    envioPeloSaida({
      tomar: portas.tomar,
      devolver: portas.devolver,
      meta: portas.meta,
      destinatario: portas.destinatario,
      ...(portas.nome === undefined ? {} : { nome: portas.nome }),
      ...(portas.morada === undefined ? {} : { morada: portas.morada }),
      ...(portas.origem === undefined ? {} : { origem: portas.origem }),
      ...(portas.log === undefined ? {} : { log: portas.log }),
      ...(portas.metricas === undefined ? {} : { metricas: portas.metricas }),
      ...(portas.metricasDosModos === undefined ? {} : { metricasDosModos: portas.metricasDosModos }),
      ...(portas.marcas === undefined ? {} : { marcas: portas.marcas }),
      esperaPelaConversaMs: ESPERA_PELA_CONVERSA_MS,
    }),
    {
      ...(portas.aoTratar === undefined ? {} : { aoTratar: portas.aoTratar }),
      ...(portas.arte === undefined || portas.arte === null ? {} : { lerArte: portas.arte }),
    },
  );
}

/** As portas de produção do `outbound`, e o que fechar no fim. */
export interface PortasDeProducao {
  readonly meta: ClienteDoCanal;
  readonly destinatario: ObterDestinatario;
  /** O nome do cliente no resumo do pedido (KAM-398). */
  readonly nome: LerNome;
  /** A morada de entrega no mesmo resumo (KAM-398). */
  readonly morada: LerMoradaDoResumo;
  /** A origem das páginas públicas (KAM-576). `null` sem a variável: a cópia não se dá, e diz-se ao cliente. */
  readonly origem: string | null;
  /** O leitor da arte (KAM-246). `null` só em `dev`, sem armazenamento configurado. */
  readonly arte: LerArte | null;
}

/** De quanto em quanto tempo se contam as ligações à base, *proposta*. */
const INTERVALO_DAS_LIGACOES_MS = 30_000;
/** O nome do processo no cofre e nas recusas de arranque. */
const SERVICO_DO_CONSUMIDOR = 'worker-canal-consumidor';

/**
 * As duas credenciais do STO, para ler a arte (KAM-246). Obrigatórias em
 * `staging` e `prod`, como a KEK; o consumidor só lê (`head` e `get`).
 */
const CREDENCIAIS_DO_ARMAZENAMENTO = ['storage_access_key_id', 'storage_secret_access_key'] as const;

/** O que o `portasDoOutbound` pede ao processo: o ambiente e a ligação de identidade. */
export interface ArranqueDoOutbound {
  readonly env: Readonly<Record<string, string | undefined>>;
  /** Toma uma ligação `kamba_identity`. Em produção, de um *pool* pequeno. */
  readonly tomarIdentidade: () => Promise<ClienteDeIdentidade>;
  readonly devolverIdentidade: (ligacao: ClienteDeIdentidade, erro?: unknown) => Promise<void> | void;
}

/**
 * O ambiente declarado para o `outbound`. Um valor desconhecido não vale `dev`.
 *
 * É aqui que a base da Graph se recusa fora de `dev` (KAM-265): **definida** é
 * recusada, também vazia, e o valor não se lê.
 *
 * @throws {BaseDaGraphRecusadaError} em `staging` e `prod`, com a variável definida.
 */
export function ambienteDoOutbound(env: Readonly<Record<string, string | undefined>>): Ambiente {
  const declarado = (env[VARIAVEL_DO_AMBIENTE] ?? '').trim();
  if (!isAmbiente(declarado)) {
    throw new Error(`${VARIAVEL_DO_AMBIENTE} tem de ser dev, staging ou prod para o ${CONSUMIDOR_DO_OUTBOUND}`);
  }
  if (declarado !== 'dev' && env[VARIAVEL_DA_BASE_DA_GRAPH] !== undefined) {
    throw new BaseDaGraphRecusadaError('só existe em dev');
  }
  return declarado;
}


/**
 * Monta as duas portas de produção do `outbound` (KAM-227), ou recusa.
 *
 * Exportada para se medir o arranque sem levantar o processo: é o critério 3, e
 * as recusas são as do cofre e da identidade, não deste ficheiro.
 *
 * @throws {BaseDaGraphRecusadaError} com a base da Graph fora de `dev`, ou sem forma.
 * @throws {ArranqueAbortadoError} sem a `kek_token_cliente` no cofre.
 * @throws {ChavesDeIdentidadeEmFaltaError} em `prod`, sem a `kek_contact_dek`.
 */
export async function portasDoOutbound(a: ArranqueDoOutbound): Promise<PortasDeProducao> {
  const ambiente = ambienteDoOutbound(a.env);
  const base = baseDaGraph(a.env);
  // KAM-332: o token de cada WABA pelo projecto Doppler dele, se o token de
  // leitura estiver no ambiente; sem ele, o cofre do ambiente, como antes.
  const { cofre: provider } = await cofreDosTokensDoWaba({
    base: new EnvSecretProvider({ ambiente, env: a.env }),
    env: a.env,
  });
  const cofre = await Secrets.arrancar({
    servico: SERVICO_DO_CONSUMIDOR,
    provider,
    // Obrigatórias onde o inventário as declara obrigatórias (`staging`, `prod`).
    // Em `dev` o processo arranca sem elas, e cada envio sobe o erro do cofre.
    obrigatorios: ambiente === 'dev' ? [] : [REF_DA_KEK, ...CREDENCIAIS_DO_ARMAZENAMENTO],
  });
  // O armazenamento da arte (KAM-246): em `staging` e `prod` não arranca sem ele;
  // em `dev` arranca, e uma resposta com imagem espera na escada.
  let arte: LerArte | null = null;
  try {
    arte = arteDoSto(criarStorageS3({ config: lerConfig({ ambiente, env: a.env }), secrets: cofre }));
  } catch (erro) {
    if (ambiente !== 'dev') {
      // A mensagem do `lerConfig` nomeia as variáveis e nunca os valores.
      const motivo = erro instanceof Error ? erro.message : 'configuracao ilegivel';
      throw new ArranqueAbortadoError(SERVICO_DO_CONSUMIDOR, `armazenamento da arte: ${motivo}`);
    }
  }
  const identidade = await Identidade.arrancar({
    chaves: new EnvKeyProvider({ ambiente, env: a.env }),
    env: a.env,
    // Só o `lerEndpoints` e o `comAbertura` do nome e da morada: o *pepper* do HMAC não chega a este processo.
    soLeEndpoints: true,
  });
  return {
    meta: clienteDaGraphPorCanal({ cofre, ...(base === undefined ? {} : { base }) }),
    destinatario: destinatarioPelaIdentidade({
      identidade,
      tomar: a.tomarIdentidade,
      devolver: a.devolverIdentidade,
    }),
    nome: nomePelaIdentidade({ identidade, tomar: a.tomarIdentidade, devolver: a.devolverIdentidade, log }),
    morada: moradaPelaIdentidade({ identidade, tomar: a.tomarIdentidade, devolver: a.devolverIdentidade, log }),
    origem: origemDasPaginas(a.env),
    arte,
  };
}

/**
 * Recusa o arranque com uma subscrição de pagamento sem ordem.
 *
 * Exportada para ser exercitada sem levantar o processo: é o critério 7, e um
 * teste que levantasse o processo inteiro para o ver falhar provava menos e
 * demorava mais.
 */
export async function exigirOrdemNosPagamentos(bd: {
  query(sql: string, parametros?: readonly unknown[]): Promise<{ rows: Record<string, unknown>[] }>;
}): Promise<void> {
  const { rows } = await bd.query(SQL_PAYMENT_SEM_ORDEM);
  if (rows.length === 0) return;
  throw new ArranqueRecusadoError(
    rows.map((linha) => `${String(linha.consumer)}/${String(linha.tipo)}`),
  );
}

export function criarApp(): Hono {
  const app = new Hono();
  app.get('/healthz', (c) => c.json(healthz(SERVICE, VERSION)));
  app.get('/metrics', (c) =>
    // KAM-353: as da saída e as do guarda também, para as regras de alerta das recusas.
    c.text(`${METRICAS.exposicao()}${METRICAS_DA_SAIDA.exposicao()}${METRICAS_DOS_MODOS.exposicao()}`, 200, {
      'content-type': 'text/plain; version=0.0.4; charset=utf-8',
    }),
  );
  return app;
}

async function principal(): Promise<void> {
  const consumer = exigir(VARIAVEL_DO_CONSUMER);
  if (consumer === CONSUMIDOR_DO_OUTBOUND) {
    // Antes da base: uma base em baixo não esconde a recusa (KAM-265).
    ambienteDoOutbound(process.env);
    baseDaGraph(process.env);
  }
  const urlDaBase = exigir(VARIAVEL_DA_BASE);
  const urlDaOperacao = exigir(VARIAVEL_DA_OPERACAO);
  const urlDaFila = exigir(VARIAVEL_DA_FILA);

  // A verificação de arranque lê `evt_subscricoes`, que `kamba_app` não vê:
  // é leitura de operação, e corre na ligação de operação.
  const operacao = new Client({ connectionString: urlDaOperacao, application_name: `worker-canal:${consumer}-operacao` });
  // O reconciliador usa-a o processo inteiro, e ela nao religa (KAM-322).
  sairQuandoCair(operacao, 'ligacao_da_operacao_caiu', log);
  await operacao.connect();
  await exigirOrdemNosPagamentos(operacao);

  // O `Saida` corre numa ligação própria, e não na do consumo: ver a nota do
  // `efeito.ts` de `@kamba/core-ts/resposta`. Um conjunto pequeno, tomado por
  // envio. As duas portas de produção montam-se **antes** de levantar
  // *workers*, e recusam aqui: ver «O arranque do `outbound` em `prod`».
  const envios = new pg.Pool({
    connectionString: urlDaBase,
    max: 4, ...LIMITES_DO_ENVIO,
    application_name: `worker-canal:${consumer}-envio`,
  });
  vigiarConjunto(envios, 'ligacao_do_envio_caiu', log);
  let identidades: pg.Pool | null = null;
  let producao: PortasDeProducao | null = null;
  if (consumer === CONSUMIDOR_DO_OUTBOUND) {
    const pool = new pg.Pool({
      connectionString: exigir(VARIAVEL_DA_IDENTIDADE),
      max: 2, ...LIMITES_DA_IDENTIDADE,
      application_name: `worker-canal:${consumer}-identidade`,
    });
    vigiarConjunto(pool, 'ligacao_da_identidade_caiu', log);
    identidades = pool;
    producao = await portasDoOutbound({
      env: process.env,
      tomarIdentidade: async () => pool.connect(),
      devolverIdentidade: (ligacao, erro) =>
        (ligacao as pg.PoolClient).release(erro instanceof Error ? erro : undefined),
    });
  }
  const tomar = async (): Promise<LigacaoDoEnvio> => envios.connect();
  const devolver = (ligacao: LigacaoDoEnvio, erro?: unknown): void =>
    (ligacao as pg.PoolClient).release(erro instanceof Error ? erro : undefined);
  const marcas = new MarcasPorGravar({
    tomar,
    devolver,
    // A marca vai ser tentada outra vez por causa de um erro: é a contagem que já existe.
    aoGuardar: () => METRICAS.contar(METRICA_RETENTATIVAS, 'erro'),
    log,
  });
  const efeito = efeitoDoConsumidor(consumer, {
    meta: producao?.meta ?? null,
    destinatario: producao?.destinatario ?? null,
    nome: producao?.nome,
    morada: producao?.morada,
    origem: producao?.origem,
    arte: producao?.arte ?? null,
    tomar,
    devolver,
    marcas,
    // O motivo não vai ao registo: o `outcome` tem gramática fechada, e o
    // desfecho chega para a métrica. O detalhe vive na `outbound_messages`.
    aoTratar: (desfecho) => log.info({ outcome: `resposta_${desfecho}` }),
    // KAM-353: o motivo de uma recusa (`janela_fechada`, `envio_recusado`, `envio_a_corrigir`, `suprimido_*`) vai
    // ao registo pelo `Saida` e pelo guarda, e as métricas deles saem no `/metrics`.
    log,
    metricas: METRICAS_DA_SAIDA,
    metricasDosModos: METRICAS_DOS_MODOS,
  });

  const consumo = criarTrabalhadores({
    // Uma ligação por entrega, de um conjunto pequeno: ver o `conjuntoDoConsumo`.
    ligar: async () => {
      // O nome é o `produtor` do `conversation.notice_held` (KAM-561): sem ele, o publicador recusa-o.
      const cliente = new Client({
        connectionString: urlDaBase,
        ...LIMITES_DO_CONSUMO,
        application_name: `worker-canal:${consumer}`,
      });
      await cliente.connect();
      return cliente;
    },
    // O `outbound` corre com a ordem da sua subscricao (`false`, revisao
    // `*_resposta_do_agr.py`); o esqueleto mantem a exigida.
    subscricao: { consumer, exigeOrdem: consumer !== CONSUMIDOR_DO_OUTBOUND },
    filas: filasDe(consumer),
    // Pelo nome do consumidor: ver a docstring.
    efeito,
    metricas: METRICAS,
    url: urlDaFila,
    // O `log` da biblioteca tem *allowlist* de campos (`docs/tecnica/08`
    // §7.3): `consumer`, `fila` e `event_id` **não** estão nela, e um campo
    // fora dela é erro de compilação — que é como deve ser, porque um
    // `event_id` num registo é um identificador a mais. Fica o desfecho, e o
    // detalhe vive na base (`events_consumed`, `events_dlq`).
    log: (dados) => log.info({ outcome: `consumo_${String(dados.desfecho)}` }),
  });
  log.info({ outcome: 'service_started' });

  const filas = new FilasBullmq({ url: urlDaFila });
  const paragem = new AbortController();
  for (const sinal of ['SIGTERM', 'SIGINT'] as const) {
    process.on(sinal, () => {
      paragem.abort();
      // Já, e outra vez no fim: o fecho espera pelo envio a meio, e o prazo do cluster é curto (KAM-462).
      void marcas.fechar();
    });
  }

  const servidor = serve({ fetch: criarApp().fetch, port: porta() });

  // As ligações em uso (KAM-494), com ritmo próprio: o alerta olha para cinco minutos, que é uma volta inteira do
  // reconciliador. Pela ligação de operação, que já está aberta: com a base cheia, uma nova era recusada, e era aí
  // que a série fazia falta.
  const contarLigacoes = setInterval(() => {
    void publicarLigacoes(operacao, METRICAS).catch((erro: unknown) => log.excepcao(erro, 'ligacoes_por_contar'));
  }, INTERVALO_DAS_LIGACOES_MS);

  // O reconciliador, com o **seu** lock: amarrá-lo ao do publicador fazia uma
  // réplica em espera para publicar ficar em espera para repor. Corre na
  // ligação de operação, que já está aberta desde a verificação de arranque.
  try {
    while (!paragem.signal.aborted) {
      const { rows } = await operacao.query(SQL_ELEGER, [LOCK_DO_RECONCILIADOR]);
      if (rows[0]?.lider === true) {
        await reporUmaVez({ bd: operacao, filas });
        await publicarAbertas(operacao, METRICAS);
      }
      await esperar(INTERVALO_POR_OMISSAO, paragem.signal);
    }
  } finally {
    clearInterval(contarLigacoes);
    await operacao.query(SQL_LARGAR, [LOCK_DO_RECONCILIADOR]).catch(() => {});
    // `fechar()` fecha os *workers* **e** as ligações que eles abriram.
    await consumo.fechar();
    await marcas.fechar();
    await filas.fechar();
    await operacao.end().catch(() => {});
    await envios.end().catch(() => {});
    await identidades?.end().catch(() => {});
    servidor.close();
  }
}

if (import.meta.main) {
  try {
    await principal();
  } catch (erro) {
    if (erro instanceof BaseDaGraphRecusadaError) {
      // Uma excepção não tratada deixa só a classe no registo; esta nomeia a variável.
      log.error({ outcome: 'arranque_recusado', error_code: VARIAVEL_DA_BASE_DA_GRAPH });
    } else {
      // A base em baixo quando o kubelet religa o contentor que o `sairQuandoCair`
      // fez sair: desfecho próprio, e não a `excepcao_nao_tratada` (KAM-322, critério 6).
      log.excepcao(erro, 'arranque_falhou');
    }
    process.exit(1);
  }
}
