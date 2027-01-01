/**
 * O `HandoffProvider` sobre a base e o provedor (KAM-019).
 *
 * Junta a persistência com a conversa com o terceiro, e a sua contribuição
 * própria é a **ordem** — a mesma lição que o `outbound/adapter.ts` do KAM-015
 * escreveu:
 *
 * 1. **A linha antes do terceiro.** O `openHandoff` escreve em `handoffs`
 *    **antes** de criar a conversa no provedor. Ao contrário, uma falha entre
 *    a criação lá e a escrita aqui deixava uma conversa aberta no provedor sem
 *    nada do nosso lado a apontar-lhe — e a repetição criava outra. O
 *    `ON CONFLICT (handoff_id) DO NOTHING RETURNING` vazio é o que diz «já
 *    passou», e nesse caso **não há chamada ao provedor nenhuma** (critério 4).
 * 2. **O espelho é uma fila e não uma chamada.** O `mirrorMessage` enfileira
 *    com `jobId` derivado do `wamid`; a idempotência do critério 3 é a
 *    de-duplicação que a fila já faz, e a reconciliação que o §14 pede é o
 *    recuo dela. Chamar o provedor em linha fazia cada mensagem do cliente
 *    esperar por um terceiro.
 * 3. **O provedor em baixo degrada, não falha.** Se o `abrirConversa` levantar
 *    `ProvedorIndisponivelError`, a passagem fica `degraded` e a abertura vai
 *    para a fila: a linha existe, o painel vê o atraso, e o critério 9 é isso.
 *    Uma loja sem a conta ou sem os segredos do atendimento faz o mesmo (KAM-447), e o
 *    dono é avisado; só uma recusa do provedor cancela (KAM-378).
 * 4. **Uma passagem resolvida não se fecha aqui: pede-se a retoma.** É a emenda
 *    1.42 do dicionário (§3.32), e é a ordem outra vez — a pior possível, desta
 *    vez entre dois **serviços**. Até ela, o `receber` escrevia `resumed` antes
 *    de alguém poder chamar `/internal/resume`, e com isso o
 *    *compare-and-set* do AGR não casava linha nenhuma: o `Command(resume=…)`
 *    nunca corria e o `interrupt()` do `handoff_wait` ficava pendente para
 *    sempre (`docs/analises/ANALISE-35`, achado 1 — o caminho feliz, todas as
 *    vezes). Hoje este módulo **não escreve o `status`** nesse caminho: escreve
 *    o `resolver`, que é a única coluna que o AGR não pode escrever (ADR-010), e
 *    pede a retoma pela porta `retomar`.
 *
 * ## O `setBotMuted` levanta
 *
 * É a única das seis operações que este ticket não pode cumprir. Ver a nota do
 * `contrato.ts`: silenciar o bot é escrever `conversations.mode`, `kamba_app`
 * não tem esse privilégio, e as transições são do KAM-018.
 */

import { Logger } from "../logger/index.ts";
import type { ChannelContext } from "../chr/index.ts";
import { CofreInacessivelError, SecretAusenteError } from "../secrets/port.ts";
import {
  ESTADO_DE_RECUSA,
  avaliar,
  type MotivoDeRecusa,
  type Veredicto,
} from "./assinatura.ts";
import {
  AtendimentoPorConfigurarError,
  PROVEDORES,
  ProvedorIndisponivelError,
  SemPrivilegioError,
  type ArquivoDoProvedor,
  type ClienteDoProvedor,
  type DesfechoDoArquivo,
  type ProvisionadorDoProvedor,
  type ClienteSql,
  type ContaDeAtendimento,
  type EstadoDeHandoff,
  type HandoffAberto,
  type HandoffProvider,
  type HumanEvent,
  type LinhaDeHandoff,
  type MirrorMessage,
  type Outcome,
  type PedidoDeHandoff,
  type Provedor,
} from "./contrato.ts";
import { arquivarContaDoTenant } from "./arquivo.ts";
import { EVENTO_DO_PROVEDOR, EVENTOS_SEM_EFEITO, lerAcontecimento, type Corpo } from "./eventos.ts";
import { ESTADOS_QUE_FECHAM, concluido, estadoDe, outcomeDoProvedor } from "./estados.ts";
import {
  METRICA_HANDOFFS,
  METRICA_PENDENTES,
  METRICA_POR_CONFIGURAR,
  METRICA_RECUSAS,
  MetricasDoHnd,
} from "./metricas.ts";
import {
  SQL_ABRIR_HANDOFF,
  SQL_CONTA,
  SQL_EMITIR_POR_CONFIGURAR,
  SQL_FECHAR,
  SQL_GRAVAR_CONVERSA,
  SQL_GUARDAR_CONTA,
  SQL_HANDOFF_POR_ID,
  SQL_LARGAR_MENSAGEM,
  SQL_MARCAR_ABERTA,
  SQL_CANCELAR_FALHADA,
  SQL_MARCAR_DEGRADADA,
  SQL_REGISTAR_DEGRADADA,
  SQL_MARCAR_RESOLVER,
  SQL_MENSAGEM_DA_PASSAGEM,
  SQL_PASSAGEM_DA_CONVERSA,
  SQL_PASSAGEM_E_PEDIDO,
  SQL_THREAD_DA_PASSAGEM,
} from "./consultas.ts";
import { RetomaRecusadaError, threadDe, type DesfechoDaRetoma, type PedidoDeRetoma } from "./retoma.ts";

/**
 * A fila do espelho, por porta.
 *
 * `enfileirar` devolve `false` quando o `jobId` já estava na fila — é a
 * de-duplicação que torna o `mirrorMessage` idempotente por `wamid` sem tabela
 * nenhuma. O limite fica dito, e é o mesmo que o `chr/fila.ts` escreveu: um
 * *job* em `failed` **bloqueia** o mesmo `jobId` até sair, pelo que a janela de
 * `removeOnComplete` decide quanto tempo a de-duplicação dura.
 */
export interface FilaDoEspelho {
  /**
   * `atrasoMs`: o *job* só fica disponível depois disto (KAM-343, as repetições do aviso).
   * `tentativas`: no lugar das `TENTATIVAS` da fila (o pedido que o HND não recebeu).
   * `recuoFixoMs`: entre tentativas, no lugar do recuo exponencial (KAM-447).
   */
  enfileirar(
    jobId: string,
    carga: Readonly<Record<string, unknown>>,
    opcoes?: { readonly atrasoMs?: number; readonly tentativas?: number; readonly recuoFixoMs?: number },
  ): Promise<boolean>;
  /** Quantas mensagens estão à espera. Alimenta a `hnd_mirror_pendentes`. */
  pendentes(): Promise<number>;
}

/**
 * A abertura de uma passagem numa loja sem o atendimento configurado (KAM-447): de cinco em cinco
 * minutos, até às 23 h da passagem (`PRAZO_DA_PASSAGEM_MS`). O recuo exponencial das outras parava ao
 * fim de uma hora, e a configuração chega quando uma pessoa a põe. *Proposta*.
 */
