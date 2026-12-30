/**
 * A máquina de modos ligada aos sítios onde os gatilhos acontecem (KAM-327).
 *
 * O KAM-018 entregou a máquina e o KAM-326 a `v3` do evento; nenhum serviço a
 * construía, e uma conversa nunca saía de `bot`. Este ficheiro tem as duas
 * colas que não são só montagem — o *echo* do dono e a volta das 24 h —, aqui e
 * não no serviço que as monta, para que a bateria contra a base corra o código
 * que corre em produção e não uma cópia dele.
 *
 * A terceira ligação, o `cliente_escreveu`, é uma porta do CHR (`ModosDoChr`,
 * `chr/chr.ts`, passo 5b) e não precisa de cola.
 */

import { createHash } from "node:crypto";

import type { ConsentimentoDoChr, EntregaDoChr } from "../chr/chr.ts";
import type { ConsentGate } from "../consentimento/consentimento.ts";
import { BOTOES, type BotaoDoAviso, type Entrada, type MudarModo } from "../consentimento/contrato.ts";
import type { Veredicto } from "../hnd/assinatura.ts";
import type { HandoffAberto } from "../hnd/contrato.ts";
import { outcomeDoProvedor } from "../hnd/estados.ts";
import { type Corpo, lerAcontecimento } from "../hnd/eventos.ts";
import type { Handoff } from "../hnd/provedor.ts";
import { Coexistente } from "../coexistencia/coexistencia.ts";
import { SQL_CONVERSA_DO_ECHO } from "../coexistencia/consultas.ts";
import type { Contacto, ModoDoCanal } from "../coexistencia/contrato.ts";
import { emitirAvisoDeInactividade, emitirCanalActualizado } from "../coexistencia/eventos.ts";
import type { MetricasDaCoexistencia } from "../coexistencia/metricas.ts";
import { lerDefinicoes, SILENCIO_DO_DONO } from "../definicoes/index.ts";
import { eLimiteDeEspera } from "../ligacoes_pg.ts";
import type { Logger } from "../logger/index.ts";
import { type ClienteSql as ClienteDoTenant, comTenant } from "../tenant_guard/index.ts";
import type { ClienteSql as ClienteDosModos, ResultadoDaMudanca } from "./contrato.ts";
import {
  PRAZO_DA_ORFA_MS,
  PRAZO_DA_PASSAGEM_MS,
  SQL_CONVERSA_DA_PASSAGEM,
  SQL_AVISOS_PARADOS,
  SQL_HUMANO_SEM_PASSAGEM,
  SQL_PASSAGENS_A_EXPIRAR,
  SQL_TENANTS_DA_INACTIVIDADE,
  TECTO_DAS_PASSAGENS,
} from "./consultas.ts";
import type { MaquinaDeModos } from "./modos.ts";

/**
 * O silêncio do dono que a loja escolheu, para a `MaquinaDeModos` (KAM-425).
 *
 * Um valor gravado que o catálogo já não aceita vale a omissão e fica no registo. **A falha da
 * base levanta**, como a de qualquer outra leitura desta transacção: a mensagem repete-se pela
 * fila, em vez de a conversa seguir com um prazo que a loja não escolheu.
 */
export function silencioDaLoja(log?: Logger): (cliente: ClienteDosModos, tenantId: string) => Promise<number> {
  return async (cliente, tenantId) => {
    const [lida] = await lerDefinicoes(cliente, tenantId, [SILENCIO_DO_DONO]);
    if (lida?.foraDoCatalogo === true) {
      log?.warn({ outcome: "definicao_fora_do_catalogo", tenant_id: tenantId });
    }
    return Number(lida?.valor ?? SILENCIO_DO_DONO.omissao) * 60_000;
  };
}

/** O que o CHR entrega ao dono. Num `echo`, traz a chave `interlocutor`. */
export type EntregaAoDono = Parameters<EntregaDoChr["dono"]>[0];

