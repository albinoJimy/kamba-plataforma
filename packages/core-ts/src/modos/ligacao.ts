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

import type { EntregaDoChr } from "../chr/chr.ts";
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
import type { Logger } from "../logger/index.ts";
import { type ClienteSql as ClienteDoTenant, comTenant } from "../tenant_guard/index.ts";
import type { ResultadoDaMudanca } from "./contrato.ts";
import { SQL_CONVERSA_DA_PASSAGEM, SQL_TENANTS_DA_INACTIVIDADE } from "./consultas.ts";
import type { MaquinaDeModos } from "./modos.ts";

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
}

/** O que o anfitrião do HND precisa de quem o monta. */
export interface DependenciasDaPassagem {
  /** A ligação `kamba_app` da leitura da passagem. O HND traz a sua. */
  readonly bd: ClienteDoTenant;
  readonly handoff: Pick<Handoff, "openHandoff" | "receber">;
  readonly maquina: Pick<MaquinaDeModos, "disparar">;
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
  receber(tenantId: string, segredo: string | null, corpo: Corpo): Promise<Veredicto>;
} {
  return {
    async abrir(p) {
      const aberto = await d.handoff.openHandoff({
        tenantId: p.tenantId,
        chaveDoContacto: chaveDoContactoNoProvedor(p.tenantId, p.contactId),
        conversationId: p.conversationId,
        handoffId: p.handoffId,
        motivo: p.motivo,
        resumo: p.resumo,
      });
      const modo =
        aberto.estado === "waiting"
          ? await d.maquina.disparar(
              { tenantId: p.tenantId, conversationId: p.conversationId },
              "handoff_pedido",
            )
          : null;
      return { aberto, modo };
    },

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
      const conversa = await comTenant(d.bd, tenantId, async () => {
        const r = (await d.bd.query(SQL_CONVERSA_DA_PASSAGEM, [tenantId, e.handoffId, e.externalId])) as {
          readonly rows: readonly { readonly conversation_id?: unknown }[];
        };
        const id = r.rows[0]?.conversation_id;
        return typeof id === "string" ? id : null;
      });
      if (conversa !== null) {
        await d.maquina.disparar({ tenantId, conversationId: conversa }, "handoff_resolvido");
      }
      return veredicto;
    },
  };
}

/** O que uma volta das 24 h fez. Em números: o registo não leva tenants. */
export interface VoltaDaInactividade {
  readonly tenants: number;
  readonly pausadas: number;
  readonly eventos: number;
  /** Quantos tenants falharam. A falha de um não pára os outros. */
  readonly falhas: number;
}

/**
 * Uma volta do `sem_humano_24h` (critério 9 do KAM-327): cada tenant `ativo`,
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
  maquina: Pick<MaquinaDeModos, "pausarPorInactividade">,
): Promise<VoltaDaInactividade> {
  const { rows } = await lote.query(SQL_TENANTS_DA_INACTIVIDADE);
  let pausadas = 0;
  let eventos = 0;
  let falhas = 0;
  for (const linha of rows) {
    try {
      const r = await maquina.pausarPorInactividade(String(linha.tenant_id));
      pausadas += r.pausadas;
      eventos += r.eventos.length;
    } catch {
      falhas += 1;
    }
  }
  return { tenants: rows.length, pausadas, eventos, falhas };
}