export const RECUO_POR_CONFIGURAR_MS = 300_000;
export const TENTATIVAS_POR_CONFIGURAR = 276;

/**
 * O motivo de uma passagem que ninguém pediu (KAM-635): o cliente escreveu sem escolher depois do
 * tecto dos avisos, ou os avisos não lhe chegaram.
 */
export const MOTIVO_SEM_ESCOLHA = "sem_escolha_no_aviso";

/**
 * Os motivos de uma passagem que o grafo do AGR não pediu, e por isso não espera
 * (KAM-343): o «Falar com a loja» do `ConsentGate` (`modoPeloHnd`, na entrada). Uma
 * retoma não tinha `interrupt()` que acordar, e sem *checkpoint* o AGR recusa-a; o
 * `resolved` fecha-a aqui.
 */
export const MOTIVOS_SEM_GRAFO: readonly string[] = ["falar_com_a_loja", MOTIVO_SEM_ESCOLHA];

/** O que o espelho de uma mensagem fez (KAM-343, corte 1). */
export type DesfechoDoEspelho = "espelhada" | "sem_passagem" | "por_abrir";

/** O que o provedor precisa para funcionar. */
export interface Dependencias {
  readonly bd: ClienteSql;
  readonly provedor: ClienteDoProvedor;
  /**
   * O provisionamento, **separado** do cliente de execução.
   *
   * Duas portas e não uma porque o `../docs/tecnica/08` §3.6 exige que o
   * *token* da Platform API só exista no serviço de *provisioning*: um objecto
   * que atenda conversas não pode ter o poder de criar contas.
   */
  readonly provisionador: ProvisionadorDoProvedor;
  /**
   * O arquivo da conta no encerramento (KAM-233). **Opcional**, porque só o
   * processo do encerramento o monta: sem ele o `archiveAccount` levanta pelo
   * nome, como o `setBotMuted`, e nunca finge.
   */
  readonly arquivo?: ArquivoDoProvedor;
  readonly fila: FilaDoEspelho;
  /** A `SecretRef` do *token* do bot, por *tenant*. Nunca o *token*. */
  readonly refDoTokenDoBot: (tenantId: string) => string;
  /**
   * A `SecretRef` do *token* do utilizador da conta, por *tenant*.
   *
   * Duas referências porque são dois alcances: o do bot abre e fecha conversas,
   * o do utilizador cria *inboxes* e **contactos** — e o spike mediu que o do
   * bot responde 401 a criar um contacto, que é o que a conversa precisa.
   */
  readonly refDoTokenDoUtilizador: (tenantId: string) => string;
  /**
   * Guarda um segredo no cofre, pela sua referência.
   *
   * **Existe porque sem ele os dois *tokens* perdiam-se.** O provedor mostra o
   * `access_token` de um utilizador e de um bot **uma única vez**, no corpo da
   * criação; a primeira versão deste módulo não os capturava, pelo que nenhuma
   * operação posterior os podia usar. Esta porta é a que os leva ao cofre, e é
   * o único sítio deste ficheiro por onde um *token* em claro passa.
   */
  readonly guardarSegredo: (ref: string, segredo: string) => Promise<void>;
  /** O `secret` do bot de um *tenant*, para verificar os *callbacks*. */
  readonly segredoDoBot: (tenantId: string) => Promise<string>;
  /**
   * Lê os segredos da conta de um *tenant*, sem os devolver, antes de falar com o provedor (KAM-447).
   * Levanta o `SecretAusenteError` do cofre quando falta um, e o `CofreInacessivelError` quando ele não
   * responde. Os três, e não só os que abrem a conversa: sem o `secret` do bot, a resposta do colega é
   * recusada à entrada e o cliente nunca a recebe.
   */
  readonly conferirSegredos: (tenantId: string) => Promise<void>;
  /**
   * Pede ao AGR que retome o grafo. O `clienteDaRetoma` do `retoma.ts`.
   *
   * **Obrigatória, e isso é a decisão.** Uma porta por omissão que não fizesse
   * nada era exactamente o defeito que a emenda 1.42 corrige, com outro nome: o
   * `resolved` do provedor seguia o seu caminho, ninguém pedia a retoma, e o
   * `interrupt()` ficava pendente **sem um único sinal**. A alternativa é a do
   * `api_interna.py` do AGR com o `RetomaNaoImplementadaError` — levantar em vez
   * de devolver sucesso a fingir —, e aqui é mais barata ainda: o tipo obriga
   * quem monta o HND a dizer para onde é que a retoma vai.
   */
  readonly retomar: (pedido: PedidoDeRetoma) => Promise<DesfechoDaRetoma>;
  readonly log?: Logger;
  readonly metricas?: MetricasDoHnd;
  /** Qual provedor. Um hoje; a coluna existe pelo ADR-012. */
  readonly qual?: Provedor;
}

/** A classe do erro e o estado HTTP, se o tiver: sem a mensagem, que pode levar a chave do contacto. */
export function codigoDoErro(erro: unknown): string {
  if (!(erro instanceof Error)) return "desconhecido";
  const estado = (erro as { readonly estado?: unknown }).estado;
  return typeof estado === "number" ? `${erro.name}_${estado}` : erro.name;
}

/** A nota privada ao colega na conversa que se abriu tarde de mais (KAM-459). *Proposta*. */
export const NOTA_SEM_EFEITO =
  "O cliente já voltou a falar com o assistente, ou a conversa dele passou para outro pedido. Esta não espera por resposta: pode resolvê-la.";

/** O `HandoffProvider` sobre a base e o provedor de atendimento. */
export class Handoff implements HandoffProvider {
  readonly #bd: ClienteSql;
  readonly #provedor: ClienteDoProvedor;
  readonly #provisionador: ProvisionadorDoProvedor;
  readonly #arquivo: ArquivoDoProvedor | undefined;
  readonly #fila: FilaDoEspelho;
  readonly #refDoTokenDoBot: (tenantId: string) => string;
  readonly #refDoTokenDoUtilizador: (tenantId: string) => string;
  readonly #guardarSegredo: (ref: string, segredo: string) => Promise<void>;
  readonly #segredoDoBot: (tenantId: string) => Promise<string>;
  readonly #conferirSegredos: (tenantId: string) => Promise<void>;
  readonly #retomar: (pedido: PedidoDeRetoma) => Promise<DesfechoDaRetoma>;
  readonly #log: Logger | undefined;
  readonly #metricas: MetricasDoHnd;
  readonly #qual: Provedor;
  #handler: ((e: HumanEvent) => Promise<void>) | null = null;

  constructor(dependencias: Dependencias) {
    this.#bd = dependencias.bd;
    this.#provedor = dependencias.provedor;
    this.#provisionador = dependencias.provisionador;
    this.#arquivo = dependencias.arquivo;
    this.#fila = dependencias.fila;
    this.#refDoTokenDoBot = dependencias.refDoTokenDoBot;
    this.#refDoTokenDoUtilizador = dependencias.refDoTokenDoUtilizador;
    this.#guardarSegredo = dependencias.guardarSegredo;
    this.#segredoDoBot = dependencias.segredoDoBot;
    this.#conferirSegredos = dependencias.conferirSegredos;
    this.#retomar = dependencias.retomar;
    this.#log = dependencias.log;
    this.#metricas = dependencias.metricas ?? new MetricasDoHnd();
    this.#qual = dependencias.qual ?? PROVEDORES[0];
  }

