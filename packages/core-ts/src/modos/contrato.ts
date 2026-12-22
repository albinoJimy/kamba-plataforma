/**
 * O vocabulário dos modos da conversa (KAM-018).
 *
 * Num ficheiro só, pela razão que o `chr/contrato.ts` e o `outbound/contrato.ts`
 * já escreveram: dois escritores sobre o mesmo desenho, sem um nome canónico
 * para seguir, produzem dois nomes para a mesma coisa.
 *
 * ## Os modos **não** nascem aqui, e isso é deliberado
 *
 * `MODOS`, `Modo` e `MODO_POR_OMISSAO` vivem em `chr/contrato.ts` desde o
 * KAM-014, porque é o CHR que **lê** o modo para decidir se a mensagem vai ao
 * AGR, e são o `CHECK` da coluna `conversations.mode` (revisão `0009`,
 * dicionário §3.13). Este módulo importa-os e reexporta-os; redefini-los era a
 * forma mais barata de os deixar divergir, que é exactamente o defeito que o
 * §3.13 do dicionário existe para fechar.
 *
 * O que **nasce** aqui são os **gatilhos** — as oito coisas que podem causar
 * uma transição — e a tabela que diz, para cada par (modo, gatilho), o que
 * acontece.
 *
 * ## O que este módulo não decide
 *
 * A **detecção** de dois dos nove gatilhos é coexistência e é KAM-017: o
 * `echo_do_dono` precisa de `smb_message_echoes` com o `wamid` ausente de
 * `outbound_messages`, e o `comando_bot` chega pela mesma via (o `/bot` é uma
 * mensagem que o dono escreve na app do WhatsApp). O que está aqui é a
 * **tabela**: quem dispara os gatilhos é de quem os conseguir detectar. Ver a
 * secção «O que fica de fora» de `docs/modos-conversa.md`.
 */

import { MODOS, MODO_POR_OMISSAO, type Modo } from "../chr/contrato.ts";

export { MODOS, MODO_POR_OMISSAO, type Modo };

/**
 * O que pode causar uma transição de modo. Lista **fechada**: é etiqueta de
 * métrica, e um identificador não entra em etiqueta nenhuma
 * (`docs/seguranca/ameacas_stride.md`, OBS-I).
 *
 * `echo_do_dono`       o dono respondeu na app do WhatsApp e a mensagem voltou
 *                      como *echo* cujo `wamid` não está em
 *                      `outbound_messages` (não fomos nós que a enviámos). **A
 *                      detecção é KAM-017**; a transição é desta tabela
 * `cliente_escreveu`   chegou uma mensagem do cliente. Em `dono` devolve a
 *                      palavra ao bot **se** o silêncio do dono já expirou; nos
 *                      outros modos não muda nada
 * `comando_bot`        o dono escreveu `/bot`, devolvendo a conversa ao
 *                      assistente. **A detecção é KAM-017**, pela mesma via do
 *                      *echo*
 * `handoff_pedido`     o grafo ou o cliente pediram uma pessoa, ou o dono abriu
 *                      a conversa no Chatwoot
 * `handoff_resolvido`  o webhook `conversation_status_changed` do Chatwoot deu
 *                      `resolved` (KAM-019)
 * `opt_out`            o cliente pediu para parar. **A detecção do «PARAR» é
 *                      KAM-022**, que chama o `onOptOut` deste módulo
 * `sem_humano_24h`     passaram 24 h sobre o *handoff* sem actividade humana. É
 *                      o *job* idempotente do critério 7
 * `cliente_reactivou`  o cliente voltou a escrever **depois do aviso** de que a
 *                      conversa estava pausada. É um gatilho distinto do
 *                      `cliente_escreveu` de propósito: a reactivação exige o
 *                      aviso, e quem decide que ele saiu é KAM-022
 * `pausa_do_assistente` o AGR pausou a conversa: o *handoff* degradou (o
 *                      provedor não aceitou) ou o cliente abusou (KAM-033).
 *                      **Não é o `opt_out`**, que é o «PARAR» do titular. Emenda
 *                      1.171, aceite pelo fundador a 2026-12-10 (KAM-329)
 * `prazo_da_pausa`     a pausa do assistente venceu: o cliente não escreve há
 *                      `PRAZO_DA_PAUSA_MS`, e a volta do lote devolve-a a `bot`.
 *                      **Não a do «PARAR»** (decisão 10). Decisão D1 do fundador
 *                      de 2026-12-15 (KAM-353), com a emenda do dicionário
 */
