/**
 * O CHR: o que acontece a uma `message` ou a um `echo` depois do KAM-013.
 *
 * É a decisão toda, e é testável sem fila: recebe um `EventoDeEntrada` e
 * devolve o que fez. Quem o liga ao *worker* é
 * `services/worker-canal/src/entrada.ts`, substituindo o braço `chr` do
 * `Encaminhador`.
 *
 * ## A ordem, e cada passo é uma porta
 *
 * 1. **Resolver o canal** (`kamba_resolver`, sem contexto). Desconhecido →
 *    quarentena `canal_desconhecido`, 0 *jobs*, alerta (critério 2).
 * 2. **Guarda do Fluxo B** (ADR-011, em memória, sobre o que o passo 1 trouxe).
 *    Recusado → 0 *jobs*, alerta (critério 5).
 * 3. **Matriz de estados** (§7.2, pelo `tenantGate` do KAM-009). Se não
 *    autoriza `registar_entrada`, não se abre conversa nenhuma; se autoriza
 *    `registar_entrada` e não `processar_entrada`, abre-se a conversa e o AGR
 *    não recebe nada (critério 3). **Uma excepção, a conversa do teste do dono**
 *    (KAM-547): numa loja em `onboarding`, enquanto a tentativa está aberta, a
 *    conversa de onde veio a palavra do teste segue como numa loja activa, com
 *    o aviso e o assistente. É a `mensagem_de_teste` da matriz; sem ela o teste
 *    que activa a loja esperava por uma resposta que só uma loja activa dava.
 * 4. **Resolver o contacto** (`kamba_identity`, com contexto). É aqui que o
 *    BSUID e o telefone convergem no mesmo `contact_id` e que uma fusão emite
 *    `contact.merged` (critério 4).
 * 5. **Abrir a conversa** (`kamba_app`, com contexto). A janela de 24 h abre-se
 *    aqui.
 * 6. **Entregar.** `mode = bot` → AGR; qualquer outro modo, e todo o `echo` →
 *    dono/HND (critério 7). Um `echo` nunca chega ao AGR.
 *
 * **O `tenant_id` nasce no passo 1 e mais nada o produz.** Nenhum dos passos
 * seguintes o recebe de fora: vem sempre do `ChannelContext`, que é o que
 * `docs/tecnica/01` §7.2 exige para a ToolLayer só aceitar o que vier do estado.
 *
 * ## Três ligações, três papéis, e nenhuma faz o trabalho de outra
 *
 * `kamba_resolver` para o passo 1 e para a guarda de arranque; `kamba_identity`
 * para o passo 4; `kamba_app` para o passo 5. É o padrão do `consumidor.ts`,
 * que já abre duas ligações com dois papéis. Dar uma ligação só — a de
 * `kamba_batch`, que vê tudo — resolvia os três passos e era exactamente o que
 * o ADR-015 recusa.
 *
 * ## Este módulo não lança por nada que venha do corpo
 *
 * Um canal desconhecido, uma mensagem sem identidade, um Fluxo B, um estado que
 * recusa: nenhum é erro. O que lança é o que vier da base, que é o que uma
 * retentativa pode resolver — e é assim que o `registo.ts` do KAM-013 distingue
 * «já tratado» de «repetir»: se o braço `chr` lançar, o `processado_at` não é
 * escrito e o *job* volta à fila.
 *
 * ## O que este módulo **não** faz
 *
 * Não envia (KAM-015), não transita modos (KAM-018), não espelha no Chatwoot
 * (KAM-019), não pede consentimento (KAM-022) e **não limita a frequência da
 * mensagem estática**: a célula `suspenso` da matriz diz «uma vez por
 * contacto/24 h», e o que a matriz responde é «pode», não «quantas vezes» — a
 * contagem por contacto é de quem envia (`docs/tecnica/01` §8, e a docstring do
 * `ten/estados.ts` já o escreve). O resultado leva a acção que a matriz
 * autoriza (`saida`) para quem enviar a usar.
 */

import { eContinuar, eParar } from "../consentimento/parar.ts";
import type { BotaoDoAviso } from "../consentimento/contrato.ts";
import { BOTOES } from "../consentimento/contrato.ts";
import type { Persona } from "../dono/contrato.ts";
import { personaDe } from "../dono/persona.ts";
import type { EventoDeEntrada, Interlocutor } from "../entrada/explosao.ts";
import type { Pin } from "../identity/moradas.ts";
import { BOTAO_DO_COLEGA } from "../modos/ligacao.ts";
import type { PedidoDeMidia, ResultadoDeMidia } from "../med/contrato.ts";
import { type Accao, type DecisaoDoGate, tenantGate } from "../ten/estados.ts";
import type { ResolvedorDeCanal } from "./canal.ts";
import {
  SQL_GRAVAR_MENSAGEM_DO_WHATSAPP,
  SQL_ESCOLHER_O_ASSISTENTE,
  SQL_MARCAR_TESTE_RECEBIDO,
  SQL_ASSISTENTE_PARADO,
  SQL_CONFIRMA_PAGAMENTOS,
  SQL_PAPEL,
  SQL_TESTE_ABERTO,
  SQL_TRANSFERENCIA_POR_PAGAR,
  SQL_PERGUNTA_PENDENTE,
} from "./consultas.ts";
import { abrirConversa, type Conversa } from "./conversas.ts";
import {
  type AgentInvocation,
  type ChannelContext,
  type ClienteDoChr,
  type Desfecho,
  MODO_POR_OMISSAO,
  type Modo,
  type MotivoDoChr,
} from "./contrato.ts";
import { recusaDoFluxoB } from "./fluxo_b.ts";
import { messageIdDe, montarInvocacao } from "./invocacao.ts";
import {
  METRICA_EM_QUARENTENA,
  METRICA_RESOLUCOES,
  type MetricasDoChr,
} from "./metricas.ts";

/**
 * Para onde o CHR entrega. Uma porta por destino, como o `Encaminhador` do
 * KAM-013 — e pela mesma razão: o tratador é de outro ticket, e um tratador
 * inventado aqui era desenho sem critério de aceitação.
 */

/** O «Continuar» do aviso de consentimento: depois dele, a pergunta pendente responde-se (5A). */
const BOTAO_CONTINUAR: BotaoDoAviso = "continuar";