/** O que o `tratadorDoEcho` precisa de quem o monta. */
export interface DependenciasDoEcho {
  /** A ligação `kamba_app`. É a da transacção do *echo*. */
  readonly bd: ClienteDoTenant;
  /**
   * A identidade do KAM-008, sobre a **sua** ligação. Corre dentro da
   * transacção do *echo*; quem a monta emite o `contact.merged` de uma fusão
   * em `bd`, que já tem o contexto do tenant.
   */
  readonly contacto: Contacto;
  readonly maquina: Pick<MaquinaDeModos, "disparar">;
  readonly metricas?: MetricasDaCoexistencia;
  readonly log?: Logger;
}

/**
 * O *echo* do dono na máquina: a coexistência do KAM-017 acha a conversa, e a
 * máquina dispara `echo_do_dono` — ou `comando_bot`, se o dono escreveu `/bot`.
 *
 * Devolve `null` quando não houve gatilho: uma `message` (que já transitou no
 * CHR, pelo `cliente_escreveu`), um *echo* nosso (o `wamid` em
 * `outbound_messages`) ou um destinatário que não resolve conversa — o
 * desfecho `sem_conversa`, que se conta em `coex_echo_total` e **não**
 * transita.
 *
 * **Duas transacções, pela ordem.** O `tratarEcho` corre numa, com contexto:
 * compara o `wamid`, move o relógio de inactividade do dono e acha a conversa.
 * A máquina corre noutra, **depois** do `COMMIT`, porque a ligação é uma só e
 * a máquina abre a sua (um `comTenant` dentro de outro recusa com
 * `LigacaoEmUsoError`). É por isso que a porta `transitar` da coexistência não
 * faz nada: a conversa chega no resultado. Se a máquina falhar, o *job* da
 * `wa-inbound` repete, e o `tratarEcho` também — o relógio só avança.
 */
export function tratadorDoEcho(
  d: DependenciasDoEcho,
): (entrega: EntregaAoDono) => Promise<ResultadoDaMudanca | null> {
  const coexistente = new Coexistente({
    emitirCanalActualizado,
    emitirAviso: emitirAvisoDeInactividade,
    contacto: d.contacto,
    conversa: async (pedido) => {
      const resultado = (await d.bd.query(SQL_CONVERSA_DO_ECHO, [
        pedido.tenantId,
        pedido.contactId,
        pedido.channelId,
      ])) as { readonly rows: readonly { readonly id?: unknown }[] };
      const id = resultado.rows[0]?.id;
      return typeof id === "string" ? id : null;
    },
    transitar: async () => {},
    ...(d.metricas === undefined ? {} : { metricas: d.metricas }),
    ...(d.log === undefined ? {} : { log: d.log }),
  });
  return async (entrega) => {
    // Só o `echo` traz a chave (`chr/chr.ts`, passo 4), mesmo a `null`.
    if (entrega.interlocutor === undefined) return null;
    const tenantId = entrega.contexto.tenant_id;
    const echo = await comTenant(d.bd, tenantId, () =>
      coexistente.tratarEcho(
        d.bd as Parameters<Coexistente["tratarEcho"]>[0],
        tenantId,
        {
          channelId: entrega.contexto.channel_id,
          channelMode: entrega.contexto.channel_mode as ModoDoCanal,
          estado: entrega.contexto.estado_canal,
        },
        {
          wamid: entrega.wamid,
          destinatario: entrega.interlocutor ?? { bsuid: null, telefone: null },
        },
      ),
    );
    if (echo.conversationId === null) return null;
    return d.maquina.disparar(
      { tenantId, conversationId: echo.conversationId },
      entrega.comandoBot === true ? "comando_bot" : "echo_do_dono",
    );
  };
}