export const GATILHOS = [
  "echo_do_dono",
  "cliente_escreveu",
  "comando_bot",
  "handoff_pedido",
  "handoff_resolvido",
  "opt_out",
  "sem_humano_24h",
  "cliente_reactivou",
  "pausa_do_assistente",
  "prazo_da_pausa",
] as const;
export type Gatilho = (typeof GATILHOS)[number];

/**
 * Quanto tempo sem actividade do dono devolve a palavra ao bot quando o cliente
 * escreve. 30 minutos.
 *
 * *Proposta*, e o número está no canon: `docs/tecnica/01` §10.2 dá
 * `silencio_dono_min = 30` e marca-o «a calibrar no Piloto», e o critério 1 do
 * KAM-018 repete-o. Entra em milissegundos porque é com milissegundos que se
 * compara um `Date`, e o nome guarda a unidade do canon no comentário e não no
 * identificador — um `SILENCIO_DONO_MIN = 1_800_000` era uma armadilha.
 *
 * É a omissão: com `KAMBA_DEFINICOES_DA_LOJA=ligada`, vale o que a loja escolheu (KAM-425).
 */
export const SILENCIO_DO_DONO_MS = 30 * 60 * 1_000;

/**
 * Quanto tempo em `humano` sem actividade humana pausa a conversa. **23 h** (KAM-343,
 * decisão A do fundador de 2026-12-13): a passagem expira com a janela de serviço da Meta
 * ainda aberta, e as alternativas saem como texto. Eram 24 h, e às 24 h a janela que conta
 * da mensagem do pedido já tinha fechado.
 *
 * O número está no critério 7 e em `docs/tecnica/01` §10.2 («sem resposta
 * humana em 24h»), e **não** é a janela de serviço da Meta: essa é a
 * `JANELA_MS` do `chr/contrato.ts`, também de 24 h, e as duas coincidirem é
 * acidente. Separadas de propósito — calibrar uma não move a outra, e a da Meta
 * não é nossa para calibrar (`E1` §4, CONFIRMADO).
 */
export const SEM_HUMANO_MS = 23 * 60 * 60 * 1_000;

/**
 * **O prazo da pausa** (KAM-353, invariante I2, padrão P2): uma conversa `pausada` cujo cliente
 * não escreve há tanto tempo volta a `bot`, em silêncio, na volta do lote, e a próxima
 * mensagem dele chega ao assistente. **Menos a pausa do «PARAR»**, que é *opt-out* do titular:
 * só o «Continuar» dele a reactiva (decisão 10). Nem a que tem um colega à espera.
 *
 * Decisão D1 do fundador de 2026-12-15 (KAM-353): 24 h, e a pausa do «PARAR» de fora. Corre
 * com `KAMBA_PAUSA_COM_PRAZO=ligada` no processo do lote (`VARIAVEL_DO_PRAZO_DA_PAUSA`): ligada
 * no compose de `staging`, e desligada no código e em `prod` até a medição em `staging` a
 * confirmar. 24 h é o que a janela de serviço da Meta já dá: depois delas não sai texto nenhum
 * ao cliente, e o que reabre a conversa é a mensagem dele.
 */
export const PRAZO_DA_PAUSA_MS = 24 * 60 * 60 * 1_000;

