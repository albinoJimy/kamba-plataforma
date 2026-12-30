/**
 * O trabalhador da fila, sobre BullMQ (KAM-006).
 *
 * É casca, de propósito: a decisão toda — marcar, verificar a ordem, aplicar,
 * adiar, abrir a DLQ — está no `trabalho.ts`, que se testa sem fila nenhuma.
 * Aqui só se traduz entre o BullMQ e essa decisão.
 *
 * ## A tradução, e as duas coisas que ela tem de acertar
 *
 * 1. **A contagem de tentativas vem do *job*** (`job.attemptsMade`), e não de
 *    um contador nosso: com duas réplicas do consumidor, um contador próprio
 *    contava metade cada uma e o evento ia para a DLQ ao dobro das tentativas —
 *    ou nunca ia.
 * 2. **Um `adiado` tem de voltar a ser tentado.** O BullMQ só repete um *job*
 *    que **lança**; devolver um resultado é dizer-lhe que correu bem. Por isso
 *    o `adiado` relança o próprio `Adiar`, e o atraso sai do
 *    `backoffStrategy`, que recebe o erro: para um `Adiar` devolve o
 *    `atrasoMs` dele, e para tudo o mais o degrau da escada. É aí que o
 *    `Adiar.atrasoMs` paga — a escada está em milissegundos e o `Adiar` em
 *    segundos, e um `× 1000` esquecido queimava as seis tentativas num
 *    instante.
 *
 * 3. **A escada só se aplica se o *job* a pedir.** O BullMQ só chama o
 *    `backoffStrategy` quando as opções do *job* dizem `backoff: {type:
 *    'custom'}` — e é o **publicador** que cria o *job*. Com o `exponential`
 *    que lá estava, a escada deste módulo nunca era consultada e o recuo real
 *    era 1 s, 2 s, 4 s, 8 s, 16 s: o critério 2 ficava satisfeito na contagem e
 *    errado nos intervalos. Está em `filas_bullmq.ts`, e os dois ficheiros
 *    estão presos pelo teste `test_o_job_pede_a_escada_do_consumidor`.
 *
 * ## A concorrência é 1, e isso é a ordem
 *
 * Uma fila por partição, `concurrency: 1` por fila (§6.5). A ordem só vale
 * dentro da partição, e dois *jobs* da mesma partição em paralelo perdiam-na.
 * Escala-se com mais *workers* por fila — não com mais concorrência por fila.
 *
 * ## Uma ligação por entrega, e poucas por consumidor
 *
 * `concurrency: 1` limita cada fila, **não** o processo: dezasseis filas são
 * dezasseis *jobs* ao mesmo tempo. Com uma ligação para todas, os `BEGIN` e
 * `COMMIT` de dezasseis transacções intercalavam-se na mesma sessão — um
 * `COMMIT` de uma fila fechava a transacção de outra, e a marca de consumo de
 * um evento ficava confirmada com o efeito de outro. Por isso a opção é
 * `ligar()`, uma fábrica, e cada entrega tem uma ligação só para ela. Até ao
 * KAM-494 cada fila guardava a sua para sempre, e a base ficou sem lugares: ver
 * o `conjuntoDoConsumo`.
 *
 * ## O contexto de tenant, e de onde ele vem
 *
 * O consumidor é `kamba_app`, que é `NOBYPASSRLS`, e `events_log` tem RLS: ler
 * o envelope sem contexto devolve **zero linhas**, e zero linhas lê-se «o
 * arquivo não tem este evento». Por isso o *job* traz o `tenant_id` e é com ele
 * que se põe o contexto antes da leitura. É um ponteiro da fila, não uma
 * autoridade: se o `tenant_id` do *job* não for o do evento, a leitura não vê
 * nada e falha fechada — e dentro da transacção o contexto é reposto a partir
 * do **envelope** (`consumo.ts`), que é o arquivo a dizer de quem o evento é.
 */