export interface EntregaDoChr {
  /** O turno vai ao AGR (KAM-025). Idempotente: ver `jobIdDe`. */
  agr(invocacao: AgentInvocation): Promise<void>;
  /**
   * A mensagem vai ao dono ou ao Chatwoot (KAM-018, KAM-019).
   *
   * Recebe o contexto e o modo, e **não** uma invocação: o contrato
   * `agent_invocation` é do AGR, e o que o dono recebe é desenho do KAM-019.
   */
  dono(entrega: {
    readonly contexto: ChannelContext;
    readonly conversationId: string | null;
    readonly contactId: string | null;
    readonly wamid: string;
    readonly modo: Modo | null;
    /**
     * Quem está do outro lado, **só nos `echo`** e `null` numa `message`.
     *
     * Acrescentado pelo KAM-017, e é o mínimo que o faz funcionar. Numa
     * `message` o contacto já vem resolvido no `contactId`; num `echo` o CHR
     * **não** o resolve de propósito — ver a nota do ramo do `echo` em
     * `tratar` —, e o tratador da coexistência precisa do destinatário para
     * saber que conversa transitar. Passá-lo aqui mantém o CHR sem resolver
     * identidade num `echo`, que é a propriedade que aquela nota protege.
     */
    readonly interlocutor?: Interlocutor | null;
    /**
     * `true` só num `echo` cujo corpo é o `/bot` (KAM-327): o gatilho
     * `comando_bot`, e não o `echo_do_dono`. Ausente em tudo o resto.
     */
    readonly comandoBot?: true;
    /**
     * O tipo e o texto de uma `message` do cliente (KAM-343): o que o espelho no
     * provedor de atendimento mostra ao agente. Ausente num `echo`.
     */
    readonly mensagem?: {
      readonly waType: string;
      readonly texto: string | null;
      /** O `id` do botão tocado (KAM-635): sem ele o colega lia «[interactive]». */
      readonly botao?: string;
    };
  }): Promise<void>;
}

/**
 * Diz ao cliente que a conversa está com a loja, quando ele toca num botão do aviso que já não tem efeito
 * (KAM-635). **Não levanta**: a mensagem já foi entregue, e repetir o *job* não a entregava melhor.
 */
export interface BotaoComPessoa {
  (toque: {
    readonly tenantId: string;
    readonly contactId: string;
    readonly conversationId: string;
    readonly channelId: string;
    readonly phoneNumberId: string;
    readonly wamid: string;
  }): Promise<void>;
}

/** Os botões que não fazem nada com uma pessoa a responder: os do aviso, e o «Falar com um colega» do assistente. */
const BOTOES_SEM_EFEITO: readonly string[] = [...BOTOES, "falar_com_humano"];

/**
 * A máquina de modos do KAM-018, como o CHR a usa (KAM-327): dispara o
 * `cliente_escreveu` numa conversa que não está em `bot` e devolve o modo que
 * fica. É esse modo, e não o lido ao abrir a conversa, que decide entre o AGR e
 * o dono.
 */
export interface ModosDoChr {
  (alvo: { readonly tenantId: string; readonly conversationId: string }): Promise<Modo>;
}

/**
 * O `ConsentGate` do KAM-022, como o CHR o usa (KAM-329): corre numa mensagem
 * **do cliente** numa conversa em `bot` ou `pausada`, e diz se o AGR pode ser
 * invocado e o modo que a conversa tem depois dele. Quem o monta traduz a
 * entrada e liga a máquina de modos (`consentimentoPelaMaquina`, `modos/`).
 */
export interface ConsentimentoDoChr {
  (pedido: {
    readonly tenantId: string;
    readonly contactId: string;
    readonly conversationId: string;
    readonly channelId: string;
    readonly phoneNumberId: string;
    readonly wamid: string;
    /** A hora da Meta, ou `null` quando o *webhook* não a trouxe. */
    readonly hora: string | null;
    readonly botao: string | null;
    readonly texto: string | null;
    readonly modo: Modo;
    /** KAM-605: a loja não pagou a mensalidade, e a confirmação do «PARAR» não convida a escrever outra vez. */
    readonly assistenteParado?: boolean;
  }): Promise<{
    readonly invocaAgr: boolean;
    readonly modo: Modo;
    /**
     * KAM-343, decisão 5A: o «Continuar» desbloqueou o assistente **agora** — o gate gravou o
     * consentimento, ou a pausa reactivou-se. Só então se retoma a pergunta pendente: um
     * «Continuar» antigo, ou o segundo de dois, não a responde outra vez.
     */
    readonly retoma?: boolean;
  }>;
}

/**
 * O pin do cliente (KAM-395): junta-o, cifrado, à morada de entrega que se está a recolher.
 * Sem morada em recolha não guarda nada. É a `juntarPin` da identidade, já com a ligação.
 */
export interface PinDoCliente {
  (pedido: { readonly tenantId: string; readonly contactId: string; readonly pin: Pin }): Promise<void>;
}

/** Quem põe uma linha na quarentena. É o `porEmQuarentena` do KAM-013. */
export interface Quarentena {
  (evento: EventoDeEntrada, motivo: MotivoDoChr): Promise<void>;
}

/** Quem resolve o contacto. É o `resolveContact` do KAM-008, já com a ligação. */
export interface ResolucaoDeContacto {
  (pedido: {
    readonly tenantId: string;
    readonly bsuid: string | null;
    readonly telefone: string | null;
  }): Promise<{ readonly contactId: string }>;
}

/** O que o CHR escreve no registo. Só campos da *allowlist* (KAM-068). */
export interface Registo {
  (campos: {
    readonly outcome: string;
    readonly msg_id?: string;
    readonly wa_type?: string;
    readonly error_code?: string;
    readonly latency_ms?: number;
  }): void;
}

/** O que aconteceu a um evento no CHR. */
export interface ResultadoDoChr {
  readonly desfecho: Desfecho;
  /** O contexto resolvido, ou `null` se o canal é desconhecido. */
  readonly contexto: ChannelContext | null;
  /**
   * A decisão da matriz que **decidiu este desfecho**, ou `null` se não se
   * chegou lá.
   *
   * Não é sempre a mesma pergunta, e dizer «a de `processar_entrada`» era
   * mentir num caso: num canal `desligado` é a de `registar_entrada`, porque é
   * essa que nega primeiro. Hoje as duas coincidem em `permitido`, e num regime
   * futuro em que `registar_entrada` seja falso e `processar_entrada` verdadeiro
   * deixariam de coincidir. Quem precisa de saber **qual** das duas lê o
   * `desfecho`: `estado_recusou` sem `conversationId` é a primeira, com
   * `conversationId` é a segunda. Achado da revisão adversarial.
   */
  readonly decisao: DecisaoDoGate | null;
  /**
   * A saída automática que a matriz autoriza, ou `null`.
   *
   * É a coluna «Saída automática» do §7.2 em forma de acção: `mensagem_estatica`
   * num tenant ou canal `suspenso`, `mensagem_de_teste` em `pendente`. **Quem
   * envia é KAM-015**, e é lá que vive o «uma vez por contacto/24 h» — o que
   * este campo diz é o que é permitido, não quantas vezes.
   */
  readonly saida: Accao | null;
  readonly conversationId: string | null;
  readonly contactId: string | null;
  /** O *job* entregue ao AGR, ou `null`. Para os testes do critério 6. */
  readonly invocacao: AgentInvocation | null;
  /** O motivo de quarentena, ou `null`. */
  readonly motivo: MotivoDoChr | null;
}