/** A variável que liga o prazo da pausa no lote (KAM-353). Só o valor `ligada` a liga. */
export const VARIAVEL_DO_PRAZO_DA_PAUSA = "KAMBA_PAUSA_COM_PRAZO";

/** `true` só com `KAMBA_PAUSA_COM_PRAZO=ligada`: a flag nasce desligada (KAM-353, D1). */
export function prazoDaPausaLigado(ambiente: Readonly<Record<string, string | undefined>>): boolean {
  return (ambiente[VARIAVEL_DO_PRAZO_DA_PAUSA] ?? "").trim() === "ligada";
}

/**
 * O que a tabela de transições responde a um par (modo, gatilho).
 *
 * **Três respostas e não duas**, e a terceira é a que faz o resto funcionar:
 *
 * - `transita` — o modo muda. É uma das células que `docs/tecnica/01` §10.2
 *   nomeia;
 * - `sem_efeito` — o gatilho é legítimo neste modo e **não** muda o modo. Uma
 *   mensagem do cliente numa conversa em `bot` é tráfego normal; um `echo` numa
 *   conversa que já está em `dono` é o dono a continuar a falar;
 * - `rejeitada` — o gatilho não faz sentido neste modo, e é isto que o critério
 *   1 quer dizer com «qualquer outra transição é rejeitada».
 *
 * Sem o `sem_efeito`, cada mensagem do cliente numa conversa em `bot`
 * registava uma transição rejeitada e o contador de rejeições media tráfego em
 * vez de defeitos.
 */
export type Resposta =
  | { readonly tipo: "transita"; readonly para: Modo }
  | { readonly tipo: "sem_efeito" }
  | { readonly tipo: "rejeitada" };

/** O que a máquina precisa de saber da conversa para decidir. */
export interface EstadoDaConversa {
  readonly mode: Modo;
  readonly ultimaActividadeHumana: Date | null;
  /**
   * KAM-333, decisão 2A: a pausa é a da passagem degradada, sem colega chamado — a última
   * passagem da conversa está `degraded`, nenhuma está `waiting`, e o cliente não disse
   * «PARAR» desde que ela abriu. Só se lê em `pausada + cliente_escreveu`; ausente conta
   * como `false`, e a conversa não sai da pausa por um valor que ninguém leu.
   */
  readonly pausaPorDegradacao?: boolean;
  /**
   * KAM-343, decisão 10 (*proposta*): a pausa não veio de um «PARAR» — o cliente não revogou o
   * `marketing` desde que a última passagem da conversa abriu. Só se lê em `pausada +
   * handoff_resolvido`; ausente conta como `false`, e a pausa fica.
   */
  readonly pausaSemParar?: boolean;
  /**
   * KAM-425: o silêncio do dono que **esta loja** escolheu (`atendimento.silencio_dono_min`).
   * Só se lê em `dono + cliente_escreveu`; ausente vale o `SILENCIO_DO_DONO_MS`.
   */
  readonly silencioDoDonoMs?: number;
}

/**
 * O que uma mudança de modo produziu.
 *
 * `mudou` é `false` tanto para `sem_efeito` como para `rejeitada` **e também**
 * para a corrida perdida: dois processos a disparar o mesmo gatilho ao mesmo
 * tempo, e só um escreve. A diferença lê-se no `resposta` e no `ganhou`, e os
 * três casos contam-se em métricas diferentes — ver `metricas.ts`.
 */
export interface ResultadoDaMudanca {
  readonly resposta: Resposta;
  /** O modo que a conversa tem **depois** desta chamada. */
  readonly modo: Modo;
  /** `true` quando foi **esta** chamada que escreveu a coluna. */
  readonly mudou: boolean;
  /**
   * `false` quando a resposta era `transita` e o `UPDATE` não casou linha
   * nenhuma: outro processo transitou primeiro.
   *
   * É o equivalente do «zero linhas» do `SQL_AVANCAR_ESTADO` do KAM-015, e pela
   * mesma razão existe em separado do `mudou`: um gatilho que não teve efeito
   * porque já estava no destino não é a mesma coisa que um gatilho que perdeu
   * uma corrida, e um painel que os some não sabe qual dos dois subiu.
   */
  readonly ganhou: boolean;
  /** O `event_id` do `conversation.mode_changed` emitido, ou `null`. */
  readonly eventoId: string | null;
}