import { type Job, UnrecoverableError, Worker } from 'bullmq';
import { Redis } from 'ioredis';

import {
  ADIAMENTO_POR_OMISSAO,
  Adiar,
  TENTATIVAS,
  atrasoDaTentativaDoConsumidor,
} from './consumo.ts';
import type { Efeito } from './consumo.ts';
import { SQL_DEFINIR_TENANT } from './consultas_consumo.ts';
import { type OpcoesDaDlq, paraDlqSemEnvelope } from './dlq.ts';
import type { Envelope } from './envelope.ts';
import { lerEnvelope } from './envelope.ts';
import type { MaquinaDeEstados } from './estados.ts';
import { LIGACAO_QUE_ESPERA, opcoesDaUrl } from './filas_bullmq.ts';
import { LIGACOES_POR_CONSUMIDOR } from '../ligacoes_pg.ts';
import type { Metricas } from './metricas.ts';
import type { ClienteSql } from './publicador.ts';
import {
  type DesfechoDoTrabalho,
  type ResultadoDoTrabalho,
  processar,
} from './trabalho.ts';

/** O que o trabalhador precisa de saber sobre a subscrição que serve. */
export interface Subscricao {
  readonly consumer: string;
  readonly exigeOrdem: boolean;
}

/** Uma ligação que o trabalhador abre e, no fim, fecha. */
export interface LigacaoDoTrabalhador extends ClienteSql {
  end(): Promise<void>;
  /** O `error` de uma ligação que cai: o ouvinte é do `conjuntoDoConsumo` (KAM-322). */
  on(evento: 'error', ouvinte: (erro: Error) => void): unknown;
}

/** Quanto uma ligação sem trabalho fica aberta, *proposta*. */
export const LIGACAO_PARADA_MS = 30_000;

/** Uma ligação emprestada a uma entrega. */
export interface Emprestimo<T> {
  readonly bd: T;
  /** Devolve-a. `estragada` fecha-a em vez de a guardar. Só a primeira chamada conta. */
  devolver(estragada?: boolean): void;
}

export interface ConjuntoDoConsumo<T> {
  /** Uma ligação livre, uma nova, ou a vez, por ordem de chegada, quando estão todas emprestadas. */
  emprestar(): Promise<Emprestimo<T>>;
  /** Fecha as paradas. As emprestadas fecham quando voltarem. */
  fechar(): Promise<void>;
}

/**
 * As ligações de um consumidor, partilhadas pelas filas dele (KAM-494).
 *
 * Uma ligação serve **uma entrega de cada vez**, da leitura do envelope ao `COMMIT`: duas filas nunca
 * intercalam transacções na mesma sessão. A ordem não passa por aqui, é do `concurrency: 1` da fila, que
 * espera pela sua vez com o *job* na mão (o BullMQ renova-lhe a tranca, e a entrega não se dá por perdida).
 * Essa espera não tem prazo próprio: acaba porque cada entrega à frente tem os `LIMITES_DO_CONSUMO`, que a
 * `ligar` de quem consome tem de pôr. Sem eles, quatro consultas presas paravam o consumidor inteiro.
 *
 * O `pg.Client` **não religa**: uma ligação em que uma consulta falhou devolve-se `estragada`, e fecha-se.
 *
 * **O ouvinte de `error` (KAM-322)** vive aqui: uma ligação que cai **parada** emite `error` sem consulta
 * nenhuma a falhar, e sem ouvinte o `emit` lança e derruba o processo. A que caiu sai do conjunto, esteja
 * parada ou emprestada, e a entrega seguinte abre outra.
 *
 * Não é um `pg.Pool` porque quem consome entrega uma fábrica, `ligar`, com o papel, os prazos e o
 * `application_name` dela; o conjunto só decide quantas há.
 */