  get metricas(): MetricasDoHnd {
    return this.#metricas;
  }

  /**
   * Cria (ou devolve) a conta de atendimento do *tenant*.
   *
   * **A idempotência é da chave `(tenant_id, provedor)`**, e é isso que faz do
   * critério 1 uma propriedade da base. O caminho rápido é uma leitura; só
   * quando não há linha é que se fala com o provedor.
   *
   * **A limitação fica dita, porque é real.** Duas chamadas **concorrentes**
   * para o mesmo *tenant* podem ambas passar a leitura e ambas criar conta no
   * provedor; a segunda perde o `ON CONFLICT` e devolve a linha da primeira, o
   * que deixa uma conta **órfã** no lado dele — um recurso que nenhuma
   * migração nossa pode desfazer, porque não é nosso. Não há aqui como evitá-lo
   * sem um *lock* que a assinatura não permite pedir: a linha precisa dos
   * identificadores que só a criação devolve, pelo que não se pode escrever
   * primeiro. O que se faz é **não o esconder**: conta-se e registra-se, para
   * que a órfã apareça antes de alguém a descobrir no painel do provedor. O
   * critério 1 fala de «chamado 2×», que é o caso sequencial, e esse não
   * duplica nada.
   */
  async ensureAccount(tenantId: string): Promise<ContaDeAtendimento> {
    const existente = await this.#conta(tenantId);
    if (existente !== null) return existente;

    const criada = await this.#provisionador.criarConta(tenantId);
    // **Os segredos vão para o cofre antes de a linha existir.** A ordem é
    // deliberada: se isto falhar, não há linha e a conta fica órfã no provedor
    // — que é mau, mas visível e já contado abaixo. Ao contrário, uma linha
    // cujas `SecretRef` não têm nada atrás fazia **todas** as operações
    // seguintes falharem sem dizer porquê, e a passagem seguinte degradava
    // para uma fila que nunca drenaria.
    const refDoBot = this.#refDoTokenDoBot(tenantId);
    const refDoUtilizador = this.#refDoTokenDoUtilizador(tenantId);
    await this.#guardarSegredo(refDoBot, criada.tokenDoBot);
    await this.#guardarSegredo(refDoUtilizador, criada.tokenDoUtilizador);
    // KAM-333: o `secret` com que o provedor assina os *callbacks*, que e ele que gera.
    await this.#guardarSegredo(`chatwoot_bot_secret/${tenantId}`, criada.segredoDoBot); // kamba:secrets-inventory dinamico chatwoot_bot_secret, uma instancia por tenant

    const linhas = await this.#bd.query<{ account_id: string }>(SQL_GUARDAR_CONTA, [
      tenantId,
      this.#qual,
      criada.conta.accountId,
      criada.conta.inboxId,
      criada.conta.botId,
      criada.conta.providerUserId,
      refDoBot,
      refDoUtilizador,
    ]);
    if (linhas.rows.length === 0) {
      // Outra chamada ganhou. A conta que acabámos de criar no provedor fica
      // **órfã** — ver a nota do método. Não se devolve a nossa: devolve-se a
      // que está na base, que é a única que o resto da plataforma vai usar.
      this.#log?.warn({ outcome: "conta_de_handoff_orfa", tenant_id: tenantId });
      const vencedora = await this.#conta(tenantId);
      if (vencedora === null) {
        throw new Error(
          "o INSERT da conta de handoff nao devolveu linha e a leitura seguinte " +
            "tambem nao: a chave (tenant_id, provedor) conflituou com uma linha " +
            "que a RLS nao deixa ver, o que significa contexto de tenant errado",
        );
      }
      return vencedora;
    }
    return criada.conta;
  }

  /**
   * A conta de um *tenant* com que se pode mesmo atender (KAM-447): existe, e os segredos dela estão no
   * cofre. O que falta é configuração por fazer, e não uma recusa do provedor: levanta
   * `AtendimentoPorConfigurarError`, e a passagem espera em vez de se cancelar. O cofre que não responde
   * é o provedor em baixo.
   */
  async #contaPronta(tenantId: string): Promise<ContaDeAtendimento> {
    try {
      const conta = await this.ensureAccount(tenantId);
      await this.#conferirSegredos(tenantId);
      return conta;
    } catch (erro) {
      if (erro instanceof CofreInacessivelError) throw new ProvedorIndisponivelError("o cofre nao responde");
      const falta =
        erro instanceof SemPrivilegioError ? "a conta" : erro instanceof SecretAusenteError ? "um segredo da conta" : null;
      if (falta === null) throw erro;
      this.#metricas.contar(METRICA_POR_CONFIGURAR);
      throw new AtendimentoPorConfigurarError(falta);
    }
  }

  /** Falta alguma coisa a esta loja para se atender? Uma dúvida (o cofre em baixo) não é uma falta. */
  async porConfigurar(tenantId: string): Promise<boolean> {
    if ((await this.#conta(tenantId)) === null) return true;
    return this.#conferirSegredos(tenantId).then(
      () => false,
      (erro: unknown) => erro instanceof SecretAusenteError,
    );
  }

  /**
   * Espelha uma mensagem no provedor. Idempotente por `wamid`.
   *
   * Enfileira e devolve; não chama o provedor. A fila é a idempotência (o
   * `jobId` **é** o `wamid`) e é a reconciliação do §14 — com o provedor em
   * baixo, as mensagens acumulam e o recuo volta a tentá-las. O `ctx` é o do
   * CHR e é o que traz o *tenant*: o espelho não recebe `tenant_id` solto,
   * porque o `tenant_id` nasce no CHR e nenhum passo seguinte o recebe de fora.
   */
  async mirrorMessage(ctx: ChannelContext, m: MirrorMessage): Promise<void> {
    const aceite = await this.#fila.enfileirar(this.#jobDoEspelho(m.wamid), {
      tenant_id: ctx.tenant_id,
      channel_id: ctx.channel_id,
      wamid: m.wamid,
      direccao: m.direccao,
      wa_type: m.waType,
      texto: m.texto,
      criado_em: m.criadoEm.toISOString(),
    });
    if (!aceite) {
      // Já estava na fila: a terceira chamada com o mesmo `wamid` não produz
      // mensagem nenhuma, que é o critério 3. Não é erro e não se registra como
      // tal — é o mecanismo a funcionar.
      return;
    }
    this.#metricas.medir(METRICA_PENDENTES, await this.#fila.pendentes());
  }

  /**
   * Espelha uma mensagem na conversa do provedor da passagem por concluir desta
   * conversa (KAM-343, corte 1). Quem chama é o consumidor da fila `hnd-espelho`.
   *
   * `por_abrir` quando a passagem ainda não tem conversa lá (degradada, à espera da
   * reabertura): o consumidor volta a tentar. `sem_passagem` quando não há nenhuma.
   */
  async espelharNaPassagem(
    tenantId: string,
    conversationId: string,
    m: MirrorMessage,
  ): Promise<DesfechoDoEspelho> {
    const passagens = await this.#bd.query<{ external_id: string | null }>(SQL_PASSAGEM_DA_CONVERSA, [
      tenantId,
      conversationId,
    ]);
    const passagem = passagens.rows[0];
    if (passagem === undefined) return "sem_passagem";
    if (!passagem.external_id) return "por_abrir";
    const conta = await this.#conta(tenantId);
    if (conta === null) return "por_abrir";
    await this.#provedor.espelhar(conta, passagem.external_id, m);
    return "espelhada";
  }

  /**
   * Reabre no provedor uma passagem que degradou (KAM-343, corte 3). Quem chama é o
   * consumidor da fila, com a carga do *job* `abertura:<handoff_id>`.
   *
   * Devolve a conversa lá fora, ou `null` quando a passagem já não está `degraded`
   * (o `resolved` ou o cancelamento chegaram antes). A passagem **fica** `degraded`:
   * ver o `SQL_GRAVAR_CONVERSA`. Com o provedor em baixo levanta
   * `ProvedorIndisponivelError`, e a fila volta a tentar.
   */
  async reabrir(
    tenantId: string,
    handoffId: string,
    chaveDoContacto: string,
    resumo: string,
  ): Promise<string | null> {
    const linha = await this.#porId(tenantId, handoffId);
    if (linha === null || linha.status !== "degraded") return null;
    if (linha.external_id) return linha.external_id;
    const conta = await this.#contaPronta(tenantId).catch(async (erro: unknown) => {
      // Também se chega aqui de uma passagem que degradou com o cofre ou o Chatwoot em baixo.
      if (erro instanceof AtendimentoPorConfigurarError) {
        erro.passouAOutroJob = await this.#esperarConfiguracao({
          tenantId, handoffId, conversationId: linha.conversation_id, chaveDoContacto, resumo,
        });
      }
      throw erro;
    });
    // O `abrirConversa` reencontra a conversa de uma tentativa anterior pelo atributo `handoffId`
    // (KAM-379): a nota que falhou a meio não dá segunda conversa.
    const externalId = await this.#provedor.abrirConversa({ conta, handoffId, chaveDoContacto, resumo, reencontrar: true });
    const gravada = await this.#bd.query(SQL_GRAVAR_CONVERSA, [tenantId, handoffId, externalId]);
    if (gravada.rows.length === 0) {
      // O mesmo *job* a correr duas vezes: a outra volta já gravou a conversa, e a passagem vale.
      const agora = await this.#porId(tenantId, handoffId);
      if (agora?.status === "degraded" && agora.external_id) return agora.external_id;
      // O cliente voltou ao assistente (KAM-459) ou o `resolved` chegou durante a abertura: nao ha
      // a quem passar. A conversa la fora fica sem linha nossa, e a nota diz porque ao colega.
      this.#log?.warn({ outcome: "handoff_reaberto_sem_efeito", tenant_id: tenantId });
      await this.notaDePassagemSemEfeito(tenantId, externalId);
      return null;
    }
    this.#log?.info({ outcome: "handoff_reaberto", tenant_id: tenantId });
    await this.#depoisDeAbrir(tenantId, handoffId);
    return externalId;
  }

  /**
   * Deixa a conversa pronta para o colega (KAM-333), pela fila e **fora** da abertura: o
   * pedido do AGR tem um tecto de 10 s, e as três chamadas da abertura já gastam o
   * orçamento dele (`ESPERA_POR_CHAMADA_MS`). Uma fila em baixo não desfaz a passagem:
   * fica o aviso, e a conversa abre-se à mão no separador «Pendentes».
   */
  async #depoisDeAbrir(tenantId: string, handoffId: string): Promise<void> {
    await this.#fila.enfileirar(`aberta:${handoffId}`, { tenant_id: tenantId, handoff_id: handoffId }).catch(() => {
      this.#log?.warn({ outcome: "abertura_ao_agente_nao_enfileirada", tenant_id: tenantId });
    });
  }

  /**
   * O *job* `aberta:<handoff_id>` (KAM-333): espelha a mensagem do cliente que pediu a
   * passagem e põe a conversa à vista dos agentes. Sem ela, o colega via só o resumo, que
   * de propósito não leva o texto do cliente (`_resumo` do AGR), e a conversa ficava em
   * «Pendentes». Repetir é seguro: o `source_id` é o `message_id`, e o `open` de uma
   * conversa aberta não muda nada.
   *
   * `false` quando já não há a quem passar (a passagem fechou, ou não tem conversa lá).
   */
  async prepararParaOAgente(tenantId: string, handoffId: string): Promise<boolean> {
    const linha = (
      await this.#bd.query<{ external_id: string; message_id: string | null; texto: string | null; criado_at: Date | null }>(
        SQL_PASSAGEM_E_PEDIDO,
        [tenantId, handoffId],
      )
    ).rows[0];
    if (linha === undefined) return false;
    const conta = await this.#conta(tenantId);
    if (conta === null) return false;
    if (linha.message_id !== null && linha.texto !== null) {
      await this.#provedor.espelhar(conta, linha.external_id, {
        wamid: linha.message_id,
        direccao: "entrada",
        waType: "text",
        texto: linha.texto,
        criadoEm: linha.criado_at ?? new Date(),
      });
    }
    await this.#provedor.abrirAosAgentes?.(conta, linha.external_id);
    return true;
  }

  /**
   * Fecha como `timeout` uma passagem que a volta do lote achou (KAM-343, critérios 5 e 6).
   * Com grafo à espera, pela retoma do AGR (o CAS dele); sem grafo (degradada, ou do «Falar
   * com a loja»), ou com a retoma recusada (404), aqui. Com o AGR em baixo levanta, e a fila
   * volta a tentar.
   *
   * Devolve a conversa e o estado **final** da passagem, lido depois: quem chama só avisa o
   * cliente com `timeout`. Uma repetição depois de a passagem fechar devolve `timeout` outra
   * vez, para o aviso que falhou voltar a sair (a chave dele é por passagem). `null` quando a
   * passagem não é deste tenant.
   */
  async expirar(
    tenantId: string,
    handoffId: string,
  ): Promise<{ readonly conversationId: string; readonly estado: string } | null> {
    const linha = await this.#porId(tenantId, handoffId);
    if (linha === null) return null;
    if (linha.status !== "waiting" && linha.status !== "degraded") {
      return { conversationId: linha.conversation_id, estado: linha.status };
    }
    const estado = estadoDe("timeout");
    if (linha.status === "waiting" && !MOTIVOS_SEM_GRAFO.includes(linha.motivo)) {
      const contacto = (
        await this.#bd.query<{ contact_id: string }>(SQL_THREAD_DA_PASSAGEM, [tenantId, handoffId])
      ).rows[0];
      if (contacto !== undefined) {
        try {
          const desfecho = await this.#retomar({ threadId: threadDe(tenantId, contacto.contact_id), handoffId, outcome: "timeout" });
          if (desfecho === "retomado") this.#metricas.contar(METRICA_HANDOFFS, estado);
        } catch (erro) {
          // O 404 do AGR: nenhum `interrupt()` à espera desta passagem. Fecha-se aqui.
          if (!(erro instanceof RetomaRecusadaError)) throw erro;
        }
      }
    }
    const fechada = await this.#bd.query(SQL_FECHAR, [handoffId, estado, ["waiting", "degraded"]]);
    if (fechada.rows.length > 0) this.#metricas.contar(METRICA_HANDOFFS, estado);
    this.#log?.info({ outcome: "handoff_expirado", tenant_id: tenantId });
    const depois = await this.#porId(tenantId, handoffId);
    return { conversationId: linha.conversation_id, estado: depois?.status ?? linha.status };
  }

  /** O texto que espera com a passagem degradada (KAM-476), ou `null` se ela não tem um próprio. */
  async mensagemGuardada(
    tenantId: string,
    handoffId: string,
  ): Promise<{ readonly mensagem: string; readonly eventId: string | null } | null> {
    const linha = (
      await this.#bd.query<{ mensagem: string | null; event_id: string | null }>(SQL_MENSAGEM_DA_PASSAGEM, [tenantId, handoffId])
    ).rows[0];
    return linha?.mensagem ? { mensagem: linha.mensagem, eventId: linha.event_id } : null;
  }

  /** O cliente já foi avisado: o texto não fica guardado à espera do fecho (KAM-476). */
  async largarMensagem(tenantId: string, handoffId: string): Promise<void> {
    await this.#bd.query(SQL_LARGAR_MENSAGEM, [tenantId, handoffId]);
  }

  /** Uma nota privada na conversa do provedor (KAM-343). `false` quando não há como. */
  async notaNaConversa(tenantId: string, externalId: string, texto: string): Promise<boolean> {
    const conta = await this.#conta(tenantId);
    if (conta === null || this.#provedor.nota === undefined) return false;
    await this.#provedor.nota(conta, externalId, texto);
    return true;
  }

  /**
   * Uma nota privada na conversa do colega que atende este cliente (KAM-475): o aviso que ele
   * ainda não recebeu. `espelhada` quando saiu; os outros dois são os do `espelharNaPassagem`.
   */
  async notaNaPassagem(tenantId: string, conversationId: string, texto: string): Promise<DesfechoDoEspelho> {
    const passagens = await this.#bd.query<{ external_id: string | null }>(SQL_PASSAGEM_DA_CONVERSA, [
      tenantId,
      conversationId,
    ]);
    const passagem = passagens.rows[0];
    if (passagem === undefined) return "sem_passagem";
    if (!passagem.external_id) return "por_abrir";
    return (await this.notaNaConversa(tenantId, passagem.external_id, texto)) ? "espelhada" : "por_abrir";
  }

  /**
   * A nota de uma conversa que se abriu no provedor já sem ninguém à espera (KAM-459).
   *
   * shortcut: uma nota que falha perde-se, com registo; não vale repetir a reabertura por ela.
   * Revê-se se o `nota_sem_efeito_perdida` aparecer nos registos.
   */
  async notaDePassagemSemEfeito(tenantId: string, externalId: string): Promise<void> {
    const saiu = await this.notaNaConversa(tenantId, externalId, NOTA_SEM_EFEITO).catch(() => false);
    if (!saiu) this.#log?.warn({ outcome: "nota_sem_efeito_perdida", tenant_id: tenantId });
  }

  /** O `jobId` do espelho. É o `wamid`, e é isso que de-duplica. */
  #jobDoEspelho(wamid: string): string {
    return `espelho:${wamid}`;
  }

  /**
   * Abre a passagem. Idempotente por `handoffId`.
   *
   * A ordem está na nota do módulo: linha primeiro, provedor depois. Cinco
   * chamadas concorrentes colidem na chave primária e só uma chega ao
   * `abrirConversa`.
   */
  async openHandoff(pedido: PedidoDeHandoff): Promise<HandoffAberto> {
    const nova = await this.#bd.query<{ handoff_id: string }>(SQL_ABRIR_HANDOFF, [
      pedido.handoffId,
      pedido.tenantId,
      pedido.conversationId,
      pedido.motivo,
    ]);
    if (nova.rows.length === 0) {
      // A passagem já existia: **sem chamada ao provedor**. Devolve o que está.
      const linha = await this.#porId(pedido.tenantId, pedido.handoffId);
      const estado = (linha?.status as EstadoDeHandoff | undefined) ?? "waiting";
      const porConfigurar = estado === "degraded" && !linha?.external_id && (await this.porConfigurar(pedido.tenantId));
      // A primeira volta pode ter morrido com a fila em baixo, antes de lá pôr a abertura.
      if (porConfigurar) await this.#esperarConfiguracao(pedido);
      return { externalId: linha?.external_id ?? "", repetido: true, estado, porConfigurar };
    }

    let externalId: string;
    try {
      // Dentro do `try` (KAM-378): uma conta que não se obtém deixava a linha `waiting` sem conversa.
      const conta = await this.#contaPronta(pedido.tenantId);
      externalId = await this.#provedor.abrirConversa({
        conta,
        handoffId: pedido.handoffId,
        chaveDoContacto: pedido.chaveDoContacto,
        resumo: pedido.resumo,
      });
    } catch (erro) {
      if (!(erro instanceof ProvedorIndisponivelError)) {
        // KAM-378: uma recusa que não é indisponibilidade (um 422, um 401, uma resposta sem a
        // forma esperada) não se resolve a repetir. Fecha-se a passagem, para que o pedido
        // seguinte do cliente abra outra em vez de cair numa `waiting` sem conversa; o erro
        // sobe na mesma, e o AGR degrada e pausa como antes.
        // O registo antes do UPDATE: uma base em falha não leva o motivo com ela.
        this.#log?.warn({ outcome: "handoff_falhou", tenant_id: pedido.tenantId, error_code: codigoDoErro(erro) });
        await this.#bd.query(SQL_CANCELAR_FALHADA, [pedido.tenantId, pedido.handoffId]).catch(() => {
          this.#log?.warn({ outcome: "handoff_falhado_sem_fecho", tenant_id: pedido.tenantId });
        });
        throw erro;
      }
      const porConfigurar = erro instanceof AtendimentoPorConfigurarError;
      await this.#bd.query(SQL_MARCAR_DEGRADADA, [
        pedido.tenantId,
        pedido.handoffId,
        pedido.eventId === undefined ? null : (pedido.mensagem ?? null),
        pedido.eventId ?? null,
      ]);
      if (porConfigurar) await this.#esperarConfiguracao(pedido);
      else await this.#fila.enfileirar(`abertura:${pedido.handoffId}`, this.#cargaDaAbertura(pedido));
      this.#metricas.contar(METRICA_HANDOFFS, "degraded");
      this.#log?.warn({ outcome: porConfigurar ? "handoff_por_configurar" : "handoff_degradado", tenant_id: pedido.tenantId });
      return { externalId: "", repetido: false, estado: "degraded", porConfigurar };
    }

    // **O resultado le-se, e a primeira versao descartava-o.** O
    // `SQL_MARCAR_ABERTA` tem `AND status = ANY($4)`: se a passagem saiu de
    // `waiting` entre a escrita da linha e a volta do `abrirConversa` — e a
    // janela e uma chamada HTTP a um terceiro, com 10 s de tecto —, o `UPDATE`
    // nao casa.
    //
    // **Quem a tira de `waiting` nesta janela mudou com a emenda 1.42**, e o
    // comentario dizia o antigo: era um `conversation_status_changed` com
    // `resolved` a cair no `#fechar` deste modulo, e hoje e o *compare-and-set*
    // do AGR, a quem o `receber` pede a retoma depois de recuperar a passagem
    // pelo `external_id` do *callback* (ver `#retomarAPassagem`). O ramo
    // continua alcancavel; o que mudou e por onde. Descartar as linhas
    // fazia tres coisas erradas de uma vez: dizia ao chamador que a passagem
    // estava `waiting` quando ela estava `resumed`, contava uma passagem
    // aberta que ja tinha fechado, e deixava a conversa criada no provedor
    // **sem nada a aponta-la**, sem um unico aviso.
    const marcada = await this.#bd.query<{ status: string }>(SQL_MARCAR_ABERTA, [
      pedido.tenantId,
      pedido.handoffId,
      externalId,
      ["waiting", "degraded"],
    ]);
    if (marcada.rows.length === 0) {
      // A passagem saiu de `waiting`/`degraded` enquanto o provedor respondia.
      // Devolve-se o `externalId` — ele existe e e o que correlaciona com a
      // conversa la fora — e o estado **verdadeiro**, lido da base.
      const linha = await this.#porId(pedido.tenantId, pedido.handoffId);
      this.#log?.warn({
        outcome: "handoff_aberto_fora_de_tempo",
        tenant_id: pedido.tenantId,
      });
      return {
        externalId,
        repetido: false,
        estado: (linha?.status as EstadoDeHandoff | undefined) ?? "waiting",
      };
    }
    this.#metricas.contar(METRICA_HANDOFFS, "waiting");
    this.#log?.info({ outcome: "handoff_aberto", tenant_id: pedido.tenantId });
    await this.#depoisDeAbrir(pedido.tenantId, pedido.handoffId);
    return { externalId, repetido: false, estado: "waiting" };
  }

  /**
   * O *job* `por_registar:<handoff_id>` (KAM-579): guarda, já `degraded`, a passagem que a base não deixou guardar, e
   * põe a abertura na fila. Repetir é seguro. `false` quando já não há o que registar.
   */
  async registarDegradada(pedido: PedidoDeHandoff, pedidoEm: Date): Promise<boolean> {
    const { rows } = await this.#bd.query(SQL_REGISTAR_DEGRADADA, [
      pedido.handoffId,
      pedido.tenantId,
      pedido.conversationId,
      pedido.motivo,
      pedidoEm,
    ]);
    if (rows.length === 0) return false;
    if (await this.#fila.enfileirar(`abertura:${pedido.handoffId}`, this.#cargaDaAbertura(pedido))) {
      this.#metricas.contar(METRICA_HANDOFFS, "degraded");
    }
    this.#log?.warn({ outcome: "handoff_registado_tarde", tenant_id: pedido.tenantId });
    return true;
  }

  #cargaDaAbertura(pedido: Omit<PedidoDeHandoff, "motivo" | "conversationId">): Readonly<Record<string, unknown>> {
    return {
      tenant_id: pedido.tenantId,
      handoff_id: pedido.handoffId,
      // A chave **opaca** e nunca o nosso `contact_id`. Ver a nota do
      // `PedidoDeHandoff`: a carga de uma fila e um sitio de onde um
      // identificador sai mais facilmente do que entrou.
      chave_do_contacto: pedido.chaveDoContacto,
      resumo: pedido.resumo,
    };
  }

  /**
   * Avisa o dono e deixa na fila a abertura que espera pela configuração (KAM-447). Pode repetir-se. O
   * aviso primeiro: só precisa da base, e a fila em baixo levanta. Uma falha dele não desfaz a passagem:
   * fica no registo, e a `hnd_por_configurar_total` continua a dizê-lo à operação. Devolve se o *job* é novo.
   */
  async #esperarConfiguracao(pedido: Omit<PedidoDeHandoff, "motivo">): Promise<boolean> {
    await this.#bd
      .query(SQL_EMITIR_POR_CONFIGURAR, [pedido.tenantId, pedido.conversationId])
      .catch((erro: unknown) => {
        this.#log?.warn({ outcome: "por_configurar_nao_dito", tenant_id: pedido.tenantId, error_code: codigoDoErro(erro) });
      });
    return this.#fila.enfileirar(`abertura:por_configurar:${pedido.handoffId}`, this.#cargaDaAbertura(pedido), {
      tentativas: TENTATIVAS_POR_CONFIGURAR,
      recuoFixoMs: RECUO_POR_CONFIGURAR_MS,
    });
  }

  /** **Levanta.** Ver a nota do módulo e a do `contrato.ts`. */
  async setBotMuted(_conversationId: string, _muted: boolean): Promise<void> {
    throw new SemPrivilegioError(
      "setBotMuted",
      "silenciar o bot e escrever `conversations.mode`, e `kamba_app` nao tem " +
        "`UPDATE (mode)` — a revisao `0009` recusou-o por escrito e as " +
        "transicoes de modo sao do KAM-018, que o criterio 8 nomeia",
    );
  }

  onHumanEvent(handler: (e: HumanEvent) => Promise<void>): void {
    this.#handler = handler;
  }

  /**
   * Recebe um *callback* do provedor: autentica, lê e entrega.
   *
   * É o ponto de entrada que o critério 5 descreve, e a ordem é a do custo: o
   * segredo decide-se sem tocar na base, a conta precisa de uma leitura. Um
   * pedido **sem** segredo é recusado antes de qualquer I/O, que é o que
   * impede o uso do *endpoint* como gerador de carga. Um pedido **com** segredo
   * errado custa uma ida ao cofre e um `SELECT`, e isso é inevitável: para
   * saber que está errado é preciso saber qual era o certo.
   */
  async receber(
    tenantId: string,
    segredoRecebido: string | null,
    corpo: Corpo,
  ): Promise<Veredicto> {
    // **Sem segredo recusa-se aqui, antes de qualquer I/O**, e isto e a
    // correccao de um defeito. A nota desta funcao dizia que «um pedido sem
    // segredo nunca chega a consultar nada» e era falso: ia ao cofre **e**
    // fazia um `SELECT` antes de avaliar, pelo que o *endpoint* era utilizavel
    // como amplificador — um pedido vazio custava-nos duas idas a servicos.
    // Agora e verdade, e ha teste a afirmar que nada foi consultado.
    if (segredoRecebido === null || segredoRecebido.length === 0) {
      return this.#recusar(tenantId, "sem_secret", {
        aceite: false,
        motivo: "sem_secret",
        estado: ESTADO_DE_RECUSA,
      });
    }
    const esperado = await this.#segredoDoBot(tenantId);
    const conta = await this.#conta(tenantId);
    const veredicto = avaliar(segredoRecebido, esperado, conta !== null);
    if (!veredicto.aceite) return this.#recusar(tenantId, veredicto.motivo, veredicto);

    const acontecimento = lerAcontecimento(corpo);
    const evento = typeof corpo["event"] === "string" ? corpo["event"] : null;
    if (acontecimento === null && evento !== null && Object.hasOwn(EVENTO_DO_PROVEDOR, evento)) {
      // KAM-343: um tipo que aceitamos sem nada para nos (o eco do espelho, a nota privada,
      // uma conversa sem a passagem). Nao e recusa: o espelho dava um 401 por mensagem.
      return { aceite: true };
    }
    if (acontecimento === null && evento !== null && EVENTOS_SEM_EFEITO.has(evento)) {
      // KAM-333, decisao do fundador de 2026-12-13: um tipo conhecido do provedor que nao
      // tratamos. Os de fora das duas listas continuam a ser recusados.
      return { aceite: true };
    }
    if (acontecimento === null) {
      return this.#recusar(tenantId, "tipo_desconhecido", {
        aceite: false,
        motivo: "tipo_desconhecido",
        estado: 401,
      });
    }

    if (acontecimento.acontecimento === "estado_mudou" && acontecimento.estado !== null) {
      const outcome = outcomeDoProvedor(acontecimento.estado);
      // **Aqui estava o `#fechar`, e era o defeito.** Ver o ponto 4 da nota do
      // módulo: escrever o `status` neste ponto fazia o *compare-and-set* do
      // AGR não casar, e o `Command(resume=…)` nunca corria. O que corre agora
      // é a retoma — e o `resolver` por dentro dela, porque o identificador do
      // agente é a única coluna que o outro lado não pode escrever (ADR-010).
      if (outcome !== null) await this.#retomarAPassagem(tenantId, acontecimento, outcome);
    }
    // **O handler corre depois da retoma, e a ordem é escolhida.** Ele é uma
    // notificação (quem o registra é o consumidor do KAM-025) e a retoma é a
    // transição de estado: com o handler primeiro, uma falha dele impedia a
    // transição de ser pedida — que é a forma mais recente do mesmo defeito.
    // A retoma a levantar faz este `receber` levantar, o *endpoint* responder
    // 5xx e o provedor reenviar o *callback*; na volta seguinte o `resolver`
    // reescreve-se (a passagem ainda está em `waiting`) e o CAS volta a ter
    // oportunidade. O que nunca acontece é uma retoma a mais: duas chegadas dão
    // **uma** retoma e um `repetido`, pelo CAS.
    if (this.#handler !== null) await this.#handler(acontecimento);
    return { aceite: true };
  }

  /**
   * O `resolved` do provedor: escreve o `resolver` e pede a retoma ao AGR.
   *
   * **A ordem das duas escritas é a única que funciona**, e o predicado de cada
   * uma diz porquê: o `SQL_MARCAR_RESOLVER` exige `status = 'waiting'`, e depois
   * de o CAS vencer a passagem já está em `resumed` — invertidas, o `resolver`
   * nunca era escrito no caminho feliz. É o espelho da ordem que o `retoma.py`
   * do AGR escolheu para o CAS e o `Command`, e pela mesma razão: há duas
   * escritas, não há transacção que as cubra, e só uma das ordens tem a
   * propriedade que se quer.
   *
   * **A passagem confere-se antes de qualquer escrita, e em três saídas e não
   * em duas.** O `handoff_id` chega do atributo de uma conversa **no provedor**,
   * isto é, de fora, pelo que a conversa da linha tem de ser confrontada com a
   * do *callback*; mas **a nossa linha pode legitimamente não ter conversa
   * gravada** — uma passagem `degraded` cuja conversa o provedor criou antes de
   * a nota privada falhar, ou a janela entre o `INSERT` e o `SQL_MARCAR_ABERTA`.
   * Tratar esse caso como «não é desta conversa» era deixar cair um *callback*
   * legítimo em silêncio, com o `interrupt()` pendente para sempre: o defeito
   * que esta emenda existe para matar, por outra porta. Medido pela revisão
   * adversarial deste trabalho; ver a nota do `SQL_THREAD_DA_PASSAGEM`.
   *
   * As três saídas, cada uma com o seu rasto — é a lição do
   * `handoff_fecho_sem_efeito`, e aplicá-la a meio (um zero para tudo) é o que
   * faz um caminho que ninguém investiga:
   *
   * 1. **não há linha**: o `handoff_id` não é deste *tenant*, ou a conversa que
   *    ele aponta não existe. Não se escreve nem se retoma nada;
   * 2. **a linha não tem `external_id`**: é nossa e ainda não sabíamos a
   *    conversa. Recupera-se com o `SQL_MARCAR_ABERTA` — a instrução que já
   *    existe para isto e cuja nota o diz («é também a que **recupera** uma
   *    passagem que ficou `degraded`») —, que grava a conversa do *callback* e
   *    põe a passagem em `waiting`, que é o estado de que o CAS do AGR pode
   *    partir. Só então se continua;
   * 3. **a linha tem outra conversa**: o atributo não é desta, e é a única que
   *    se recusa.
   */
  async #retomarAPassagem(
    tenantId: string,
    e: HumanEvent,
    outcome: Outcome,
  ): Promise<void> {
    const linhas = await this.#bd.query<{
      contact_id: string;
      external_id: string | null;
      status: string;
      motivo: string;
    }>(SQL_THREAD_DA_PASSAGEM, [tenantId, e.handoffId]);
    const linha = linhas.rows[0];
    if (linha === undefined) {
      this.#log?.warn({ outcome: "retoma_sem_passagem", tenant_id: tenantId });
      return;
    }
    if (linha.status === "degraded" || MOTIVOS_SEM_GRAFO.includes(linha.motivo)) {
      // KAM-343: o AGR nao espera por esta passagem (degradou sem `interrupt()`, ou
      // nasceu do «Falar com a loja»). A retoma falhava, o `receber` levantava, e o
      // `handoff_resolvido` nunca corria: a conversa ficava em `humano` para sempre.
      if (linha.external_id && linha.external_id !== e.externalId) {
        this.#log?.warn({ outcome: "retoma_de_outra_conversa", tenant_id: tenantId });
        return;
      }
      // Grava a conversa antes de fechar (o `handoff_resolvido` dos modos procura-a), e passa
      // por `waiting` para o `resolver` se escrever, como na passagem com grafo (ADR-010).
      await this.#bd.query(SQL_MARCAR_ABERTA, [tenantId, e.handoffId, e.externalId, ["waiting", "degraded"]]);
      if (e.resolver !== null) await this.#bd.query(SQL_MARCAR_RESOLVER, [tenantId, e.handoffId, e.resolver]);
      const estado = estadoDe(outcome);
      const fechada = await this.#bd.query<{ status: string }>(SQL_FECHAR, [e.handoffId, estado, ["waiting", "degraded"]]);
      if (fechada.rows.length > 0) this.#metricas.contar(METRICA_HANDOFFS, estado);
      this.#log?.info({ outcome: fechada.rows.length > 0 ? "handoff_fechado_sem_grafo" : "handoff_fecho_sem_efeito", tenant_id: tenantId });
      return;
    }
    if (!linha.external_id) {
      // **A conversa existe lá e nós não a tínhamos gravada.** A lista de
      // estados é a mesma que o `openHandoff` passa a esta instrução, e pela
      // mesma razão: recupera-se uma passagem que ainda não concluiu, nunca uma
      // concluída — essa devolve zero linhas e fica o rasto.
      const recuperada = await this.#bd.query<{ status: string }>(SQL_MARCAR_ABERTA, [
        tenantId,
        e.handoffId,
        e.externalId,
        ["waiting", "degraded"],
      ]);
      if (recuperada.rows.length === 0) {
        this.#log?.warn({ outcome: "retoma_sem_recuperacao", tenant_id: tenantId });
        return;
      }
      this.#log?.info({ outcome: "handoff_recuperado_pelo_callback", tenant_id: tenantId });
    } else if (linha.external_id !== e.externalId) {
      this.#log?.warn({ outcome: "retoma_de_outra_conversa", tenant_id: tenantId });
      return;
    }
    const contactId = linha.contact_id;

    if (e.resolver !== null) {
      const escrita = await this.#bd.query<{ handoff_id: string }>(SQL_MARCAR_RESOLVER, [
        tenantId,
        e.handoffId,
        e.resolver,
      ]);
      if (escrita.rows.length === 0) {
        // A passagem já saiu de `waiting`: é o *webhook* duplicado, e o
        // `resolver` de quem respondeu primeiro **fica**. Não é erro.
        this.#log?.info({ outcome: "resolver_sem_efeito", tenant_id: tenantId });
      }
    }

    const desfecho = await this.#retomar({
      threadId: threadDe(tenantId, contactId),
      handoffId: e.handoffId,
      outcome,
    });
    // **Conta-se só o que foi retomado**, e é a mesma propriedade que o fecho
    // tinha: dois *callbacks* duplicados somam **uma** passagem na métrica,
    // porque o segundo sai `repetido`. O que mudou é quem decide — era o
    // predicado do nosso `UPDATE`, é o CAS do AGR.
    if (desfecho === "retomado") this.#metricas.contar(METRICA_HANDOFFS, estadoDe(outcome));
  }

  #recusar(tenantId: string, motivo: MotivoDeRecusa, veredicto: Veredicto): Veredicto {
    this.#metricas.contar(METRICA_RECUSAS, motivo);
    // O `outcome` leva o motivo, que e o que a *allowlist* do registo aceita —
    // nao ha campo `motivo` nela, e esta certa em nao ter: o motivo **e** o
    // desfecho. Nunca o corpo do *callback*, nunca o segredo.
    this.#log?.warn({ outcome: `callback_recusado_${motivo}`, tenant_id: tenantId });
    return veredicto;
  }

  /**
   * Fecha uma passagem **`degraded`**. Repetido é *no-op* **pela base**.
   *
   * O `WHERE status = ANY($3)` é a monotonia no predicado: o segundo `UPDATE`
   * não casa e devolve zero linhas. O *tenant* vem do contexto da sessão porque
   * a assinatura do §11.1 não o tem — ver a nota do `SQL_FECHAR`.
   *
   * **O que esta porta deixou de poder fazer, e é a emenda 1.42:** fechar uma
   * passagem em `waiting`. O `ESTADOS_QUE_FECHAM` passou a `["degraded"]`,
   * porque sair de `waiting` é do AGR por `/internal/resume` — toda a saída,
   * nos três desfechos, porque os três retomam o grafo. Um `close` sobre uma
   * passagem em `waiting` devolve zero linhas e **deixa rasto**, com o registo
   * a dizer onde é que essa transição vive agora.
   *
   * **E o terceiro argumento saiu.** Havia um `#fechar(id, outcome, resolver)`
   * privado, para o `receber` lhe poder passar o identificador do agente sem
   * mudar a costura do §11.1; o `receber` já não fecha nada, e o `resolver` tem
   * instrução própria. Um argumento que só recebe `null` é uma costura a fingir
   * que serve dois chamadores quando tem um.
   *
   * **Zero linhas não é silêncio.** A primeira versão fazia `return` sem contar
   * nem registar nada, e nesse caminho cabiam coisas muito diferentes: o fecho
   * duplicado, benigno, e um fecho que não casou por outra razão — que deixava
   * a passagem no painel do SLA como atrasada e respondia 200 ao provedor, que
   * pára de reenviar.
   */
  async close(handoffId: string, outcome: Outcome): Promise<void> {
    const estado = estadoDe(outcome);
    const linhas = await this.#bd.query<{ status: string }>(SQL_FECHAR, [
      handoffId,
      estado,
      [...ESTADOS_QUE_FECHAM],
    ]);
    if (linhas.rows.length === 0) {
      this.#log?.info({ outcome: "handoff_fecho_sem_efeito" });
      return;
    }
    this.#metricas.contar(METRICA_HANDOFFS, estado);
  }

  /** Ver `HandoffProvider.archiveAccount` e `arquivo.ts`. */
  async archiveAccount(tenantId: string): Promise<DesfechoDoArquivo | "sem_conta"> {
    if (this.#arquivo === undefined) {
      throw new SemPrivilegioError("archiveAccount", "o HND foi montado sem o arquivo da Platform API");
    }
    return arquivarContaDoTenant({ bd: this.#bd, arquivo: this.#arquivo, tenantId, provedor: this.#qual });
  }

  /** `true` quando a passagem já está concluída. */
  async concluida(tenantId: string, handoffId: string): Promise<boolean> {
    const linha = await this.#porId(tenantId, handoffId);
    return linha !== null && concluido(linha.status);
  }

  async #conta(tenantId: string): Promise<ContaDeAtendimento | null> {
    const linhas = await this.#bd.query<{
      account_id: string;
      inbox_id: string;
      bot_id: string;
      provider_user_id: string;
    }>(SQL_CONTA, [tenantId, this.#qual]);
    const linha = linhas.rows[0];
    return linha === undefined
      ? null
      : {
          accountId: Number(linha.account_id),
          inboxId: Number(linha.inbox_id),
          botId: Number(linha.bot_id),
          providerUserId: Number(linha.provider_user_id),
        };
  }

  async #porId(tenantId: string, handoffId: string): Promise<LinhaDeHandoff | null> {
    const linhas = await this.#bd.query<LinhaDeHandoff>(SQL_HANDOFF_POR_ID, [
      tenantId,
      handoffId,
    ]);
    return linhas.rows[0] ?? null;
  }
}