/** O que o AGR pede ao anfitrião do HND (KAM-329, critério 1). */
export interface PedidoDaPassagem {
  readonly tenantId: string;
  readonly contactId: string;
  readonly conversationId: string;
  readonly handoffId: string;
  readonly motivo: string;
  readonly resumo: string;
  /** O texto ao cliente, e o evento que pediu a passagem (KAM-476). Ver o `PedidoDeHandoff`. */
  readonly mensagem?: string;
  readonly eventId?: string | null;
}

/** O que o anfitrião do HND precisa de quem o monta. */
export interface DependenciasDaPassagem {
  /** A ligação `kamba_app` da leitura da passagem. O HND traz a sua. */
  readonly bd: ClienteDoTenant;
  readonly handoff: Pick<Handoff, "openHandoff" | "receber">;
  readonly maquina: Pick<MaquinaDeModos, "disparar">;
  /**
   * Quando o `resolved` devolveu a conversa ao bot (KAM-343, decisão 1A do fundador): quem
   * monta avisa o cliente. Só quando esta chamada mudou o modo.
   */
  readonly aoVoltarAoBot?: (alvo: {
    readonly tenantId: string;
    readonly conversationId: string;
    readonly handoffId: string;
  }) => Promise<void>;
  /**
   * O `resolved` chegou e a tranca da conversa não se largou a tempo (KAM-466): o provedor não repete o *callback*,
   * e quem monta volta a chamar o `resolvido`. Sem isto, o erro sobe.
   */
  readonly aoNaoResolver?: (alvo: { readonly tenantId: string; readonly handoffId: string; readonly externalId: string }) => Promise<void>;
}

/**
 * A chave opaca do contacto no provedor: nunca o nosso `contact_id` (a nota do
 * `PedidoDeHandoff`). Estável, para o provedor reencontrar o contacto.
 *
 * shortcut: sha256 sem chave secreta — opaca porque o `contact_id` é um UUID
 * aleatório; passa a HMAC com segredo próprio se a chave sair para mais sítios.
 */
export function chaveDoContactoNoProvedor(tenantId: string, contactId: string): string {
  return createHash("sha256").update(`hnd:${tenantId}:${contactId}`).digest("hex");
}

/**
 * O HND ligado à máquina: o `handoff_pedido` quando o provedor aceitou, e o
 * `handoff_resolvido` quando o *callback* do provedor diz `resolved`.
 *
 * **O HND corre fora de qualquer transacção desta cola**, com o contexto que
 * quem o monta lhe dá (como no `handoff.bd.test.ts`), e é de propósito: o
 * `openHandoff` escreve a linha **antes** de chamar o provedor (nota 1 do
 * `provedor.ts`), e o `receber` pede a retoma ao AGR por HTTP — embrulhados num
 * `comTenant`, um `ROLLBACK` levava a linha e deixava uma conversa órfã no
 * provedor, e a linha da passagem ficava trancada enquanto o CAS do AGR
 * esperava por ela (achado 2 da revisão adversarial). A leitura da conversa e a
 * máquina correm cada uma na sua transacção, depois.
 *
 * **Só quando há quem atenda.** O `handoff_pedido` dispara-se com a passagem
 * em `waiting` (a conversa existe no provedor). Uma passagem `degraded` não
 * transita: pôr a conversa em `humano` sem humano nenhum calava o cliente até
 * às 24 h. Uma repetição em `waiting` dispara outra vez, e a célula
 * `humano + handoff_pedido` é `sem efeito`: não há evento a mais.
 */