export function conjuntoDoConsumo<T extends LigacaoDoTrabalhador>(
  ligar: () => Promise<T>,
  aoCair: (erro: Error) => void = () => {},
  { maximo = LIGACOES_POR_CONSUMIDOR, paradaMs = LIGACAO_PARADA_MS }: { maximo?: number | undefined; paradaMs?: number } = {},
): ConjuntoDoConsumo<T> {
  const paradas: { bd: T; relogio: NodeJS.Timeout }[] = [];
  const aEspera: (() => void)[] = [];
  const caidas = new WeakSet<T>();
  let abertas = 0;
  /** Os que já foram chamados e ainda não pegaram na deles: o lugar é seu, e quem chega agora não lho tira. */
  let chamados = 0;
  let fechado = false;

  const livres = (): number => paradas.length + maximo - abertas - chamados;
  /** Abriu um lugar: é de quem espera há mais tempo. */
  const chamar = (): void => {
    while (aEspera.length > 0 && livres() > 0) {
      chamados += 1;
      aEspera.shift()!();
    }
  };
  const encerrar = async (bd: T): Promise<void> => {
    // A vaga só se dá depois de a sessão acabar: dada antes, a base via uma a mais do que o máximo.
    await bd.end().catch(() => {});
    abertas -= 1;
    chamar();
  };
  const tirarParada = (bd: T): boolean => {
    const lugar = paradas.findIndex((p) => p.bd === bd);
    if (lugar < 0) return false;
    clearTimeout(paradas[lugar]!.relogio);
    paradas.splice(lugar, 1);
    return true;
  };

  const emprestimo = (bd: T): Emprestimo<T> => {
    let devolvida = false;
    return {
      bd,
      devolver: (estragada = false) => {
        if (devolvida) return;
        devolvida = true;
        if (estragada || fechado || caidas.has(bd)) {
          void encerrar(bd);
          return;
        }
        const relogio = setTimeout(() => {
          if (tirarParada(bd)) void encerrar(bd);
        }, paradaMs);
        relogio.unref();
        paradas.push({ bd, relogio });
        chamar();
      },
    };
  };

  return {
    async emprestar() {
      if (livres() <= 0) {
        await new Promise<void>((vez) => aEspera.push(vez));
        chamados -= 1;
      }
      // A última a voltar é a primeira a sair, para as outras ficarem paradas e se fecharem.
      const parada = paradas.at(-1);
      if (parada !== undefined && tirarParada(parada.bd)) return emprestimo(parada.bd);
      abertas += 1;
      try {
        const bd = await ligar();
        bd.on('error', (erro) => {
          caidas.add(bd);
          aoCair(erro);
          if (tirarParada(bd)) void encerrar(bd);
        });
        return emprestimo(bd);
      } catch (erro) {
        // Uma `ligar()` rejeitada devolve a vaga: guardada, o consumidor perdia uma por cada queda da base.
        abertas -= 1;
        chamar();
        throw erro;
      }
    },
    async fechar() {
      fechado = true;
      await Promise.all(
        paradas.splice(0).map(({ bd, relogio }) => {
          clearTimeout(relogio);
          return encerrar(bd);
        }),
      );
    },
  };
}