/**
 * Uma transacção com contexto de tenant, sobre a ligação de `kamba_app`.
 *
 * **Não recebe o cliente**, e isso resolve um problema de tipos real: o
 * `comTenant` de `@kamba/core-ts/tenant_guard` declara o seu `ClienteSql` com
 * `query` a devolver `Promise<unknown>` — propositadamente lato, porque não lê
 * nada —, e uma função que receba um cliente **mais estreito** não é atribuível
 * a uma que receba um mais lato. Quem monta o CHR fecha sobre a sua própria
 * ligação e passa-a nos dois sítios, que é o que o `entrada.ts` faz:
 *
 * ```ts
 * comTenant: (tenant, trabalho) => comTenant(bd, tenant, () => trabalho(bd))
 * ```
 *
 * E ganha-se uma propriedade: o CHR não tem ligação nenhuma à mão fora de uma
 * transacção com contexto. Não há como escrever em `conversations` sem passar
 * por aqui.
 */
/**
 * A recepção de uma foto do dono (KAM-231), ou da imagem de um cliente (KAM-384): o `receber` do MED do KAM-020,
 * montado por quem compõe o processo. **Opcional**: sem ela, uma `image` vai ao
 * AGR sem `asset_id`, como até aqui: o dono é encaminhado para o painel, e ao cliente pede-se texto.
 */
export type RecepcaoDeMidia = (pedido: PedidoDeMidia) => Promise<ResultadoDeMidia>;

export type ComTenant = <T>(
  tenant: string,
  trabalho: (cliente: ClienteDoChr) => Promise<T>,
) => Promise<T>;

/** As acções que o CHR pergunta à matriz. */
const REGISTAR: Accao = "registar_entrada";
const PROCESSAR: Accao = "processar_entrada";
const ESTATICA: Accao = "mensagem_estatica";
const TESTE: Accao = "mensagem_de_teste";

/**
 * A saída automática que o regime autoriza, pela ordem do §7.2.
 *
 * `mensagem_estatica` antes de `mensagem_de_teste` porque é a única das duas
 * que a tabela escreve como saída de uma linha (`suspenso`); a mensagem de
 * teste é a nota da linha `pendente`. Num regime que autorize as duas — o
 * `ativo` — não há saída automática a anunciar, e é por isso que esta função só
 * é chamada quando `processar_entrada` **não** é permitido.
 */
function saidaAutomatica(
  estadoTenant: string,
  estadoCanal: string,
): Accao | null {
  if (tenantGate(estadoTenant, estadoCanal, ESTATICA).permitido) return ESTATICA;
  if (tenantGate(estadoTenant, estadoCanal, TESTE).permitido) return TESTE;
  return null;
}

/** A partir de quanto atraso conta a hora da Meta: abaixo disto, a diferença é do segundo e da rede. *Proposta*. */
const ATRASO_DE_UMA_REPETICAO_MS = 60_000;

/**
 * Quando a mensagem chegou, para a janela de 24 h (KAM-466). É agora, menos numa que esperou na fila: a janela da
 * Meta conta de quando o cliente escreveu, e com a hora da repetição julgava-se aberta uma que já fechou.
 */
export function quandoChegou(hora: string | undefined, agora: Date): Date {
  const daMeta = hora === undefined ? Number.NaN : Date.parse(hora);
  return agora.getTime() - daMeta > ATRASO_DE_UMA_REPETICAO_MS ? new Date(daMeta) : agora;
}

/**
 * O que ainda se toca com o assistente parado (KAM-534 e KAM-605): os botões de uma encomenda já feita, que o AGR manda
 * (`BOTOES_QUE_PASSAM`, em `services/agr/src/kamba_agr/loja_parada.py`; um ensaio confronta as duas listas). Incluem os
 * das mensagens-modelo da Meta, que não se podem tirar de lá. Os que começam uma compra não passam.
 */
const BOTOES_COM_O_ASSISTENTE_PARADO = [
  "falta:", "dia:", "corr:", "enc:", "pagar:", "tentar:", "resto:", "pago:", "paguei:", "anexo:", "comprovativo:",
] as const;
/**
 * O CHR. Uma instância por processo.
 *
 * Não abre ligações nem filas: recebe as portas de quem a constrói, como todo
 * o resto desta biblioteca.
 */
export class Chr {
  readonly #resolvedor: ResolvedorDeCanal;
  readonly #contacto: ResolucaoDeContacto;
  readonly #entrega: EntregaDoChr;
  readonly #quarentena: Quarentena;
  readonly #metricas: MetricasDoChr;
  readonly #registar: Registo | undefined;
  readonly #agora: () => Date;
  readonly #comTenant: ComTenant;
  readonly #midia: RecepcaoDeMidia | undefined;
  readonly #modos: ModosDoChr | undefined;
  readonly #consentimento: ConsentimentoDoChr | undefined;
  readonly #pin: PinDoCliente | undefined;
  readonly #imagemDoCliente: boolean;
  readonly #comprovativos: boolean;
  readonly #paragem: boolean;
  readonly #continuarEscrito: boolean;
  readonly #botaoComPessoa: BotaoComPessoa | undefined;