export function passagemPelaMaquina(d: DependenciasDaPassagem): {
  abrir(p: PedidoDaPassagem): Promise<{ aberto: HandoffAberto; modo: ResultadoDaMudanca | null }>;
  abrirNoProvedor(p: PedidoDaPassagem): Promise<HandoffAberto>;
  transitar(p: PedidoDaPassagem, aberto: HandoffAberto): Promise<ResultadoDaMudanca | null>;
  receber(tenantId: string, segredo: string | null, corpo: Corpo): Promise<Veredicto>;
  resolvido(tenantId: string, handoffId: string, externalId: string): Promise<void>;
} {
  const abrirNoProvedor = (p: PedidoDaPassagem): Promise<HandoffAberto> =>
    d.handoff.openHandoff({
      tenantId: p.tenantId,
      chaveDoContacto: chaveDoContactoNoProvedor(p.tenantId, p.contactId),
      conversationId: p.conversationId,
      handoffId: p.handoffId,
      motivo: p.motivo,
      resumo: p.resumo,
      ...(p.mensagem === undefined ? {} : { mensagem: p.mensagem }),
      ...(p.eventId === undefined ? {} : { eventId: p.eventId }),
    });
  const transitar = async (p: PedidoDaPassagem, aberto: HandoffAberto): Promise<ResultadoDaMudanca | null> =>
    aberto.estado === "waiting"
      ? d.maquina.disparar({ tenantId: p.tenantId, conversationId: p.conversationId }, "handoff_pedido")
      : null;
  const resolvido = async (tenantId: string, handoffId: string, externalId: string): Promise<void> => {
    const conversa = await comTenant(d.bd, tenantId, async () => {
      const r = (await d.bd.query(SQL_CONVERSA_DA_PASSAGEM, [tenantId, handoffId, externalId])) as {
        readonly rows: readonly { readonly conversation_id?: unknown }[];
      };
      const id = r.rows[0]?.conversation_id;
      return typeof id === "string" ? id : null;
    });
    if (conversa === null) return;
    const r = await d.maquina.disparar({ tenantId, conversationId: conversa }, "handoff_resolvido");
    if (r.mudou && r.modo === "bot") await d.aoVoltarAoBot?.({ tenantId, conversationId: conversa, handoffId });
  };
  return {
    async abrir(p) {
      const aberto = await abrirNoProvedor(p);
      return { aberto, modo: await transitar(p, aberto) };
    },

    /**
     * Os dois passos do `abrir`, à parte (KAM-333, critério 9). **Quem chama de dentro
     * de um turno do AGR não pode esperar pelo `transitar`:** o turno segura o
     * *advisory lock* `{tenant}:{contacto}` e o `handoff_pedido` toma o mesmo, de
     * propósito (ADR-L004) — esperar por ele era um impasse que só o tecto de 10 s
     * do AGR desfazia (medido em staging a 2026-12-11). O anfitrião do HND responde
     * depois do `abrirNoProvedor` e transita a seguir, quando o turno larga a tranca.
     */
    abrirNoProvedor,
    transitar,

    /**
     * O *callback* do provedor: o `receber` do HND (assinatura, retoma) e,
     * com `resolved`, o `handoff_resolvido` da conversa **da passagem**.
     *
     * A conversa lê-se pela passagem **e** pelo `external_id` do *callback*:
     * um atributo `handoffId` que aponte para uma passagem nossa a partir de
     * outra conversa do provedor é o caso que o `receber` recusa em silêncio
     * (`retoma_noutra_conversa`), e aqui também não transita. E só a passagem
     * **mais recente** da conversa: um `resolved` atrasado de uma passagem
     * antiga não devolve a `bot` uma conversa que outra pessoa está a atender
     * (achado 3 da revisão adversarial).
     */
    async receber(tenantId, segredo, corpo) {
      const veredicto = await d.handoff.receber(tenantId, segredo, corpo);
      const e = veredicto.aceite ? lerAcontecimento(corpo) : null;
      if (e?.acontecimento !== "estado_mudou" || e.estado === null || outcomeDoProvedor(e.estado) !== "resolved") {
        return veredicto;
      }
      try {
        await resolvido(tenantId, e.handoffId, e.externalId);
      } catch (erro) {
        if (!eLimiteDeEspera(erro) || d.aoNaoResolver === undefined) throw erro;
        await d.aoNaoResolver({ tenantId, handoffId: e.handoffId, externalId: e.externalId });
      }
      return veredicto;
    },

    resolvido,
  };
}