export interface OpcoesDoTrabalhador {
  /**
   * Abre uma ligação nova. Uma fábrica e não uma ligação: dezasseis filas numa
   * sessão intercalavam `BEGIN`/`COMMIT`. Ver a docstring do módulo.
   */
  readonly ligar: () => Promise<LigacaoDoTrabalhador>;
  /** Quantas abre ao mesmo tempo. Por omissão, `LIGACOES_POR_CONSUMIDOR`. */
  readonly maximoDeLigacoes?: number;
  readonly subscricao: Subscricao;
  /** As filas que este trabalhador serve (as 16 partições, ou um subconjunto). */
  readonly filas: readonly string[];
  readonly efeito: Efeito;
  readonly maquina?: MaquinaDeEstados;
  readonly metricas?: Metricas;
  readonly url: string;
  readonly log?: (dados: Record<string, unknown>) => void;
  /**
   * A escada de recuo. Por omissão a do §6.4.
   *
   * Só se passa para **acelerar o relógio** numa suite: é o que os «Testes
   * Requeridos» do KAM-006 pedem, e sem isto provar «6 tentativas depois DLQ»
   * custava 756 s de espera real por teste. Os valores da escada de produção
   * provam-se noutro lado (`TestEscada`, nos dois idiomas).
   */
  readonly escada?: readonly number[];
  /**
   * O que corre **depois** de a transacção do consumo confirmar, com o envelope
   * consumido — só nos desfechos `aplicado` e `duplicado` (`correrDepois`).
   *
   * Existe porque um efeito corre **dentro** da transacção que marca o
   * `events_consumed`, e há trabalho que precisa de ver o que ela gravou: o
   * recálculo da confiança (KAM-203) corre como `kamba_batch` noutra ligação e
   * lê os sinais e as sanções que o efeito de T&S acabou de escrever.
   *
   * **Uma falha relança**, e isso é a retentativa: o BullMQ repete o *job*, o
   * `processar` dá `duplicado` (a marca já está confirmada) e o `depois` corre
   * outra vez. Por isso tem de ser idempotente. Esgotadas as tentativas, o *job*
   * falha sem entrada na DLQ — o evento foi consumido —, e quem o passa tem de
   * ter outra via que repare o que ficou por fazer.
   */
  readonly depois?: (envelope: Envelope) => Promise<void>;
  /**
   * O aviso na transacção que abre uma entrada da DLQ do consumo
   * (`OpcoesDaDlq.naDlq`, KAM-343). Não corre na entrada sem envelope
   * (`paraDlqSemEnvelope`): sem envelope não há de quem nem de quê avisar.
   */
  readonly naDlq?: OpcoesDaDlq['naDlq'];
}

/**
 * O que o *job* faz com o resultado do `processar()`, já fora da transacção: é
 * o que o BullMQ vê. Fora do *Worker* para que um ensaio a alcance sem fila
 * (KAM-203: a chamada ao `depois` dentro do *Worker* não era medida por nada).
 *
 * * `adiado` relança um `Adiar`, para o BullMQ repetir com o atraso dele. **Não**
 *   se chama `moveToDelayed`, e isso foi uma correcção: o BullMQ só aceita esse
 *   movimento se o que se lançar a seguir for um `DelayedError` dele; com outro
 *   erro, o *job* já não está activo e o tratamento da falha rebenta a dizer
 *   que falta o *lock* — um evento adiado ficava preso em vez de ser retentado.
 * * `dlq` relança um `UnrecoverableError`: a entrada já está aberta, e repetir
 *   não ajuda — diz ao BullMQ para não gastar as tentativas que sobram.
 * * `aplicado` e `duplicado` correm o `depois`, depois do `COMMIT`: uma falha
 *   dele relança, e a repetição chega como `duplicado` e corre-o outra vez.
 */
export async function concluirJob(
  resultado: ResultadoDoTrabalho,
  envelope: Envelope,
  depois?: (envelope: Envelope) => Promise<void>,
): Promise<DesfechoDoTrabalho> {
  if (resultado.desfecho === 'adiado') throw new Adiar(resultado.adiamento ?? ADIAMENTO_POR_OMISSAO);
  if (resultado.desfecho === 'dlq') throw new UnrecoverableError(`dlq: ${resultado.erro ?? 'sem motivo'}`);
  await correrDepois(depois, envelope, resultado.desfecho);
  return resultado.desfecho;
}

/**
 * O `depois` de um *job*, se o desfecho o pede. Um `adiado` e uma entrada na
 * DLQ não consumiram nada, e não há o que ver depois deles.
 */
export async function correrDepois(
  depois: ((envelope: Envelope) => Promise<void>) | undefined,
  envelope: Envelope,
  desfecho: DesfechoDoTrabalho,
): Promise<boolean> {
  if (depois === undefined || (desfecho !== 'aplicado' && desfecho !== 'duplicado')) return false;
  await depois(envelope);
  return true;
}