/**
 * O mínimo de um cliente SQL de que este módulo depende.
 *
 * `rows` **somente de leitura**, como o `ClienteDoChr` do KAM-014 e o
 * `ClienteSql` do KAM-015, e pela razão que o primeiro escreveu: este módulo
 * corre sobre a ligação que quem o constrói lhe der, e um `rows` mutável
 * obrigava quem a liga a provar que não a altera.
 */
export interface ClienteSql {
  query(
    sql: string,
    parametros?: readonly unknown[],
  ): Promise<{ readonly rows: readonly Readonly<Record<string, unknown>>[] }>;
}

/**
 * Uma transacção com contexto de tenant, sobre a ligação de `kamba_app`.
 *
 * **Não recebe o cliente**, exactamente como o `ComTenant` do `chr/chr.ts`, e
 * pela mesma razão de tipos: o `comTenant` de `tenant_guard` declara o seu
 * `ClienteSql` com `query` a devolver `Promise<unknown>`, e uma função que
 * receba um cliente mais estreito não é atribuível a uma que receba um mais
 * lato. Quem monta a máquina fecha sobre a sua própria ligação:
 *
 * ```ts
 * comTenant: (tenant, trabalho) => comTenant(bd, tenant, () => trabalho(bd))
 * ```
 *
 * E ganha-se a propriedade que importa aqui mais do que no CHR: **não há como
 * escrever `conversations.mode` fora de uma transacção com contexto**, e por
 * isso não há como tomar o *lock* da conversa fora dela — um
 * `pg_advisory_xact_lock` sem transacção é largado na instrução seguinte, o que
 * é o mesmo que não existir.
 */
export type ComTenant = <T>(
  tenantId: string,
  trabalho: (cliente: ClienteSql) => Promise<T>,
) => Promise<T>;

/**
 * Porta: emitir o `conversation.mode_changed` na transacção de quem chama.
 *
 * Porta e não chamada directa pela regra do KAM-005 e do ADR-009 — o envelope
 * constrói-se **em SQL**, por `platform.evt_emitir` — e pela mesma forma que o
 * `Emitir` do `consentimento/contrato.ts`. `null` deixa a máquina a funcionar
 * sem emitir, que é o que as baterias do *gate* 4 usam.
 *
 * **Emite a `v3`** (KAM-326): a carga é `{thread_id, modo}` com os quatro modos
 * da conversa. Até à v2 era `channel_mode ∈ {ai, humano, desligado}`, e o `dono`
 * saía como `humano` — um consumidor do barramento não distinguia o dono na
 * app de um agente no Chatwoot.
 *
 * **Recebe o cliente**, ao contrário do `ComTenant` acima, e tem de o receber:
 * a emissão corre **dentro** da transacção que escreveu o modo, para que as
 * duas confirmem juntas ou não confirme nenhuma. Uma porta que abrisse ligação
 * própria publicava uma mudança de modo que podia não ter acontecido.
 */
export type EmitirModoMudado = (
  cliente: ClienteSql,
  tenantId: string,
  conversationId: string,
  threadId: string,
  modo: Modo,
) => Promise<string>;

/** O tipo e a versão do contrato publicado que este módulo emite. */
export const TIPO_MODE_CHANGED = "conversation.mode_changed";
export const VERSAO_MODE_CHANGED = 3;

/**
 * O tipo de agregado do evento. É `conversa`, como o `v3.schema.json` exige
 * (`agregado.tipo` tem `const: "conversa"`).
 */
export const AGREGADO_MODE_CHANGED = "conversa";