  constructor(opcoes: {
    readonly resolvedor: ResolvedorDeCanal;
    readonly contacto: ResolucaoDeContacto;
    readonly entrega: EntregaDoChr;
    readonly quarentena: Quarentena;
    readonly metricas: MetricasDoChr;
    readonly registar?: Registo;
    readonly agora?: () => Date;
    readonly comTenant: ComTenant;
    readonly midia?: RecepcaoDeMidia;
    /** Sem ela, o modo é o lido ao abrir a conversa, como antes do KAM-327. */
    readonly modos?: ModosDoChr;
    /** Sem ele, a mensagem do cliente vai ao AGR sem o aviso, como antes do KAM-329. */
    readonly consentimento?: ConsentimentoDoChr;
    /** Sem ela, uma localização vai ao AGR sem se guardar, como antes do KAM-395. */
    readonly pin?: PinDoCliente;
    /** `true` guarda a imagem do cliente e lê a legenda dela como texto (KAM-384). */
    readonly imagemDoCliente?: boolean;
    /** `true`, com a de cima, guarda também o PDF de quem tem uma transferência por pagar (KAM-402). */
    readonly comprovativos?: boolean;
    /** `true` cala o assistente de uma loja que não pagou a mensalidade (KAM-534). */
    readonly paragem?: boolean;
    /** `true`: em pausa, «continuar» escrito vale o botão (KAM-635). Espera pelo parecer em `prod`. */
    readonly continuarEscrito?: boolean;
    /** Sem ela, um botão do aviso tocado com uma pessoa a responder não tem resposta. */
    readonly botaoComPessoa?: BotaoComPessoa;
  }) {
    this.#resolvedor = opcoes.resolvedor;
    this.#contacto = opcoes.contacto;
    this.#entrega = opcoes.entrega;
    this.#quarentena = opcoes.quarentena;
    this.#metricas = opcoes.metricas;
    this.#registar = opcoes.registar;
    this.#agora = opcoes.agora ?? (() => new Date());
    this.#comTenant = opcoes.comTenant;
    this.#midia = opcoes.midia;
    this.#modos = opcoes.modos;
    this.#consentimento = opcoes.consentimento;
    this.#pin = opcoes.pin;
    this.#imagemDoCliente = opcoes.imagemDoCliente ?? false;
    this.#comprovativos = this.#imagemDoCliente && (opcoes.comprovativos ?? false);
    this.#paragem = opcoes.paragem ?? false;
    this.#continuarEscrito = opcoes.continuarEscrito ?? false;
    this.#botaoComPessoa = opcoes.botaoComPessoa;
  }