/** O que uma volta das 24 h fez. Em números: o registo não leva tenants. */
export interface VoltaDaInactividade {
  readonly tenants: number;
  readonly pausadas: number;
  /** As pausas vencidas que voltaram a `bot` (KAM-353, D1). Zero com a flag desligada. */
  readonly reactivadas: number;
  readonly eventos: number;
  /** Quantos tenants falharam. A falha de um não pára os outros. */
  readonly falhas: number;
}

/**
 * Uma volta do `sem_humano_24h` (critério 9 do KAM-327): cada tenant `ativo` ou por activar (KAM-547),
 * na sua transacção da máquina.
 *
 * `lote` é uma ligação que **lê** `platform.tenants` (o `kamba_batch` do
 * processo de lote, como no KAM-325): o `kamba_app` não a lê. A máquina corre
 * com o `kamba_app` de quem a monta, como no resto. **Idempotente pelo
 * predicado** do `SQL_PAUSAR_POR_INACTIVIDADE`: duas voltas seguidas pausam uma
 * vez e emitem um evento por conversa.
 */
export async function voltaDaInactividade(
  lote: { query(sql: string): Promise<{ readonly rows: readonly Readonly<Record<string, unknown>>[] }> },
  maquina: Pick<MaquinaDeModos, "pausarPorInactividade"> & Partial<Pick<MaquinaDeModos, "reactivarPausasVencidas">>,
  /** KAM-353, D1: o prazo da pausa, só com a flag `KAMBA_PAUSA_COM_PRAZO` ligada. */
  prazoDaPausa = false,
): Promise<VoltaDaInactividade> {
  const { rows } = await lote.query(SQL_TENANTS_DA_INACTIVIDADE);
  let pausadas = 0;
  let reactivadas = 0;
  let eventos = 0;
  let falhas = 0;
  for (const linha of rows) {
    try {
      const r = await maquina.pausarPorInactividade(String(linha.tenant_id));
      pausadas += r.pausadas;
      eventos += r.eventos.length;
      if (prazoDaPausa && maquina.reactivarPausasVencidas !== undefined) {
        const v = await maquina.reactivarPausasVencidas(String(linha.tenant_id));
        reactivadas += v.pausadas;
        eventos += v.eventos.length;
      }
    } catch {
      falhas += 1;
    }
  }
  return { tenants: rows.length, pausadas, reactivadas, eventos, falhas };
}

/** Há quanto tempo um aviso guardado está parado em `bot` até a volta o acordar. *Proposta*. */
export const PRAZO_DO_AVISO_PARADO_MS = 15 * 60_000;

/** Um aviso guardado há mais do que isto já não se acorda: fica no painel. *Proposta*. */
export const PRAZO_DE_DESISTIR_MS = 7 * 24 * 3_600_000;

/** O que uma volta das passagens fez. Em números: o registo não leva tenants. */
export interface VoltaDasPassagens {
  readonly tenants: number;
  readonly passagens: number;
  /** As conversas em `humano` sem passagem que voltam a `bot` (KAM-343, decisão 6A). */
  readonly semPassagem: number;
  /** As conversas com avisos guardados e parados, mandadas olhar outra vez (KAM-475). */
  readonly avisosParados: number;
  readonly falhas: number;
}

/**
 * Uma volta das passagens por concluir (KAM-343, critérios 5 e 6): cada tenant `ativo` ou por activar (KAM-547), na
 * sua transacção (`daTenant`, com o `kamba_app`), e cada passagem achada vai ao HND pela fila
 * `hnd-espelho`, num *job* por passagem e por hora. Idempotente pelo predicado: a passagem só
 * sai da consulta quando fecha, e uma falha a meio apanha-se na volta seguinte.
 */