/**
 * O envelope de um *job*.
 *
 * O publicador põe `{event_id, consumer, ...}` nos dados e o `jobId` é o
 * `event_id`. O envelope **completo** vem na base, não na fila: a fila pode
 * perder, duplicar e reordenar, e o que ela traz é um ponteiro. Ler o envelope
 * do `events_log` é o que faz a reposição do reconciliador funcionar com os
 * mesmos dados de uma entrega normal.
 */
export const SQL_ENVELOPE_DO_EVENTO = `
  SELECT envelope FROM platform.events_log WHERE event_id = $1
`;

export class EventoDesconhecidoError extends Error {
  readonly eventId: string;

  constructor(eventId: string) {
    super(
      `o evento ${eventId} não está em events_log: a fila trouxe um ponteiro ` +
        'para um evento que o arquivo não tem',
    );
    this.name = 'EventoDesconhecidoError';
    this.eventId = eventId;
  }
}

export class TenantEmFaltaError extends Error {
  readonly eventId: string;

  constructor(eventId: string) {
    super(
      `o job do evento ${eventId} não traz tenant_id: sem ele não há contexto ` +
        'para a RLS, e o arquivo responde zero linhas como se o evento não existisse',
    );
    this.name = 'TenantEmFaltaError';
    this.eventId = eventId;
  }
}

/**
 * Lê o envelope do arquivo, com o contexto de tenant posto.
 *
 * O `jobId` é o `event_id`; o `tenantId` vem do *job*. O contexto é de **sessão**
 * (`is_local = false`) e não de transacção, porque esta leitura corre fora de
 * qualquer transacção — e a ligação é de uma entrega só, enquanto ela dura, e a
 * seguinte põe o seu antes de ler. Dentro da transacção, o
 * `consumir()` repõe-no a partir do envelope.
 */
export async function envelopeDoEvento(
  bd: ClienteSql,
  eventId: string,
  tenantId: string,
): Promise<Envelope> {
  if (tenantId === '') throw new TenantEmFaltaError(eventId);
  await bd.query(SQL_DEFINIR_TENANT, [tenantId, false]);
  const { rows } = await bd.query(SQL_ENVELOPE_DO_EVENTO, [eventId]);
  const linha = rows[0];
  if (linha === undefined) throw new EventoDesconhecidoError(eventId);
  return lerEnvelope(linha.envelope);
}

/**
 * Quanto se espera, na mesma entrega, por um evento que o arquivo ainda não tem: 770 ms ao todo, *proposta*.
 *
 * O publicador põe o *job* na fila **antes** do `COMMIT` que arquiva, e tem de ser assim (`publicador.ts`). Um
 * consumidor parado chega primeiro, e um `Adiar` custava-lhe 5 s certos: medido em `staging` a 2026-12-30, 6 em
 * 25 respostas ao cliente.
 */
export const ESPERAS_PELO_ARQUIVO_MS: readonly number[] = [20, 50, 100, 200, 400];

/** O envelope do arquivo, a dar tempo ao `COMMIT` do publicador. Qualquer outra falha sobe logo. */
export async function envelopeDepoisDoCommit(
  bd: ClienteSql,
  eventId: string,
  tenantId: string,
  esperar: (ms: number) => Promise<unknown> = (ms) => new Promise((feito) => setTimeout(feito, ms)),
): Promise<Envelope> {
  for (const ms of ESPERAS_PELO_ARQUIVO_MS) {
    try {
      return await envelopeDoEvento(bd, eventId, tenantId);
    } catch (erro) {
      if (!(erro instanceof EventoDesconhecidoError)) throw erro;
      await esperar(ms);
    }
  }
  return envelopeDoEvento(bd, eventId, tenantId);
}