  /**
   * Trata um evento `message` ou `echo`.
   *
   * @throws o que a base, a identidade ou a entrega lançarem. Nada do corpo
   *   lança: ver a nota do módulo.
   */
  async tratar(recebido: EventoDeEntrada): Promise<ResultadoDoChr> {
    let evento = recebido;
    // ------------------------------------------------- 1. resolver o canal
    //
    // Um evento sem `phone_number_id` não é um canal desconhecido por acidente:
    // é um `change` cujo `value.metadata` não trouxe o identificador, e sem ele
    // não há pergunta a fazer. Vai à quarentena pelo mesmo motivo, porque o
    // efeito é o mesmo — não se sabe de quem é —, e **não** se chama o
    // resolvedor nem se mede uma resolução que não houve: um `null` a contar
    // como falha de *cache* estragava o `chr_cache_hit_ratio`.
    const phoneNumberId = evento.phoneNumberId;
    let resolvido = null;
    if (phoneNumberId !== null) {
      const inicio = this.#agora().getTime();
      const leitura = await this.#resolvedor.resolver(phoneNumberId);
      this.#metricas.resolucao(this.#agora().getTime() - inicio, leitura.daCache);
      resolvido = leitura.resolvido;
    }

    if (resolvido === null) {
      return this.#paraQuarentena(evento, "canal_desconhecido", null);
    }
    const { contexto, tipoTenant } = resolvido;

    // ------------------------------------------------ 2. guarda do Fluxo B
    const recusa = recusaDoFluxoB(contexto, tipoTenant);
    if (recusa !== null) {
      // **Sem linha de quarentena, e isso é a letra do critério 5**, que pede
      // «0 *jobs*, alerta». O alerta é a métrica e a linha de registo; o
      // `error_code` leva um código da lista fechada deste módulo e não do
      // corpo. Impedir que o caso exista em produção é da guarda de arranque
      // (`verificarArranque`), que corre antes de o processo aceitar trabalho.
      this.#metricas.contar(METRICA_RESOLUCOES, "fluxo_b_recusado");
      this.#registar?.({
        outcome: "chr_fluxo_b_recusado",
        error_code: "fluxo_b_recusado",
        ...(evento.waType === null ? {} : { wa_type: evento.waType }),
      });
      return {
        desfecho: "fluxo_b_recusado",
        contexto,
        decisao: null,
        saida: null,
        conversationId: null,
        contactId: null,
        invocacao: null,
        motivo: null,
      };
    }

    // ----------------------------------------------- 3. matriz de estados
    const registar = tenantGate(contexto.estado_tenant, contexto.estado_canal, REGISTAR);
    if (!registar.permitido) {
      // Um canal `desligado`: a matriz diz que não chega entrada, e se chegou,
      // chegou por um caminho que já não devia existir. Não se abre conversa.
      //
      // O `inbound_events` **já tem** a linha deste evento — foi escrita pelo
      // *worker* do KAM-013, antes de o CHR existir —, e por isso «registar»
      // aqui é a conversa e não o registo de entrada. Está em `docs/chr.md` §4.
      return this.#recusadoPeloEstado(evento, contexto, registar, {
        conversationId: null,
        contactId: null,
      });
    }

    // --------------------------------- 4. e 5. contacto e conversa
    //
    // Um `echo` nunca vai ao AGR: entrega-se ao dono sem contacto nem conversa
    // resolvidos aqui. E o caminho mais estreito que nao inventa identidade — o
    // CHR continua a **nao** resolver contacto num `echo`, e isso e deliberado:
    // o destinatario vem de um campo ***proposta*, NAO VERIFICADO**
    // (`CAMPO_DO_DESTINATARIO`, fixado pelo KAM-017), e quem decide o que fazer
    // com um destinatario que nao resolve e a coexistencia, que o conta em vez
    // de o descartar. O modo transita-se em KAM-018.
    if (evento.kind === "echo") {
      await this.#entrega.dono({
        contexto,
        conversationId: null,
        contactId: null,
        wamid: evento.eventKey,
        modo: null,
        // **O KAM-017 fixou o campo do destinatario**, e passa-se aqui em vez
        // de o resolver: a propriedade que esta nota protege — o CHR nao
        // resolve identidade num `echo` — fica intacta, e quem precisa do
        // contacto (a coexistencia) resolve-o do seu lado, onde ja tem a porta
        // do KAM-008 e sabe o que fazer com um destinatario que nao resolve.
        interlocutor: evento.interlocutor,
        ...(evento.comandoBot === true ? { comandoBot: true as const } : {}),
      });
      return this.#entregue(evento, contexto, { conversationId: null, contactId: null });
    }

    const interlocutor = evento.interlocutor;
    if (
      interlocutor === null ||
      (interlocutor.bsuid === null && interlocutor.telefone === null)
    ) {
      // Uma `message` sem `from` **e** sem `from_user_id`. Não se pode resolver
      // contacto, e lançar punha o BullMQ a repetir sete dias um corpo que
      // nunca melhora. Ver `MOTIVOS_DO_CHR`.
      return this.#paraQuarentena(evento, "mensagem_sem_identidade", contexto);
    }

    const { contactId } = await this.#contacto({
      tenantId: contexto.tenant_id,
      bsuid: interlocutor.bsuid,
      telefone: interlocutor.telefone,
    });

    const alvo = {
      tenantId: contexto.tenant_id,
      contactId,
      channelId: contexto.channel_id,
    };
    // **A persona lê-se na mesma transacção que abre a conversa** (KAM-118,
    // critério 1). É o papel do contacto resolvido **neste** tenant, e mais
    // nada: o texto da mensagem não entra nesta decisão (o KAM-232 só o grava,
    // mais abaixo, depois de a persona estar lida), pelo que «sou o dono» não
    // tem por onde mudar coisa nenhuma (critério 2). Ver `SQL_PAPEL`.
    const processar = tenantGate(contexto.estado_tenant, contexto.estado_canal, PROCESSAR);
    const { conversa, persona, emTeste, parado: lojaParada } = await this.#comTenant(
      contexto.tenant_id,
      async (cliente): Promise<{ conversa: Conversa; persona: Persona; emTeste: boolean; parado: boolean }> => {
        const agora = this.#agora();
        const aberta = await abrirConversa(cliente, alvo, quandoChegou(evento.hora, agora));
        const linhas = await cliente.query(SQL_PAPEL, [contexto.tenant_id, contactId]);
        const quem = personaDe(linhas.rows[0]?.["papel"]);
        // KAM-202: o sinal do teste, e só o instante. Antes de qualquer decisão
        // sobre o modo ou o estado: o observador precisa dele mesmo quando a
        // mensagem não vai ao AGR, e é isso que o faz dar a causa certa. O do telefone do
        // dono não conta (KAM-547): com ele e o de outro telefone na janela, o teste falhava.
        if (evento.eTeste === true && quem === "cliente") {
          await cliente.query(SQL_MARCAR_TESTE_RECEBIDO, [contexto.tenant_id, aberta.id, agora]);
        }
        // KAM-547: só de um cliente, porque o teste mede o que um cliente vê.
        const podeSerTeste =
          !processar.permitido &&
          quem === "cliente" &&
          contexto.estado_tenant === "onboarding" &&
          tenantGate(contexto.estado_tenant, contexto.estado_canal, TESTE).permitido;
        const aberto = podeSerTeste
          ? (await cliente.query(SQL_TESTE_ABERTO, [contexto.tenant_id, aberta.id, agora])).rows[0]?.["aberto"] === true
          : false;
        const calado =
          this.#paragem &&
          quem === "cliente" &&
          (await cliente.query(SQL_ASSISTENTE_PARADO, [contexto.tenant_id])).rows[0]?.["parado"] === true &&
          // KAM-605: a segunda pessoa da loja confirma pagamentos do que já se vendeu, como o dono.
          (await cliente.query(SQL_CONFIRMA_PAGAMENTOS, [contexto.tenant_id, contactId])).rows[0]?.["confirma"] !== true;
        return { conversa: aberta, persona: quem, emTeste: aberto, parado: calado };
      },
    );
    const processa = processar.permitido || emTeste;

    // KAM-384: a legenda da imagem de um cliente é o que ele escreveu, e daqui para a frente é
    // o texto da mensagem: grava-se antes do aviso, e um «PARAR» nela vale. A do dono não.
    // KAM-402: a de um documento, só com os comprovativos.
    const legivel = evento.waType === "image" ? this.#imagemDoCliente : this.#comprovativos;
    if (legivel && persona === "cliente" && evento.legenda !== undefined) {
      evento = { ...evento, texto: evento.legenda };
    }

    // ------------------------------------------- 5b. o gatilho do cliente
    //
    // KAM-327. Fora de `bot`, a mensagem do cliente é o `cliente_escreveu` da
    // máquina, numa transacção dela, **depois** de a da conversa fechar (a
    // ligação é uma só). Em `dono` devolve a palavra ao bot se o silêncio do
    // dono expirou; em `humano` não muda nada; em `pausada` devolve-a ao bot só se
    // for a pausa da passagem degradada (KAM-333, decisão 2A) — a do «PARAR» e a do
    // abuso ficam, e é o gate abaixo, em pausa, que as trata. Em `bot` a célula é `sem_efeito`, e não se
    // abre transacção por cada mensagem para o confirmar.
    let modo =
      conversa.mode !== MODO_POR_OMISSAO && this.#modos !== undefined
        ? await this.#modos({ tenantId: contexto.tenant_id, conversationId: conversa.id })
        : conversa.mode;
    // KAM-534: o que é de uma encomenda já feita passa com o assistente parado, pelo caminho de sempre: o consentimento
    // incluído. As encomendas pagas seguem até ao fim, e o dinheiro do cliente não se perde por a loja nos dever.
    const parado = lojaParada && !(modo === MODO_POR_OMISSAO && (await this.#eDeUmaEncomendaJaFeita(evento, contexto, contactId)));
    const comPessoa = modo === "humano" || modo === "dono";
    // KAM-635: em pausa, «continuar» escrito vale o toque no botão, e segue por ele em tudo: a prova, a
    // pergunta que se retoma, e o aviso de pausa a quem ainda não o recebeu. O texto não se grava: é a escolha.
    let porEscrito = false;
    if (
      this.#continuarEscrito &&
      modo === "pausada" &&
      persona === "cliente" &&
      evento.kind === "message" &&
      evento.waType === "text" &&
      evento.texto != null &&
      eContinuar(evento.texto)
    ) {
      const { texto: _texto, ...semTexto } = evento;
      evento = { ...semTexto, waType: "interactive", botao: BOTAO_CONTINUAR };
      porEscrito = true;
    }
    // O modo com que a mensagem se entrega ao dono, quando não é o que fica (ver o «PARAR»).
    let modoDaEntrega: Modo | null = null;
    // O texto já gravado na `agent_messages` (6a), e a pergunta que o «Continuar» retoma (5A).
    let messageId: string | null = null;
    let retomada = false;

    // ------------------------------------------------ 5c. o consentimento
    //
    // KAM-329. A mensagem do **cliente** passa pelo `ConsentGate` antes do AGR
    // (em `bot`) e é o que reactiva uma conversa pausada (em `pausada`, depois
    // do aviso). O dono não passa: ele não é titular de dados da loja dele. Em
    // `dono` e `humano` a mensagem é de uma pessoa para uma pessoa, e o AGR não
    // corre. O gate pode mudar o modo («Falar com a loja», «PARAR», o
    // «Continuar» em `pausada`), e é o modo que ele devolve que decide abaixo.
    // Só com a matriz de estados a deixar processar: num tenant `pendente`,
    // `suspenso` ou `encerrado` (fora do teste do dono) o gate não grava prova nem muda modos, e a
    // mensagem segue para a recusa do estado como antes (achado 4 da revisão).
    // KAM-534: com o assistente parado o que se escreve não passa por aqui, salvo o «PARAR»: o aviso prometia uma resposta
    // que não vinha. KAM-605: os três botões do aviso passam, porque o toque numa encomenda já feita pode abri-lo. O
    // «Falar com a loja» vai a uma pessoa, e o «Continuar» só grava a prova: o botão da encomenda, tocado outra vez, já serve.
    const doAviso = lojaParada && modo === MODO_POR_OMISSAO && (BOTOES as readonly string[]).includes(evento.botao ?? "");
    if (
      this.#consentimento !== undefined &&
      persona === "cliente" &&
      evento.kind === "message" &&
      (!parado || doAviso || (evento.texto != null && eParar(evento.texto))) &&
      (modo === MODO_POR_OMISSAO ||
        modo === "pausada" ||
        // KAM-343: o «PARAR» vale «em qualquer ponto» (critério 5 do KAM-022), também com
        // um colega ou o dono a responder. Só ele: o resto da conversa é de pessoa a pessoa.
        ((modo === "humano" || modo === "dono") && evento.texto != null && eParar(evento.texto))) &&
      processa
    ) {
      // KAM-343, decisão 5A: o texto guarda-se **antes** do gate, para a pergunta do primeiro
      // contacto (ou da pausa) não se perder no aviso — o «Continuar» responde-lhe a seguir.
      // `(a confirmar por parecer)`: o texto fica guardado antes do consentimento.
      messageId = await this.#gravarTexto(evento, contexto.tenant_id, contactId, conversa.id);
      const passagem = await this.#consentimento({
        tenantId: contexto.tenant_id,
        contactId,
        conversationId: conversa.id,
        channelId: contexto.channel_id,
        // Não é nulo aqui: sem ele o canal não se resolvia (passo 1).
        phoneNumberId: phoneNumberId ?? "",
        wamid: evento.eventKey,
        hora: evento.hora ?? null,
        botao: evento.botao ?? null,
        texto: evento.texto ?? null,
        modo,
        assistenteParado: lojaParada,
      });
      // KAM-343, achado 1 da revisão da fase 4a: o «PARAR» com um colega a responder pausa a
      // conversa, mas o colega tem de o ver no Chatwoot, e o espelho só leva o que se entrega
      // em `humano`. Entrega-se com o modo de partida; a passagem fecha na volta seguinte do
      // lote (`SQL_PASSAGENS_A_EXPIRAR`, sem as alternativas).
      modoDaEntrega = modo === "humano" && passagem.modo === "pausada" ? modo : passagem.modo;
      // KAM-620: só quando o assistente lhe vai mesmo responder. Barrado, ou com a loja parada, resta-lhe a passagem.
      if (modo === MODO_POR_OMISSAO && evento.botao === BOTAO_CONTINUAR && passagem.invocaAgr && !lojaParada) {
        const quando = quandoChegou(evento.hora, this.#agora());
        await this.#comTenant(contexto.tenant_id, (cliente) =>
          cliente.query(SQL_ESCOLHER_O_ASSISTENTE, [contexto.tenant_id, conversa.id, quando]),
        );
      }
      // Só quando retomou mesmo: a palavra que só recebe o aviso não é uma retoma.
      if (porEscrito && passagem.modo === MODO_POR_OMISSAO) this.#registar?.({ outcome: "chr_continuar_escrito", msg_id: evento.eventKey });
      modo = passagem.modo;
      // shortcut: retoma só a última pergunta pendente (duas antes do «Continuar» dão uma
      // resposta), e uma resposta da loja pelo telemóvel não a marca como respondida; revê-se
      // se as jornadas do cliente o mostrarem.
      if (modo === MODO_POR_OMISSAO && passagem.retoma === true && evento.botao === BOTAO_CONTINUAR) {
        const pendente = await this.#comTenant(contexto.tenant_id, (cliente) =>
          cliente.query(SQL_PERGUNTA_PENDENTE, [contexto.tenant_id, conversa.id]),
        );
        const id = pendente.rows[0]?.["message_id"];
        if (typeof id === "string") {
          messageId = id;
          retomada = true;
        }
      }
      if (modo === MODO_POR_OMISSAO && !passagem.invocaAgr) {
        return this.#barradoPeloConsentimento(evento, contexto, {
          conversationId: conversa.id,
          contactId,
        });
      }
    }

    // --------------------------------------------------------- 6. entregar
    if (modo !== MODO_POR_OMISSAO) {
      // «Mensagens com `conversations.mode` ≠ `bot` **não** vão ao AGR; vão ao
      // dono/HND» — critério 7, e invariante de `docs/tecnica/01` §10.2. A
      // verificação é **antes** da matriz: uma conversa em modo `humano` não
      // vai ao AGR mesmo num tenant `ativo`, e um canal `suspenso` não muda
      // quem tem a palavra.
      await this.#entrega.dono({
        contexto,
        conversationId: conversa.id,
        contactId,
        wamid: evento.eventKey,
        modo: modoDaEntrega ?? modo,
        // KAM-343: o que o espelho no Chatwoot mostra ao agente, numa conversa em `humano`.
        mensagem: {
          waType: evento.waType ?? "desconhecido",
          texto: evento.texto ?? null,
          ...(evento.botao === undefined ? {} : { botao: evento.botao }),
        },
      });
      // KAM-635 (I3): um botão do aviso tocado com a conversa já entregue a uma pessoa ficava mudo.
      // Só quando já o estava: o toque que acabou de a passar já tem a resposta da passagem.
      if (
        this.#botaoComPessoa !== undefined &&
        comPessoa &&
        processa &&
        persona === "cliente" &&
        evento.kind === "message" &&
        BOTOES_SEM_EFEITO.includes(evento.botao ?? "")
      ) {
        await this.#botaoComPessoa({
          tenantId: contexto.tenant_id,
          contactId,
          conversationId: conversa.id,
          channelId: contexto.channel_id,
          phoneNumberId: phoneNumberId ?? "",
          wamid: evento.eventKey,
        });
      }
      return this.#entregue(evento, contexto, {
        conversationId: conversa.id,
        contactId,
      });
    }

    if (!processa) {
      // `pendente`, `suspenso` ou `encerrado`: a conversa fica registada e o
      // AGR não recebe nada. A saída automática vai no resultado.
      return this.#recusadoPeloEstado(evento, contexto, processar, {
        conversationId: conversa.id,
        contactId,
      });
    }

    // ------------------------------------- 6. o assistente parado (KAM-534)
    //
    // A loja não pagou a mensalidade: o assistente não responde aos clientes e nada se lhes diz (decisão do fundador,
    // 2026-12-27). É a única excepção à I1, e só a loja a desfaz. A conversa ficou aberta e a janela de 24 h conta desta
    // mensagem; o texto não se guarda, porque ninguém o ia ler. O dono escreve ao assistente como antes, e o que já
    // está com ele ou com um colega saiu acima.
    if (parado) return this.#paradoPorFaltaDePagamento(evento, contexto, { conversationId: conversa.id, contactId });

    // ------------------------------------- 6a. o texto na fonte persistida
    //
    // KAM-232. Uma `message` `text` grava o corpo na `agent_messages`, e a
    // invocação leva só o identificador — o `agent_invocation` nunca leva o
    // corpo (KAM-186; decisão 1 do fundador, bloco do KAM-217). **Só aqui**, com
    // a conversa em `bot` e a matriz a deixar processar: uma mensagem que não
    // vai ao AGR não precisa de o texto ficar guardado para ele.
    //
    // O identificador é determinístico (`messageIdDe`), e a reentrega do mesmo
    // `wamid` não grava segunda linha. Grava-se **antes** de entregar: se a
    // entrega falhar, o *job* da `wa-inbound` repete, a linha fica a mesma, e o
    // AGR nunca recebe um identificador que não se lê.
    if (messageId === null) {
      messageId = await this.#gravarTexto(evento, contexto.tenant_id, contactId, conversa.id);
    }

    // ------------------------------------------ 6b. a imagem, pelo MED
    //
    // KAM-231. Uma `image` **do dono** passa pelo MED do KAM-020: descarrega da
    // Meta, confere o tipo real, guarda no STO e devolve o `asset_id` da
    // `media_assets`. A invocação leva esse identificador, e nunca os bytes nem
    // o `media_id` da Meta: os detalhes da Meta não saem do CHR. Só aqui, com a
    // conversa em `bot` e a matriz a deixar processar, pela razão do texto.
    //
    // KAM-384. A de um **cliente** também, com a flag, e com outra política no MED
    // (`doCliente`): prazo, só JPEG e PNG, e sem metadados. Aqui o consentimento já foi dado
    // (5c), e só no Vendedor: os Serviços não têm passo nenhum que use uma imagem.
    //
    // KAM-402. O ficheiro de um cliente com uma transferência por pagar pode ser o comprovativo:
    // aí guarda-se também o PDF, e uma descarga que falhe volta a tentar-se fora da entrada
    // (`insiste`). Sem transferência por pagar um PDF não se guarda: ninguém o ia usar.
    //
    // O MED é idempotente pela `(tenant_id, wamid, media_id)`: a reentrega do
    // mesmo `wamid` não descarrega outra vez, e devolve o mesmo `asset_id`. Um
    // `rejeitado`, um `falhou` ou um `pendente` vão ao AGR **sem** `asset_id`, e
    // quem a mandou recebe a resposta de uma foto que não chegou. Uma falha da base
    // lança, e o *job* da `wa-inbound` repete.
    let assetId: string | null = null;
    const imagem = evento.waType === "image";
    const doCliente = persona === "cliente" && this.#imagemDoCliente && contexto.vertical === "vendedor";
    const temFicheiro =
      this.#midia !== undefined && evento.kind === "message" && typeof evento.mediaId === "string";
    const comprovativo =
      temFicheiro &&
      doCliente &&
      this.#comprovativos &&
      (imagem || evento.waType === "document") &&
      (await this.#temTransferenciaPorPagar(contexto.tenant_id, contactId));
    if (
      this.#midia !== undefined &&
      evento.kind === "message" &&
      evento.waType !== null &&
      typeof evento.mediaId === "string" &&
      (comprovativo || (imagem && (persona === "dono" || doCliente)))
    ) {
      const recebida = await this.#midia({
        tenantId: contexto.tenant_id,
        contactId,
        conversationId: conversa.id,
        wamid: evento.eventKey,
        mediaId: evento.mediaId,
        waType: evento.waType,
        ...(persona === "dono" ? {} : { doCliente: true as const }),
        ...(comprovativo ? { insiste: true as const } : {}),
        ...(evento.mimeAnunciado === undefined
          ? {}
          : { contentTypeAnunciado: evento.mimeAnunciado }),
      });
      if (recebida.estado === "armazenado") assetId = recebida.assetId;
    }

    // -------------------------------------- 6c. o pin do cliente (KAM-395)
    //
    // Só aqui, com o consentimento dado, a conversa em `bot` e a matriz a deixar processar.
    // Guarda-se **antes** de entregar: o turno que o AGR abre pergunta ao COM se já há pin, e
    // o `agent_invocation` leva só o tipo `location`. Uma falha lança, e o *job* repete.
    if (
      this.#pin !== undefined &&
      persona === "cliente" &&
      evento.kind === "message" &&
      evento.waType === "location" &&
      evento.pin !== undefined
    ) {
      await this.#pin({ tenantId: contexto.tenant_id, contactId, pin: evento.pin });
    }

    const invocacao = montarInvocacao({
      contexto,
      contactId,
      conversationId: conversa.id,
      wamid: evento.eventKey,
      // A pergunta retomada vai como o texto que era, e não como o toque no «Continuar».
      type: retomada ? "text" : (evento.waType ?? "outro"),
      modo,
      persona,
      botao: retomada ? null : (evento.botao ?? null),
      messageId,
      assetId,
    });
    await this.#entrega.agr(invocacao);
    this.#metricas.contar(METRICA_RESOLUCOES, "encaminhado");
    this.#registar?.({
      outcome: "chr_encaminhado",
      ...(evento.waType === null ? {} : { wa_type: evento.waType }),
    });
    return {
      desfecho: "encaminhado",
      contexto,
      decisao: processar,
      saida: null,
      conversationId: conversa.id,
      contactId,
      invocacao,
      motivo: null,
    };
  }

  /** Se o que o cliente mandou pode ser o comprovativo de uma transferência (KAM-402). */
  async #temTransferenciaPorPagar(tenantId: string, contactId: string): Promise<boolean> {
    const { rows } = await this.#comTenant(tenantId, (cliente) =>
      cliente.query(SQL_TRANSFERENCIA_POR_PAGAR, [tenantId, contactId]),
    );
    return rows[0]?.["por_pagar"] === true;
  }

  /** Grava o texto de uma `message` na `agent_messages` (KAM-232), ou `null` sem texto. */
  async #gravarTexto(
    evento: EventoDeEntrada,
    tenantId: string,
    contactId: string,
    conversationId: string,
  ): Promise<string | null> {
    const corpo = evento.texto;
    if (evento.kind !== "message" || typeof corpo !== "string" || corpo === "") return null;
    const id = messageIdDe(tenantId, evento.eventKey);
    await this.#comTenant(tenantId, (cliente) =>
      cliente.query(SQL_GRAVAR_MENSAGEM_DO_WHATSAPP, [id, tenantId, contactId, conversationId, corpo]),
    );
    return id;
  }

  async #paraQuarentena(
    evento: EventoDeEntrada,
    motivo: MotivoDoChr,
    contexto: ChannelContext | null,
  ): Promise<ResultadoDoChr> {
    // KAM-232: o texto do cliente não vai à quarentena, seja qual for o
    // adaptador. O de produção já só copia campos nomeados; este é o segundo.
    // KAM-395: nem o sítio onde ele está. KAM-384: nem a legenda de uma imagem.
    const { texto: _texto, pin: _pin, legenda: _legenda, ...semConteudo } = evento;
    await this.#quarentena(semConteudo, motivo);
    this.#metricas.contar(METRICA_EM_QUARENTENA, motivo);
    this.#metricas.contar(METRICA_RESOLUCOES, "em_quarentena");
    // O que este módulo escreve é o `outcome` e um `error_code` da sua própria
    // lista fechada — nunca o `phone_number_id` nem o `event_key`, que a
    // *allowlist* do KAM-068 recusa de qualquer forma (erro de compilação).
    this.#registar?.({
      outcome: "chr_em_quarentena",
      error_code: motivo,
      ...(evento.waType === null ? {} : { wa_type: evento.waType }),
    });
    return {
      desfecho: "em_quarentena",
      contexto,
      decisao: null,
      saida: null,
      conversationId: null,
      contactId: null,
      invocacao: null,
      motivo,
    };
  }

  #recusadoPeloEstado(
    evento: EventoDeEntrada,
    contexto: ChannelContext,
    decisao: DecisaoDoGate,
    resto: {
      readonly conversationId: string | null;
      readonly contactId: string | null;
    },
  ): ResultadoDoChr {
    this.#metricas.contar(METRICA_RESOLUCOES, "estado_recusou");
    this.#registar?.({
      outcome: "chr_estado_recusou",
      error_code: `estado_${decisao.regime}`,
      ...(evento.waType === null ? {} : { wa_type: evento.waType }),
    });
    return {
      desfecho: "estado_recusou",
      contexto,
      decisao,
      saida: saidaAutomatica(contexto.estado_tenant, contexto.estado_canal),
      invocacao: null,
      motivo: null,
      ...resto,
    };
  }

  async #eDeUmaEncomendaJaFeita(evento: EventoDeEntrada, contexto: ChannelContext, contactId: string): Promise<boolean> {
    if (contexto.vertical !== "vendedor") return false;
    // Leva a conversa a uma pessoa da loja, e não ao assistente.
    if (evento.botao === BOTAO_DO_COLEGA) return true;
    if (BOTOES_COM_O_ASSISTENTE_PARADO.some((p) => evento.botao?.startsWith(p) === true)) return true;
    return (
      this.#comprovativos && this.#midia !== undefined && evento.kind === "message" && typeof evento.mediaId === "string" &&
      (evento.waType === "image" || evento.waType === "document") &&
      (await this.#temTransferenciaPorPagar(contexto.tenant_id, contactId))
    );
  }

  #paradoPorFaltaDePagamento(
    evento: EventoDeEntrada,
    contexto: ChannelContext,
    resto: { readonly conversationId: string; readonly contactId: string },
  ): ResultadoDoChr {
    this.#metricas.contar(METRICA_RESOLUCOES, "assistente_parado");
    this.#registar?.({
      outcome: "chr_assistente_parado",
      ...(evento.waType === null ? {} : { wa_type: evento.waType }),
    });
    return { desfecho: "assistente_parado", contexto, decisao: null, saida: null, invocacao: null, motivo: null, ...resto };
  }

  #barradoPeloConsentimento(
    evento: EventoDeEntrada,
    contexto: ChannelContext,
    resto: {
      readonly conversationId: string | null;
      readonly contactId: string | null;
    },
  ): ResultadoDoChr {
    this.#metricas.contar(METRICA_RESOLUCOES, "barrado_pelo_consentimento");
    this.#registar?.({
      outcome: "chr_barrado_pelo_consentimento",
      ...(evento.waType === null ? {} : { wa_type: evento.waType }),
    });
    return {
      desfecho: "barrado_pelo_consentimento",
      contexto,
      decisao: null,
      saida: null,
      invocacao: null,
      motivo: null,
      ...resto,
    };
  }

  #entregue(
    evento: EventoDeEntrada,
    contexto: ChannelContext,
    resto: {
      readonly conversationId: string | null;
      readonly contactId: string | null;
    },
  ): ResultadoDoChr {
    this.#metricas.contar(METRICA_RESOLUCOES, "entregue_ao_dono");
    this.#registar?.({
      outcome: "chr_entregue_ao_dono",
      ...(evento.waType === null ? {} : { wa_type: evento.waType }),
    });
    return {
      desfecho: "entregue_ao_dono",
      contexto,
      decisao: null,
      saida: null,
      invocacao: null,
      motivo: null,
      ...resto,
    };
  }
}