export async function voltaDasPassagens(
  lote: { query(sql: string): Promise<{ readonly rows: readonly Readonly<Record<string, unknown>>[] }> },
  daTenant: (
    tenantId: string,
    sql: string,
    valores: readonly unknown[],
  ) => Promise<readonly Readonly<Record<string, unknown>>[]>,
  enfileirar: (jobId: string, carga: Readonly<Record<string, unknown>>) => Promise<boolean>,
  agora: () => number = Date.now,
): Promise<VoltaDasPassagens> {
  const { rows } = await lote.query(SQL_TENANTS_DA_INACTIVIDADE);
  const instante = agora();
  const hora = Math.floor(instante / 3_600_000);
  let passagens = 0;
  let semPassagem = 0;
  let avisosParados = 0;
  let falhas = 0;
  for (const linha of rows) {
    const tenantId = String(linha.tenant_id);
    try {
      const achadas = await daTenant(tenantId, SQL_PASSAGENS_A_EXPIRAR, [
        tenantId,
        new Date(instante - PRAZO_DA_PASSAGEM_MS),
        new Date(instante - PRAZO_DA_ORFA_MS),
        TECTO_DAS_PASSAGENS,
      ]);
      for (const p of achadas) {
        const handoffId = String(p.handoff_id);
        await enfileirar(`expirado:${handoffId}:${hora}`, { tenant_id: tenantId, handoff_id: handoffId, orfa: p.orfa === true });
        passagens += 1;
      }
      // KAM-343, decisão 6A: o `humano` sem passagem tem prazo, e volta a `bot` com aviso.
      const presas = await daTenant(tenantId, SQL_HUMANO_SEM_PASSAGEM, [
        tenantId,
        new Date(instante - PRAZO_DA_PASSAGEM_MS),
        TECTO_DAS_PASSAGENS,
      ]);
      for (const c of presas) {
        const conversa = String(c.conversation_id);
        await enfileirar(`sem_passagem:${conversa}:${hora}`, { tenant_id: tenantId, conversation_id: conversa, hora });
        semPassagem += 1;
      }
      const paradas = await daTenant(tenantId, SQL_AVISOS_PARADOS, [
        tenantId,
        new Date(instante - PRAZO_DO_AVISO_PARADO_MS),
        TECTO_DAS_PASSAGENS,
        new Date(instante - PRAZO_DE_DESISTIR_MS),
      ]);
      avisosParados += paradas.length;
    } catch {
      falhas += 1;
    }
  }
  return { tenants: rows.length, passagens, semPassagem, avisosParados, falhas };
}

/** O que o `consentimentoPelaMaquina` precisa. */
export interface DependenciasDoConsentimento {
  /**
   * O gate deste tenant. Uma instância por mensagem, com a ligação em contexto
   * **por instrução** (`comTenantPorInstrucao`): o gate chama a máquina, que
   * abre a sua própria transacção, e uma ligação não aceita duas aninhadas.
   */
  readonly gate: (tenantId: string) => Pick<ConsentGate, "tratar">;
  readonly maquina: Pick<MaquinaDeModos, "disparar">;
  /**
   * Quem abre a passagem do «Falar com um colega» em `pausada` (KAM-343, decisão 3A): a
   * mesma porta que o gate usa no «Falar com a loja» (o `modoPeloHnd`), com `pedido:
   * "colega"`. Sem ela o botão cai em `outro`, e recebe o aviso.
   */
  readonly colega?: MudarModo;
  readonly agora?: () => Date;
}

/**
 * O `id` do botão «Falar com um colega» que o assistente mostra (`services/agr`,
 * `BOTAO_HUMANO`). Não é um botão do aviso: em `bot` cai em `outro` e segue para o AGR,
 * que abre a passagem com o resumo da conversa. Em `pausada` ver `consentimentoPelaMaquina`.
 */