/** O `tenant_id` que o *job* traz, do publicador ou do reconciliador. */
export function tenantDoJob(dados: unknown): string {
  if (typeof dados !== 'object' || dados === null) return '';
  const registo = dados as Record<string, unknown>;
  const directo = registo.tenant_id;
  if (typeof directo === 'string') return directo;
  // O publicador põe o envelope convertido nos dados; o `tenant_id` dele é a
  // mesma coisa. Aceitam-se os dois para que um *job* já em fila, criado antes
  // de o campo existir, continue a ser consumido em vez de ir para a DLQ.
  const envelope = registo.envelope;
  if (typeof envelope === 'object' && envelope !== null) {
    const dentro = (envelope as Record<string, unknown>).tenant_id;
    if (typeof dentro === 'string') return dentro;
  }
  return '';
}

/** Os *workers* e o que os fecha, com as ligações que abriram. */
export interface Trabalhadores {
  readonly trabalhadores: readonly Worker[];
  /** Fecha os *workers* e as ligações que eles abriram. */
  fechar(): Promise<void>;
}

/**
 * Cria os *workers*, um por fila, e devolve-os com o seu `fechar()`.
 *
 * Quem os fecha é quem os criou: este módulo não instala tratadores de sinal.
 * O `fechar()` existe porque as ligações são abertas aqui, e
 * quem as não fechasse deixava sessões penduradas no PostgreSQL a cada
 * reinício.
 */