export const BOTAO_DO_COLEGA = "falar_com_humano";

/** A entrada do gate, a partir do que o CHR tem: o `id` do botão ou o texto. */
export function entradaDoConsentimento(botao: string | null, texto: string | null): Entrada {
  if (botao !== null) {
    return (BOTOES as readonly string[]).includes(botao)
      ? { tipo: "botao", id: botao as BotaoDoAviso }
      : { tipo: "outro" };
  }
  return texto === null ? { tipo: "outro" } : { tipo: "texto", texto };
}

/**
 * O `ConsentGate` do KAM-022 na entrada do CHR, com a máquina de modos
 * (KAM-329, critérios 3 e 4).
 *
 * - Em `bot`, o gate decide se o AGR corre; o «Falar com a loja» e o «PARAR»
 *   mudam o modo pela `portaDoConsentGate` que o gate já chama.
 * - Em `pausada`, o gate envia o aviso (com a chave em pausa), e um
 *   «Continuar» depois desse aviso que o gate autorize dispara
 *   `cliente_reactivou`: a conversa volta a `bot` e o AGR recebe a mensagem.
 *
 * O modo devolvido é o que o CHR usa para escolher entre o AGR e o dono.
 */
export function consentimentoPelaMaquina(d: DependenciasDoConsentimento): ConsentimentoDoChr {
  const agora = d.agora ?? (() => new Date());
  return async (p) => {
    const emPausa = p.modo === "pausada";
    if (emPausa && p.botao === BOTAO_DO_COLEGA && d.colega !== undefined) {
      // **Em `pausada`, o «Falar com um colega» abre a passagem já** (KAM-343, decisão 3A do
      // fundador de 2026-12-13): o AGR não corre, e o botão caía em `outro`, que recebia o
      // aviso. **Fora do gate** (achado 3 da revisão da fase 4a): o «Falar com a loja» do gate
      // grava uma prova `atendimento` com o texto do aviso, e aqui o cliente não viu aviso
      // nenhum; o resumo que o agente lê também é outro.
      await d.colega(p.tenantId, p.conversationId, "humano", {
        contactId: p.contactId,
        wamid: p.wamid,
        channelId: p.channelId,
        phoneNumberId: p.phoneNumberId,
        pedido: "colega",
      });
      return { invocaAgr: false, modo: "humano" };
    }
    const r = await d.gate(p.tenantId).tratar(
      {
        tenantId: p.tenantId,
        contactId: p.contactId,
        conversationId: p.conversationId,
        channelId: p.channelId,
        phoneNumberId: p.phoneNumberId,
        wamid: p.wamid,
        // shortcut: sem o `timestamp` da Meta a prova leva a hora de agora, e uma
        // reentrega desse *webhook* registaria segunda prova; revê-se se o
        // `consent_event` mostrar duplicados com o mesmo `wamid`.
        hora: p.hora ?? agora().toISOString(),
        entrada: entradaDoConsentimento(p.botao, p.texto),
      },
      { emPausa, assistenteParado: p.assistenteParado === true },
    );
    if (r.passaAHumano) return { invocaAgr: false, modo: "humano" };
    if (r.pausaAConversa) return { invocaAgr: false, modo: "pausada" };
    // KAM-343, decisão 5A: a pergunta pendente só se retoma quando este «Continuar» gravou o
    // consentimento (o segundo de dois já não grava, e não a responde outra vez).
    if (!emPausa) return { invocaAgr: r.invocaAgr, modo: p.modo, retoma: r.accao === "registar_e_seguir" && r.registou };
    if (!r.invocaAgr) return { invocaAgr: false, modo: "pausada" };
    const m = await d.maquina.disparar(
      { tenantId: p.tenantId, conversationId: p.conversationId },
      "cliente_reactivou",
    );
    return { invocaAgr: m.modo === "bot", modo: m.modo, retoma: m.mudou && m.modo === "bot" };
  };
}