export function criarTrabalhadores(opcoes: OpcoesDoTrabalhador): Trabalhadores {
  const { ligar, maximoDeLigacoes, subscricao, filas, efeito, maquina, metricas, url, log, escada, depois, naDlq } = opcoes;
  // `LIGACAO_QUE_ESPERA`, e **não** a do publicador: o BullMQ recusa um
  // `Worker` cujo cliente tenha `maxRetriesPerRequest` diferente de `null`, e
  // tem razão — um *worker* fica bloqueado à espera do próximo *job*, e uma
  // leitura que desiste transforma uma reconexão numa paragem de consumo.
  const ligacao = new Redis({ ...opcoesDaUrl(url), ...LIGACAO_QUE_ESPERA });
  // Sem isto, um erro de ligação num cliente `ioredis` sem ouvinte de `error`
  // derruba o processo — e derrubar o consumidor quando a fila cai é o oposto
  // do que o critério 8 pede (o reconciliador repõe o que se perdeu).
  ligacao.on('error', () => {});

  const ligacoes = conjuntoDoConsumo(ligar, () => log?.({ evento: 'ligacao', desfecho: 'ligacao_caiu' }), {
    maximo: maximoDeLigacoes,
  });

  const trabalhadores = filas.map((fila) => {
    /** Uma entrega, com a ligação dela na mão. `largarLigacao` diz que a sessão pode estar morta. */
    const entregar = async (job: Job, bd: LigacaoDoTrabalhador, largarLigacao: () => void): Promise<DesfechoDoTrabalho> => {
      const eventId = job.id ?? String(job.data?.event_id ?? '');
      const tenantId = tenantDoJob(job.data);
      // `attemptsMade` conta as que **já** falharam; esta é a seguinte.
      const tentativa = job.attemptsMade + 1;
      const ultima = tentativa >= TENTATIVAS;

      // A leitura do envelope corre **antes** do `processar()`, e por isso
      // fora da política dele. Um erro aqui, deixado a subir, esgotava as
      // seis tentativas e deixava o *job* em `failed` no Redis — sem linha
      // na DLQ, sem métrica e sem alerta —, e como não há `events_consumed`
      // nem `events_dlq` o reconciliador voltava a enfileirá-lo de cinco em
      // cinco minutos durante 24 h. Um ciclo silencioso, que é a pior forma
      // de perder um evento. Cada classe de erro tem aqui a sua resposta.
      let envelope: Envelope;
      try {
        envelope = await envelopeDepoisDoCommit(bd, eventId, tenantId);
      } catch (erro) {
        if (erro instanceof TenantEmFaltaError) {
          // Nenhuma retentativa acrescenta um `tenant_id` ao *job*, e sem
          // ele não há linha de DLQ possível: a DLQ é isolada por tenant e
          // quem escreve está sujeito à política. Falha à primeira, para
          // não gastar seis tentativas no que não muda.
          log?.({ evento: 'consumo', fila, event_id: eventId, tentativa, desfecho: 'sem_tenant' });
          throw new UnrecoverableError(erro.message);
        }
        if (erro instanceof EventoDesconhecidoError) {
          // Pode ser cedo: o publicador põe o *job* na fila **antes** do
          // `COMMIT` que arquiva, pelo que uma entrega muito rápida chega a
          // um arquivo que ainda não tem a linha. Já se esperou por ela
          // (`envelopeDepoisDoCommit`): adia-se, e esgotadas as tentativas
          // abre-se a entrada com o que se sabe.
          // Fecha-se: se a escrita a seguir falhar, não se sabe se a transacção ficou aberta.
          largarLigacao();
          if (!ultima) throw new Adiar(ADIAMENTO_POR_OMISSAO, erro.message);
          await paraDlqSemEnvelope({
            bd,
            consumer: subscricao.consumer,
            eventId,
            tenantId,
            erro: erro.message,
            tentativas: tentativa,
          });
          log?.({ evento: 'consumo', fila, event_id: eventId, tentativa, desfecho: 'dlq' });
          throw new UnrecoverableError(`dlq: ${erro.message}`);
        }
        // Erro da base ou da ligação. A sessão pode estar morta.
        largarLigacao();
        throw erro;
      }

      let resultado: ResultadoDoTrabalho;
      try {
        resultado = await processar(
          {
            bd,
            consumer: subscricao.consumer,
            envelope,
            exigeOrdem: subscricao.exigeOrdem,
            tentativa,
            ...(maquina === undefined ? {} : { maquina }),
            ...(metricas === undefined ? {} : { metricas }),
            ...(naDlq === undefined ? {} : { naDlq }),
          },
          efeito,
        );
      } catch (erro) {
        // O `processar()` devolve desfecho para tudo o que é política e só
        // relança o que é técnico — e técnico inclui «a base caiu».
        largarLigacao();
        throw erro;
      }
      // Houve um `ROLLBACK`, e se ele falhou o `processar()` não o diz: a ligação não se guarda.
      if (resultado.desfecho === 'adiado' || resultado.desfecho === 'dlq') largarLigacao();
      log?.({
        evento: 'consumo',
        fila,
        event_id: eventId,
        tentativa,
        desfecho: resultado.desfecho,
      });
      return concluirJob(resultado, envelope, depois);
    };

    return new Worker(
      fila,
      async (job) => {
        const { bd, devolver } = await ligacoes.emprestar();
        let estragada = false;
        try {
          return await entregar(job, bd, () => {
            estragada = true;
          });
        } finally {
          devolver(estragada);
        }
      },
      {
        connection: ligacao,
        // A ordem vale dentro da partição, e uma fila é uma partição (§6.5).
        concurrency: 1,
        settings: {
          // A escada do §6.4, e não a do publicador. O BullMQ chama isto com o
          // número de tentativas já feitas e com o erro que falhou — e é o erro
          // que distingue os dois atrasos: um `Adiar` traz o seu (5 s, §6.3),
          // tudo o mais recua pela escada.
          backoffStrategy: (tentativasFeitas: number, _tipo?: string, erro?: Error) =>
            erro instanceof Adiar
              ? erro.atrasoMs
              : atrasoDaTentativaDoConsumidor(Math.max(tentativasFeitas, 1), escada),
        },
      },
    );
  });

  return {
    trabalhadores,
    async fechar(): Promise<void> {
      // Os *workers* primeiro: fechar uma ligação debaixo de um *job* a correr
      // fazia a transacção dele morrer a meio, e o evento voltava à fila com a
      // marca de consumo por confirmar. Fechados os *workers*, não há mais
      // transacções.
      await Promise.all(trabalhadores.map((t) => t.close()));
      await ligacoes.fechar();
      ligacao.disconnect();
    },
  };
}
