/**
 * O processo do anfitrião do HND (KAM-333): serve o `criarAppDoHnd` do KAM-329.
 *
 * O `hnd.ts` tem as três rotas; aqui monta-se o que elas precisam e que não
 * existia em processo nenhum — o `Handoff` com o cliente do Chatwoot, os
 * *tokens* do cofre, a fila do espelho, a retoma no AGR e a máquina de modos.
 *
 * - **Sem o *token* da Platform API.** O `docs/tecnica/08` §3.6 põe-no só no
 *   provisionamento: a conta do tenant cria-se antes (`python -m k3s_staging
 *   atendimento`), e o `ensureAccount` daqui só a lê. Um tenant sem conta
 *   ou sem os segredos dela fica com a passagem `degraded` (KAM-447): a fila
 *   volta a tentar, o cliente e o dono são avisados, e nenhuma conta nasce daqui.
 * - **Uma ligação por pedido** (critério 9): um *pool*, e cada pedido monta o
 *   seu `Handoff` e a sua máquina sobre a ligação que tirou. Uma ligação só
 *   punha os pedidos em fila atrás de uma chamada ao Chatwoot.
 * - **O tecto de cada chamada ao Chatwoot cabe no do AGR** (critério 9): o
 *   `abrirConversa` faz três chamadas, e três vezes `ESPERA_POR_CHAMADA_MS`
 *   tem de ficar abaixo do `TIMEOUT_DO_HND_S` do AGR (10 s,
 *   `services/agr/src/kamba_agr/handoff/servico.py`). Com o tecto de omissão
 *   do cliente (10 s cada) o AGR degradava enquanto o anfitrião punha a
 *   conversa em `humano`.
 * - **A mensagem «humano a caminho» sai daqui** (critério 5, decisão do
 *   fundador de 2026-12-10, opção A): depois de o provedor aceitar a passagem e
 *   a máquina pôr a conversa em `humano`, pelo `Saida`, com `doBot: false` e a
 *   chave da passagem. O AGR já não a envia: saía como bot numa conversa em
 *   `humano`, e o `PreSendGuard` (§10.2) calava-a. Numa passagem degradada não sai.
 */

import { createHash } from "node:crypto";

import { serve } from "@hono/node-server";
import { ESPERA_PELA_CONVERSA_MS, LIMITES_DO_HND, eLimiteDeEspera, healthz, vigiarConjunto } from "@kamba/core-ts";
import {
  AtendimentoPorConfigurarError,
  ClienteDoChatwoot,
  type ClienteSql,
  Handoff,
  type HandoffAberto,
  METRICAS_DO_HND,
  METRICA_PERDIDAS,
  type MetricasDoHnd,
  SemPrivilegioError,
  type HumanEvent,
  type NotaDoOperador,
  ProvedorIndisponivelError,
  RESPOSTAS_AO_OPERADOR,
  TENTATIVAS,
  MOTIVO_SEM_ESCOLHA,
  TENTATIVAS_DA_PASSAGEM,
  type TratarDoEspelho,
  clienteDaConferencia,
  clienteDaDecisao,
  clienteDaRetoma,
  lerComando,
  marcaDoRascunho,
  notaDoRascunho,
  threadDe,
  codigoDoErro,
  criarConsumidorDoEspelho,
  criarFilaDoEspelho,
  responderAoCliente,
} from "@kamba/core-ts/hnd";
import {
  AVISOS_ESGOTADOS_ANTES_DO_HUMANO,
  FINALIDADE_DO_AVISO,
  PREFIXO_DO_AVISO,
  REPETICOES_DO_AVISO_MS,
  SQL_AVISOS_ESGOTADOS,
  SQL_MENSAGEM_DISPENSADA,
  SQL_PAROU_DESDE,
  SQL_PAROU_NA_PASSAGEM,
  SQL_REPETICAO_DISPENSADA,
  SQL_TEXTO_VIGENTE,
  TITULOS_DOS_BOTOES,
  type BotaoDoAviso,
} from "@kamba/core-ts/consentimento";
import { type Logger, instalar } from "@kamba/core-ts/logger";
import {
  PASSAGEM_DISPENSADA,
  PASSAGEM_SUBSTITUIDA,
  METRICAS_DOS_MODOS,
  MaquinaDeModos,
  type PedidoDaPassagem,
  SQL_REGISTAR_ACTIVIDADE_HUMANA,
  chaveDoContactoNoProvedor,
  passagemPelaMaquina,
  SQL_ESCRITO_NA_PASSAGEM,
} from "@kamba/core-ts/modos";
import { type ClienteDeIdentidade, EnvKeyProvider, Identidade } from "@kamba/core-ts/identity";
import { REF_DA_KEK } from "@kamba/core-ts/onboarding";
import { METRICAS_DA_SAIDA } from "@kamba/core-ts/outbound";
import {
  CanalSemCredencialError,
  type EnviarResposta,
  clienteDaGraphPorCanal,
  destinatarioPelaIdentidade,
  envioPeloSaida,
} from "@kamba/core-ts/resposta";
import { EnvSecretProvider, Secrets, cofreDoAtendimento, cofreDosTokensDoWaba, isAmbiente } from "@kamba/core-ts/secrets";
import { baseDaGraphNoAmbiente } from "./graph_de_dev.ts";
import { comTenant } from "@kamba/core-ts/tenant_guard";
import pg from "pg";

import { Hono } from "hono";

import { criarAppDoHnd, type MontagemDoHnd, porqueFalhou } from "./hnd.ts";
import { SERVICE, VERSION } from "./meta.ts";
import { TEXTOS_DA_LOJA_PARADA, lojaParada } from "./loja_parada.ts";
import { BOTOES_POR_CONFIGURAR, TEXTOS_POR_CONFIGURAR } from "./por_configurar.ts";

export const PORTA_POR_OMISSAO = 3026;

/**
 * O tecto de cada chamada ao Chatwoot. *Proposta*: três chamadas e a espera pela ligação
 * (8,7 s + 1 s) ficam abaixo dos 10 s do AGR. Com 2,5 s, o primeiro `POST /contacts` de um
 * contacto (2,13 s no servidor do Chatwoot, medido em *staging* a 2026-12-11, KAM-333) caía no
 * tecto e a passagem degradava.
 */
export const ESPERA_POR_CHAMADA_MS = 2_900;

/** Ligações do *pool*. *Proposta*: duas réplicas de 192 MiB, e a base tem tecto por papel. */
export const LIGACOES = 8;

/**
 * As ligações que ficam abertas sem trabalho (KAM-579). *Proposta*. O *pool* fecha-as ao fim de 10 s paradas, e com
 * pouco movimento quase cada pedido abria uma nova: num nó carregado isso passa do segundo que se espera por ela.
 */
export const LIGACOES_PRONTAS = 2;

/** O tecto de espera por uma ligação livre do *pool*. *Proposta*: cede 1 s às chamadas ao Chatwoot (KAM-333). */
export const ESPERA_POR_LIGACAO_MS = 1_000;

/**
 * O tecto de espera por uma ligação `kamba_identity`. *Proposta*. Só o envio a usa, já fora do tecto
 * do AGR, e abre-a quase sempre de novo: com 1 s, um nó lento deixou um cliente sem mensagem (KAM-487).
 */
export const ESPERA_PELA_IDENTIDADE_MS = 3_000;

/** Quanto a paragem espera pelas mensagens a meio, dentro dos 30 s que o Kubernetes dá. *Proposta*. */
const ESPERA_NA_PARAGEM_MS = 8_000;

const SEGREDO_DA_API = "agr_internal_token";
/** A da entrada, so para o `POST /internal/handoff` (decisao «3A», KAM-333). */
const SEGREDO_DA_ENTRADA = "hnd_internal_token";

/** O texto «humano a caminho», o que o AGR enviava (`MSG_HUMANO_A_CAMINHO`). */
export const MSG_HUMANO_A_CAMINHO = "Vou passar a conversa a um colega da loja. Ele responde-lhe aqui.";

/** O canal da conversa: o `Pedido` do `Saida` precisa dos dois. */
export const SQL_CANAL_DA_CONVERSA = `
  SELECT c.channel_id, tc.phone_number_id, c.contact_id
    FROM platform.conversations c
    JOIN platform.tenant_channels tc
      ON tc.tenant_id = c.tenant_id AND tc.id = c.channel_id
   WHERE c.tenant_id = $1 AND c.id = $2`;

/** O aviso de uma passagem degradada: o texto do AGR (`MSG_DEGRADADO`, `vendedor/textos.py`). */
export const MSG_DEGRADADO =
  "Não consigo passar a conversa a um colega agora. A loja responde-lhe aqui assim que puder.";

/** KAM-607. O mesmo aviso, a quem pode estar em perigo: diz para onde ligar já (`MSG_PERIGO_SEM_COLEGA` do AGR). */
export const MSG_PERIGO_SEM_COLEGA =
  "Se você ou alguém ao pé de si corre perigo, ligue já para o 111. Não consigo passar a conversa a um colega agora, e não sei quando será possível.";

/**
 * KAM-607. Sai antes de se falar com o Chatwoot: a 31/12, em *staging*, com ele lento, quem estava em perigo só leu para
 * onde ligar 99 s depois de a conversa parar.
 */
export const LIGUE_PARA_O_111 = "Se você ou alguém ao pé de si corre perigo, ligue já para o 111.";
/** O que o AGR junta a seguir (`MSG_PERIGO`), e o que fica quando o 111 já saiu. */
const JA_COM_O_111 = [`${LIGUE_PARA_O_111} Vou também passar`, "Vou passar"] as const;

/**
 * Os botões do aviso da degradação (KAM-333, decisão 2A): o cliente tem por onde sair da
 * pausa. São os do aviso de consentimento, e o gate trata-os como lá: «Continuar» volta ao
 * assistente, «Falar com a loja» pede outra vez um colega.
 */
export const BOTOES_DA_DEGRADACAO: readonly BotaoDoAviso[] = ["continuar", "falar_com_a_loja"];

/**
 * O aviso da pausa por abuso (KAM-343, critério 4). *Proposta*: não promete um colega, porque
 * ninguém foi chamado; o cliente que volta a escrever recebe o aviso da pausa e o «Continuar».
 */
export const MSG_PAUSADA_POR_ABUSO =
  "Vou fazer uma pausa nesta conversa. Quando quiser continuar, é só escrever-me.";

/** As alternativas ao fim das 24 h: o texto do AGR (`MSG_ALTERNATIVAS`, `vendedor/textos.py`). */
export const MSG_ALTERNATIVAS =
  "Ainda não houve resposta de um colega. Pode ligar para a loja, escrever um e-mail, ou passar por lá; ou escrever-me outra vez por aqui.";

/**
 * **Os textos aprovados pelo fundador** (KAM-353, decisões D2 e D3 de 2026-12-15), registados
 * em `canon/textos-ao-cliente.yaml`. O `MSG_PAUSADA_POR_ABUSO` e o `MSG_ALTERNATIVAS` dizem «é
 * só escrever-me» e «escrever-me outra vez por aqui», e quem escreve em `pausada` recebe o
 * aviso de pausa e não o assistente (P3, P10). Os aprovados dizem o que acontece, com as
 * palavras da confirmação do «PARAR» v2. Saem com `KAMBA_TEXTOS_DA_PAUSA=ligada`
 * (`textosDaPausa`), ligada no compose de `staging`; desligada, que é a omissão no código e em
 * `prod` até à medição em `staging`, saem os de antes. Não são constantes `MSG_*` porque o
 * *hook* da E8 (`padroes_e8.py`) recusa uma nova.
 */
export const TEXTOS_APROVADOS = {
  pausaPorAbuso:
    "Vou fazer uma pausa nesta conversa. Se voltar a escrever-me, pode escolher continuar com o assistente ou falar com uma pessoa da loja.",
  alternativas:
    "Ainda não houve resposta de um colega. Pode ligar para a loja, escrever um e-mail, ou passar por lá. Se voltar a escrever-me por aqui, pode escolher continuar com o assistente ou falar com uma pessoa da loja.",
};

/** A variável que troca os dois textos da pausa pelos aprovados (KAM-353). Só `ligada` a liga. */
export const VARIAVEL_DOS_TEXTOS_DA_PAUSA = "KAMBA_TEXTOS_DA_PAUSA";

/** Os textos da pausa por abuso e das alternativas: os de antes, ou os aprovados com a flag. */
export function textosDaPausa(ambiente: Readonly<Record<string, string | undefined>> = process.env): {
  readonly abuso: string;
  readonly alternativas: string;
} {
  return (ambiente[VARIAVEL_DOS_TEXTOS_DA_PAUSA] ?? "").trim() === "ligada"
    ? { abuso: TEXTOS_APROVADOS.pausaPorAbuso, alternativas: TEXTOS_APROVADOS.alternativas }
    : { abuso: MSG_PAUSADA_POR_ABUSO, alternativas: MSG_ALTERNATIVAS };
}

/**
 * A conversa em `humano` que ninguém chegou a receber volta ao assistente (KAM-343, decisão 6A
 * do fundador de 2026-12-14). `(a confirmar por parecer)`.
 */
export const MSG_SEM_PASSAGEM =
  "Não conseguimos passar a sua conversa a uma pessoa da loja. O assistente volta a responder-lhe aqui; se ainda quiser falar com a loja, peça outra vez.";

/**
 * O assistente falhou de vez e o cliente fica a saber (KAM-343, decisão 6A do fundador de
 * 2026-12-14). `(a confirmar por parecer)`.
 */
export const MSG_ASSISTENTE_FALHOU =
  "Desculpe, não consegui responder à sua mensagem por uma falha técnica. Volte a escrever-me daqui a pouco; a loja também lhe pode responder aqui.";

/** O fim do atendimento com o colega (KAM-343, decisão 1A do fundador de 2026-12-13). */
export const MSG_FIM_DO_ATENDIMENTO =
  "O seu atendimento com o colega terminou. Se precisar de mais alguma coisa, é só escrever.";

/**
 * Envia ao cliente de uma conversa um texto do HND, com `doBot: false`: em `pausada` ou em
 * `humano` o guarda calava o do bot. Devolve `true` quando saiu.
 */
export async function avisoAoCliente(...pedido: Parameters<typeof enviarAviso>): Promise<boolean> {
  return (await enviarAviso(...pedido))?.ok === true;
}

/** O mesmo, com o resultado do `Saida`, ou `null` sem conversa. */
async function enviarAviso(
  alvo: { readonly tenantId: string; readonly conversationId: string },
  texto: string,
  chave: string,
  bd: ClienteSql,
  enviar: EnviarResposta,
  botoes: readonly BotaoDoAviso[] = [],
): Promise<Awaited<ReturnType<EnviarResposta>> | null> {
  const pedido = await pedidoDoAviso(alvo, texto, chave, bd, botoes);
  return pedido === null ? null : enviar(pedido);
}

/** Cada texto que convida o cliente a escrever, e o que sai com o assistente parado (KAM-605). */
export const NA_LOJA_PARADA: Readonly<Record<string, string>> = {
  [MSG_FIM_DO_ATENDIMENTO]: TEXTOS_DA_LOJA_PARADA.fim,
  [MSG_ALTERNATIVAS]: TEXTOS_DA_LOJA_PARADA.alternativas,
  [TEXTOS_APROVADOS.alternativas]: TEXTOS_DA_LOJA_PARADA.alternativas,
  [MSG_SEM_PASSAGEM]: TEXTOS_DA_LOJA_PARADA.semPassagem,
  [MSG_ASSISTENTE_FALHOU]: TEXTOS_DA_LOJA_PARADA.falhou,
  [MSG_PAUSADA_POR_ABUSO]: TEXTOS_DA_LOJA_PARADA.abuso,
  [TEXTOS_APROVADOS.pausaPorAbuso]: TEXTOS_DA_LOJA_PARADA.abuso,
  [TEXTOS_POR_CONFIGURAR.aoCliente]: TEXTOS_DA_LOJA_PARADA.porConfigurar,
};

/** O pedido ao `Saida` de um aviso do HND, ou `null` sem conversa. */
async function pedidoDoAviso(
  alvo: { readonly tenantId: string; readonly conversationId: string },
  texto: string,
  chave: string,
  bd: ClienteSql,
  botoes: readonly BotaoDoAviso[],
): Promise<Parameters<EnviarResposta>[0] | null> {
  const { rows } = await bd.query<{ channel_id: string; phone_number_id: string; contact_id: string }>(
    SQL_CANAL_DA_CONVERSA,
    [alvo.tenantId, alvo.conversationId],
  );
  const canal = rows[0];
  if (canal === undefined) return null;
  if (await lojaParada(bd, alvo.tenantId)) [texto, botoes] = [NA_LOJA_PARADA[texto] ?? texto, []];
  return {
    tenantId: alvo.tenantId,
    channelId: canal.channel_id,
    contactId: canal.contact_id,
    conversationId: alvo.conversationId,
    phoneNumberId: canal.phone_number_id,
    idempotencyKey: chave,
    corpo:
      botoes.length === 0
        ? { tipo: "texto", texto }
        : { tipo: "botoes", texto, botoes: botoes.map((id) => ({ id, titulo: TITULOS_DOS_BOTOES[id] })) },
    doBot: false,
  };
}

const chaveDaDegradacao = (conversationId: string, instante: number): string => `hnd:degradado:${conversationId}:${instante}`;

/** O aviso de uma passagem degradada, e o de uma loja sem o atendimento configurado (KAM-447). */
function textoDaDegradacao(porConfigurar: boolean, perigo = false): { readonly texto: string; readonly botoes: readonly BotaoDoAviso[] } {
  if (perigo) return { texto: MSG_PERIGO_SEM_COLEGA, botoes: BOTOES_DA_DEGRADACAO };
  return porConfigurar
    ? { texto: TEXTOS_POR_CONFIGURAR.aoCliente, botoes: BOTOES_POR_CONFIGURAR }
    : { texto: MSG_DEGRADADO, botoes: BOTOES_DA_DEGRADACAO };
}

/**
 * Envia o aviso de passagem degradada a uma conversa que a pausa do AGR acabou de pôr em
 * `pausada` (KAM-333). `doBot: false`, como o «humano a caminho»: em `pausada` o guarda
 * calava o do bot. Devolve `true` quando saiu.
 *
 * A chave leva o instante: só a pausa que mudou o modo chama isto, e uma repetição do
 * pedido não muda nada; duas degradações da mesma conversa, horas depois, são dois avisos.
 */
export async function avisoDaDegradacao(
  alvo: { readonly tenantId: string; readonly conversationId: string },
  bd: ClienteSql,
  enviar: EnviarResposta,
  agora: () => number = Date.now,
  porConfigurar = false,
  perigo = false,
): Promise<boolean> {
  const { texto, botoes } = textoDaDegradacao(porConfigurar, perigo);
  return avisoAoCliente(alvo, texto, chaveDaDegradacao(alvo.conversationId, agora()), bd, enviar, botoes);
}

/**
 * A passagem de uma resposta do agente, com o que o envio dela precisa (KAM-343, corte 2), e
 * se o cliente disse «PARAR» depois de ela abrir (`parou`, achado 1 da revisão da fase 4a):
 * a resposta do colega já não lhe vai, até a volta do lote fechar a passagem.
 */
export const SQL_DESTINO_DA_PASSAGEM = `
  SELECT h.conversation_id, h.external_id, c.contact_id, c.channel_id, tc.phone_number_id,
         EXISTS (
           SELECT 1
             FROM platform.consent_event e
            WHERE e.tenant_id = h.tenant_id
              AND e.contact_id = c.contact_id
              AND e.purpose = 'marketing'
              AND NOT e.accepted
              AND e.registado_em >= h.opened_at
         ) AS parou
    FROM platform.handoffs h
    JOIN platform.conversations c
      ON c.tenant_id = h.tenant_id AND c.id = h.conversation_id
    JOIN platform.tenant_channels tc
      ON tc.tenant_id = c.tenant_id AND tc.id = c.channel_id
   WHERE h.tenant_id = $1 AND h.handoff_id = $2`;

/** A passagem de uma reabertura e o modo da conversa dela (KAM-343, corte 3). */
export const SQL_CONVERSA_DA_REABERTURA = `
  SELECT h.conversation_id, h.external_id, c.contact_id, c.mode, ${PASSAGEM_SUBSTITUIDA} AS substituida, ${PASSAGEM_DISPENSADA} AS dispensada,
         h.opened_at < now() - make_interval(secs => ${(2 * ESPERA_PELA_CONVERSA_MS) / 1_000}) AS sem_pausa
    FROM platform.handoffs h
    JOIN platform.conversations c
      ON c.tenant_id = h.tenant_id AND c.id = h.conversation_id
   WHERE h.tenant_id = $1 AND h.handoff_id = $2 AND h.status = 'degraded'`;

/** A nota privada ao agente quando o cliente disse «PARAR» (KAM-343, fase 4). *Proposta*. */
export const NOTA_DO_PARAR =
  "O cliente pediu para parar de receber mensagens. A sua resposta não lhe foi enviada, e esta passagem vai fechar.";

/** A nota privada ao agente quando a janela de 24 h fechou (KAM-343). *Proposta*. */
export function notaDaJanelaFechada(template: string): string {
  return `A sua resposta não chegou ao cliente: a janela de 24 h do WhatsApp fechou. Para retomar a conversa é preciso um template (proposto: «${template}»).`;
}

/** A nota privada ao agente quando a passagem só abriu depois de a janela fechar (KAM-476). *Proposta*. */
export const NOTA_DO_CLIENTE_POR_AVISAR =
  "O cliente não foi avisado de que a conversa passou para si: a janela de 24 h do WhatsApp fechou. Só lhe pode responder quando ele voltar a escrever, ou com um template.";

/** A nota privada ao agente que responde numa passagem que a retenção já apagou (KAM-564). *Proposta*. */
export const NOTA_DA_PASSAGEM_APAGADA =
  "A sua resposta não chegou ao cliente: este atendimento acabou há mais de 90 dias e já não está ligado ao WhatsApp. Se ele voltar a pedir uma pessoa, abre-se uma conversa nova.";

/**
 * A resposta do agente no Chatwoot ao cliente (KAM-343, corte 2): o `onHumanEvent` do
 * `Handoff`. Só a passagem cuja conversa no provedor é a do *callback*; com a janela
 * fechada, a nota privada ao agente.
 */
export async function respostaDoAgente(
  tenantId: string,
  e: HumanEvent,
  bd: ClienteSql,
  handoff: Pick<Handoff, "notaNaConversa">,
  enviar: EnviarResposta,
  log?: Logger,
): Promise<void> {
  if (e.acontecimento !== "mensagem_de_agente") return;
  const { rows } = await bd.query<{
    conversation_id: string;
    external_id: string | null;
    contact_id: string;
    channel_id: string;
    phone_number_id: string;
    parou?: boolean;
  }>(SQL_DESTINO_DA_PASSAGEM, [tenantId, e.handoffId]);
  const d = rows[0];
  if (d === undefined || d.external_id !== e.externalId) {
    log?.warn({ outcome: "resposta_sem_passagem", tenant_id: tenantId });
    // KAM-564: a passagem antiga já saiu da base e a conversa ainda está no Chatwoot. O colega tem de o saber.
    if (d === undefined) await handoff.notaNaConversa(tenantId, e.externalId, NOTA_DA_PASSAGEM_APAGADA);
    return;
  }
  if (d.parou === true) {
    // Quem disse «PARAR» não recebe mais nada desta passagem; o colega sabe porquê.
    log?.info({ outcome: "resposta_depois_do_parar", tenant_id: tenantId });
    await handoff.notaNaConversa(tenantId, e.externalId, NOTA_DO_PARAR);
    return;
  }
  // KAM-343: o colega respondeu, e e actividade humana. Sem isto, a volta das 24 h pausava
  // uma conversa atendida e dizia ao cliente que ninguem tinha respondido.
  await bd.query(SQL_REGISTAR_ACTIVIDADE_HUMANA, [tenantId, d.conversation_id, new Date()]);
  await responderAoCliente(
    e,
    {
      tenantId,
      channelId: d.channel_id,
      contactId: d.contact_id,
      conversationId: d.conversation_id,
      phoneNumberId: d.phone_number_id,
    },
    { enviar },
    async (aviso) => {
      await handoff.notaNaConversa(tenantId, e.externalId, notaDaJanelaFechada(aviso.templateProposto));
    },
    log,
  );
}

/** O que a mensagem da passagem precisa de saber da passagem aceite. */
export interface PassagemAceite {
  readonly tenantId: string;
  readonly contactId: string;
  readonly conversationId: string;
  readonly handoffId: string;
  /** O texto que o AGR compôs; sem ele, o `MSG_HUMANO_A_CAMINHO`. */
  readonly mensagem?: string;
}

/** A chave do «humano a caminho»: uma por passagem. */
const chaveDaPassagem = (handoffId: string): string => `hnd:${handoffId}:msg`;

/**
 * Envia «humano a caminho» de uma passagem aceite. Devolve `true` quando saiu.
 *
 * A chave é a da passagem (`hnd:<handoff_id>:msg`): uma repetição do pedido do
 * AGR sobre a mesma passagem dá a mesma chave, e o `Saida` não envia duas vezes.
 */
export async function mensagemDaPassagem(
  p: PassagemAceite,
  bd: ClienteSql,
  enviar: EnviarResposta,
): Promise<boolean> {
  const { rows } = await bd.query<{ channel_id: string; phone_number_id: string }>(SQL_CANAL_DA_CONVERSA, [
    p.tenantId,
    p.conversationId,
  ]);
  const canal = rows[0];
  if (canal === undefined) return false;
  const r = await enviar({
    tenantId: p.tenantId,
    channelId: canal.channel_id,
    contactId: p.contactId,
    conversationId: p.conversationId,
    phoneNumberId: canal.phone_number_id,
    idempotencyKey: chaveDaPassagem(p.handoffId),
    corpo: { tipo: "texto", texto: p.mensagem ?? MSG_HUMANO_A_CAMINHO },
    // Não é o bot: a conversa já está em `humano`, e o guarda calava-a (§10.2).
    doBot: false,
  });
  return r.ok;
}

/** Uma mensagem do HND que o cliente tem de receber (KAM-487): o que a repetição precisa de saber. */
interface MensagemDevida {
  readonly tenantId: string;
  readonly conversationId: string;
  readonly texto: string;
  /** A mesma em todas as tentativas: é ela que impede a mensagem de sair duas vezes. */
  readonly chave: string;
  readonly botoes?: readonly BotaoDoAviso[];
  /** A passagem que a mensagem anuncia: fechada, a mensagem já não é verdade. */
  readonly handoffId?: string;
}

/** As recusas que não são perda por vigiar: duas já têm alerta, e nas outras duas a regra é não enviar. */
const RECUSAS_JA_VISTAS: readonly string[] = ["WINDOW_CLOSED", "SEND_FAILED", "STATE_REFUSED", "GUARD_REFUSED"];

/** A linha já existia e a Meta não chegou a responder: não se sabe se saiu. */
const semProva = (r: Awaited<ReturnType<EnviarResposta>> | null): boolean => r !== null && r.ok && r.repetido && r.wamid === null;

/** Conta a mensagem que acabou sem sair (KAM-488). `null`: nem houve pedido, por falta do canal da conversa. */
function contarSeNaoSaiu(r: Awaited<ReturnType<EnviarResposta>> | null): void {
  if (r === null || (!r.ok && !RECUSAS_JA_VISTAS.includes(r.motivo))) METRICAS_DO_HND.contar(METRICA_PERDIDAS, "recusada");
}

/**
 * A primeira tentativa de uma mensagem que ninguém mais dá ao cliente (KAM-487). Em `humano` e em
 * `pausada` a resposta do assistente é calada pelo modo, e um erro aqui (um segundo à espera de
 * ligação, num Pod acabado de nascer) deixava o cliente sem nada (I1, I3). Se levantar, fica o *job*
 * `mensagem/<chave>` na `hnd-espelho`, que tenta logo e depois com recuo; com a fila em baixo, tenta
 * outra vez aqui. Nunca levanta: quem chama já mudou o modo.
 *
 * Só o que **levanta** se repete: uma recusa do `Saida` (a janela fechada, a Meta) já ficou na linha
 * dele, e a mesma chave não a envia outra vez. Um canal sem credencial também não se repete.
 */
async function entregar(
  m: MensagemDevida,
  nome: string,
  p: Pick<Portas, "fila" | "log"> & { readonly enviar: EnviarResposta },
  mandar: (enviar: EnviarResposta) => Promise<boolean>,
): Promise<void> {
  const desde = new Date().toISOString();
  const tentar = async (segunda = false): Promise<boolean> => {
    let r: Awaited<ReturnType<EnviarResposta>> | null = null;
    try {
      const saiu = await mandar(async (pedido) => (r = await p.enviar(pedido)));
      if (!saiu) {
        contarSeNaoSaiu(r);
        p.log?.warn({ outcome: `${nome}_nao_saiu`, tenant_id: m.tenantId });
      } else if (segunda && semProva(r)) {
        METRICAS_DO_HND.contar(METRICA_PERDIDAS, "por_confirmar");
        p.log?.warn({ outcome: "mensagem_repetida_por_confirmar", tenant_id: m.tenantId });
      }
      return true;
    } catch (erro) {
      p.log?.warn({ outcome: `${nome}_falhou`, tenant_id: m.tenantId, error_code: porqueFalhou(erro) });
      if (!(erro instanceof CanalSemCredencialError)) return false;
      METRICAS_DO_HND.contar(METRICA_PERDIDAS, "sem_credencial");
      return true;
    }
  };
  if (await tentar()) return;
  try {
    const nova = await p.fila.enfileirar(`mensagem:${m.chave}`, {
      tenant_id: m.tenantId,
      conversation_id: m.conversationId,
      texto: m.texto,
      chave: m.chave,
      botoes: m.botoes ?? [],
      handoff_id: m.handoffId ?? null,
      desde,
    });
    // Um *job* acabado com o mesmo id fica retido, e engole este.
    if (!nova) p.log?.warn({ outcome: "mensagem_ja_na_fila", tenant_id: m.tenantId });
  } catch (erro) {
    p.log?.warn({ outcome: "mensagem_sem_fila", tenant_id: m.tenantId, error_code: codigoDoErro(erro) });
    if (await tentar(true)) return;
    // shortcut: se o Redis guardou o job e só a resposta se perdeu, esta conta uma mensagem que a fila ainda pode dar; rever se der falsos alertas.
    METRICAS_DO_HND.contar(METRICA_PERDIDAS, "esgotada");
    p.log?.error({ outcome: "mensagem_esgotada", tenant_id: m.tenantId });
  }
}

/** O que cada tentativa falhada da fila deixa no registo; a última de uma mensagem é um erro, e conta (KAM-488). */
export function aoFalharNaFila(log: Pick<Logger, "warn" | "error">) {
  return (jobId: string, tentativas: number, erro: Error, tenantId?: string): void => {
    const tipo = jobId.split("/")[0] ?? "";
    const deQuem = tenantId === undefined ? {} : { tenant_id: tenantId };
    log.warn({ outcome: "espelho_tentativa_falhou", error_code: `${tipo}:${porqueFalhou(erro)}`, ...deQuem });
    // O processo que morre duas vezes a meio do mesmo *job* esgota-o à primeira tentativa: o BullMQ dá-o por `UnrecoverableError`.
    const morto = erro.name === "UnrecoverableError";
    // KAM-579: sem linha na base, mais ninguém dá por ela.
    if (tipo === "por_registar" && (morto || tentativas >= TENTATIVAS_DA_PASSAGEM)) log.error({ outcome: "passagem_perdida", ...deQuem });
    if (tipo !== "mensagem" || (tentativas < TENTATIVAS && !morto)) return;
    METRICAS_DO_HND.contar(METRICA_PERDIDAS, "esgotada");
    log.error({ outcome: "mensagem_esgotada", ...deQuem });
  };
}

/** As métricas do HND deste processo: a instância do `core-ts`, para não haver uma segunda que ninguém serve. */
export { METRICAS_DO_HND };

/** A sonda e as métricas, sem argumentos (o condutor do gate 6 levanta-a assim). */
export function criarApp(): Hono {
  const app = new Hono();
  app.get("/healthz", (c) => c.json(healthz(SERVICE, VERSION)));
  app.get("/metrics", (c) =>
    c.text(`${METRICAS_DO_HND.exposicao()}${METRICAS_DOS_MODOS.exposicao()}${METRICAS_DA_SAIDA.exposicao()}`, 200, {
      "content-type": "text/plain; version=0.0.4; charset=utf-8",
    }),
  );
  return app;
}

function exigir(nome: string): string {
  const valor = process.env[nome]?.trim();
  if (!valor) throw new Error(`a variavel de ambiente ${nome} nao esta definida (ou esta vazia)`);
  return valor;
}

/** O que cada pedido monta sobre a sua ligação. */
export interface Portas {
  readonly cofre: Pick<Secrets, "get">;
  readonly chatwoot: string;
  readonly agr: string;
  /** O `/hnd/callback/<tenant>` deste processo, como o Chatwoot o chama. */
  readonly saida: (tenantId: string) => string;
  readonly fila: ReturnType<typeof criarFilaDoEspelho>;
  readonly metricas: MetricasDoHnd;
  /** O envio pelo `Saida`. Sem ele (dev sem a KEK) a mensagem da passagem não sai. */
  readonly enviar?: EnviarResposta;
  /** Pergunta ao AGR se o texto de uma passagem recuperada ainda é verdade (KAM-476). Sem ela sai o genérico. */
  readonly conferir?: ReturnType<typeof clienteDaConferencia>;
  readonly log?: Logger;
}

/** O `Handoff`, a máquina e a passagem de um tenant, sobre uma ligação. */
export function montar(ligacao: pg.ClientBase, tenantId: string, p: Portas) {
  const segredoDoBot = (t: string) => p.cofre.get(`chatwoot_bot_secret/${t}`); // kamba:secrets-inventory dinamico chatwoot_bot_secret, uma instancia por conta, pedida pelo tenant_id (a forma do REF_SEGREDO_DO_BOT do AGR)
  const bd: ClienteSql = {
    // Cada instrução na sua transacção com o contexto: o `openHandoff` escreve a
    // linha antes de chamar o Chatwoot e não pode ficar presa a um `ROLLBACK`
    // (a nota do `passagemPelaMaquina`).
    query: async <T,>(texto: string, valores?: readonly unknown[]) =>
      comTenant(ligacao, tenantId, async () => {
        const r = await ligacao.query(texto, valores === undefined ? [] : [...valores]);
        return { rows: r.rows as readonly T[] };
      }),
  };
  const chatwoot = new ClienteDoChatwoot({
    base: p.chatwoot,
    esperaMaximaMs: ESPERA_POR_CHAMADA_MS,
    urlDeSaida: p.saida(tenantId),
    tokenDoBot: () => p.cofre.get(`chatwoot_bot_token/${tenantId}`), // kamba:secrets-inventory dinamico chatwoot_bot_token, uma instancia por conta, pelo tenant_id do pedido
    tokenDoUtilizador: () => p.cofre.get(`chatwoot_user_token/${tenantId}`), // kamba:secrets-inventory dinamico chatwoot_user_token, uma instancia por conta, pelo tenant_id do pedido
  });
  const handoff = new Handoff({
    bd,
    provedor: chatwoot,
    provisionador: {
      criarConta: () => {
        throw new SemPrivilegioError(
          "criarConta",
          "o token da Platform API vive so no provisionamento (08 §3.6); a conta cria-se com " +
            "`python -m k3s_staging atendimento`",
        );
      },
    },
    fila: p.fila,
    refDoTokenDoBot: (t) => `chatwoot_bot_token/${t}`,
    refDoTokenDoUtilizador: (t) => `chatwoot_user_token/${t}`,
    guardarSegredo: () => {
      throw new SemPrivilegioError("guardarSegredo", "este processo so le o cofre");
    },
    segredoDoBot,
    // KAM-447: sem o `secret` do bot, a resposta do colega era recusada à entrada (`receber`).
    conferirSegredos: async (tenantId) => {
      await p.cofre.get(`chatwoot_bot_token/${tenantId}`); // kamba:secrets-inventory dinamico chatwoot_bot_token, uma instancia por conta, pelo tenant_id do pedido
      await p.cofre.get(`chatwoot_user_token/${tenantId}`); // kamba:secrets-inventory dinamico chatwoot_user_token, uma instancia por conta, pelo tenant_id do pedido
      await segredoDoBot(tenantId);
    },
    retomar: clienteDaRetoma({ agr: p.agr, credencial: () => p.cofre.get(SEGREDO_DA_API), segredoDoBot }), // kamba:secrets-inventory dinamico a constante SEGREDO_DA_API deste ficheiro e a dona do nome; alcanca agr_internal_token
    metricas: p.metricas,
    ...(p.log === undefined ? {} : { log: p.log }),
  });
  const enviar = p.enviar;
  if (enviar !== undefined) {
    handoff.onHumanEvent((e) => respostaDoAgente(tenantId, e, bd, handoff, enviar, p.log));
  }
  const maquina = new MaquinaDeModos({
    comTenant: (t, trabalho) => comTenant(ligacao, t, () => trabalho(ligacao)),
    esperaPelaConversaMs: ESPERA_PELA_CONVERSA_MS,
    metricas: METRICAS_DOS_MODOS,
    ...(p.log === undefined ? {} : { log: p.log }),
  });
  // KAM-343, decisão 1A: o `resolved` que devolve a conversa ao bot diz-lho, uma vez por passagem.
  const aoVoltarAoBot =
    enviar === undefined
      ? undefined
      : async (alvo: { readonly tenantId: string; readonly conversationId: string; readonly handoffId: string }) => {
          const { tenantId: t, conversationId } = alvo;
          const m = { tenantId: t, conversationId, texto: MSG_FIM_DO_ATENDIMENTO, chave: `hnd:${alvo.handoffId}:fim` };
          await entregar(m, "aviso_do_fim", { ...p, enviar }, (mandar) => avisoAoCliente(alvo, m.texto, m.chave, bd, mandar));
        };
  return {
    passagem: passagemPelaMaquina({
      bd: ligacao,
      handoff,
      maquina,
      ...(aoVoltarAoBot === undefined ? {} : { aoVoltarAoBot }),
      aoNaoResolver: async ({ tenantId: t, handoffId, externalId }) => {
        await p.fila.enfileirar(`modo:resolvido:${handoffId}`, { tenant_id: t, handoff_id: handoffId, external_id: externalId });
      },
    }),
    maquina,
    bd,
    handoff,
    chatwoot,
  };
}

/** O contacto de uma conversa do tenant: o `thread_id` do rascunho sai dele (KAM-377). */
export const SQL_CONTACTO_DA_CONVERSA = `
  SELECT contact_id FROM platform.conversations WHERE tenant_id = $1 AND id = $2`;

/**
 * Os rascunhos `pendente` de um *thread*, do mais recente (KAM-377). O comando age sobre o mais
 * recente cuja nota o operador **viu nesta conversa** (ver `decidirRascunho`). Com dois pendentes
 * (a mensagem nova do cliente antes da decisão, `docs/concierge.md` §7) o outro fica para o prazo.
 */
export const SQL_RASCUNHOS_PENDENTES = `
  SELECT draft_id FROM platform.draft_decisions
   WHERE tenant_id = $1 AND thread_id = $2 AND decisao IS NULL
   ORDER BY criado_at DESC LIMIT 10`;

/**
 * A tranca da publicação de um rascunho por conversa (KAM-377, revisão adversarial): o AGR desiste
 * aos 10 s e repete, e a repetição em paralelo com a primeira não achava a conversa e abria outra.
 * De sessão e não de transacção, porque cada instrução do `bd` corre na sua; larga-se no fim, ou
 * com a ligação destruída numa falha.
 */
export const SQL_TRANCAR_RASCUNHO = `SELECT pg_advisory_lock(hashtextextended($1, 0))`;
export const SQL_DESTRANCAR_RASCUNHO = `SELECT pg_advisory_unlock(hashtextextended($1, 0))`;

/** A montagem do `criarAppDoHnd`: cada chamada tira uma ligação do *pool* e devolve-a. */
export function montagem(
  pool: { connect(): Promise<Pick<pg.PoolClient, "release"> & pg.ClientBase> },
  p: Portas,
): MontagemDoHnd & {
  readonly espelho: TratarDoEspelho;
  /** Espera pelas mensagens a meio, até `tectoMs`: antes de fechar a fila e as ligações. */
  readonly acabar: (tectoMs: number) => Promise<void>;
} {
  async function com<T>(tenantId: string, f: (m: ReturnType<typeof montar>) => Promise<T>): Promise<T> {
    const ligacao = await pool.connect();
    try {
      const r = await f(montar(ligacao, tenantId, p));
      ligacao.release();
      return r;
    } catch (erro) {
      // Uma ligação que falhou pode ter ficado a meio de uma transacção: destrói-se.
      ligacao.release(erro instanceof Error ? erro : true);
      throw erro;
    }
  }
  /** O que corre depois de responder: a paragem do processo espera por ele (KAM-487). */
  const emCurso = new Set<Promise<void>>();
  function seguir(trabalho: Promise<void>): Promise<void> {
    const seguido = trabalho.finally(() => emCurso.delete(seguido));
    emCurso.add(seguido);
    return seguido;
  }
  /**
   * O pedido que a base não deixou guardar (KAM-579). Quem pediu a passagem não a repete: o AGR degrada, pausa a
   * conversa e promete a loja ao cliente. Sem linha e sem *job*, ninguém da loja sabia dele. Fica na fila, e quem
   * pediu ouve o que ouve de uma passagem degradada. Com a fila também em baixo, o erro sobe.
   *
   * Qualquer erro serve: uma recusa do Chatwoot já fechou a linha, e o *job* não encontra o que registar.
   *
   * shortcut: o texto próprio da passagem perde-se, porque não pode ir na carga da fila (KAM-476), e quando ela abrir
   * sai o genérico; revê-se se `passagem_por_registar` aparecer em produção em passagens pedidas por um evento.
   *
   * Não se repete aqui: as três chamadas ao Chatwoot já enchem os 10 s do AGR, e uma passagem que abre depois de ele
   * desistir fica à espera de uma retoma que não vem.
   */
  async function guardarNaFila(pedido: PedidoDaPassagem, pedidoEm: string, erro: unknown): Promise<HandoffAberto> {
    const { tenantId, contactId, conversationId, handoffId, motivo, resumo } = pedido;
    p.log?.warn({ outcome: "passagem_por_registar", tenant_id: tenantId, error_code: porqueFalhou(erro) });
    await p.fila
      .enfileirar(
        `por_registar:${handoffId}`,
        { tenant_id: tenantId, contact_id: contactId, conversation_id: conversationId, handoff_id: handoffId, motivo, resumo, pedido_em: pedidoEm },
        { tentativas: TENTATIVAS_DA_PASSAGEM },
      )
      .catch(() => {
        p.log?.error({ outcome: "passagem_perdida", tenant_id: tenantId });
        throw erro;
      });
    return { externalId: "", repetido: false, estado: "degraded" };
  }
  /**
   * O `handoff_pedido` e a mensagem da passagem, **depois** de responder ao AGR (KAM-333,
   * critério 9). O AGR chama de dentro do turno, com o *advisory lock* da conversa na mão,
   * e o `handoff_pedido` toma o mesmo lock: esperar por ele aqui era um impasse que só o
   * tecto de 10 s do AGR desfazia, e o AGR dava a passagem por `degraded` (medido em
   * staging a 2026-12-11). Fora do pedido, o `transitar` espera pelo fim do turno e
   * entra a seguir. Até lá a conversa é do humano na mesma: o AGR lê uma passagem em
   * `waiting` como dele (`consultas.py`).
   *
   * Se não conseguir, a mudança do modo fica na fila (`modo/<handoff_id>`, KAM-466).
   *
   * shortcut: um processo que caia entre a resposta e o `transitar` deixa a passagem aberta
   * com a conversa em `bot`, até a volta das passagens órfãs a fechar aos 15 min; revê-se
   * pondo o *job* `modo/<handoff_id>` na fila antes de responder.
   */
  function depoisDeAberta(pedido: PedidoDaPassagem, aberto: HandoffAberto, jaDito?: Promise<boolean>): Promise<void> {
    return seguir(mudarEDizer(pedido, aberto, jaDito));
  }
  /**
   * O 111 a quem pode estar em perigo, sem esperar pela passagem nem pela tranca do turno (KAM-607). `true` quando saiu;
   * se não, fica na fila, e a mensagem da passagem di-lo na mesma. A chave é a da passagem: uma repetição não o repete.
   */
  async function dizerParaOndeLigar({ tenantId, conversationId, handoffId }: PedidoDaPassagem, enviar: EnviarResposta): Promise<boolean> {
    let saiu = false;
    const devida = { tenantId, conversationId, texto: LIGUE_PARA_O_111, chave: `hnd:${handoffId}:111` };
    await entregar(devida, "aviso_do_111", { ...p, enviar }, async (mandar) => {
      saiu = await com(tenantId, (m) => avisoAoCliente(devida, devida.texto, devida.chave, m.bd, mandar));
      return saiu;
    });
    return saiu;
  }
  async function mudarEDizer(pedido: PedidoDaPassagem, aberto: HandoffAberto, jaDito?: Promise<boolean>) {
    // Duas tentativas: a primeira pode falhar so por esperar por uma ligacao livre (2 s).
    // Repetir e seguro, porque `humano + handoff_pedido` nao tem efeito. Esgotado o prazo da tranca nao se
    // repete aqui: o cliente ja esperou por ele, e a mensagem vem a seguir.
    let mudou = false;
    for (let tentativa = 1; tentativa <= 2; tentativa += 1) {
      try {
        await com(pedido.tenantId, (m) => m.passagem.transitar(pedido, aberto));
        mudou = true;
        break;
      } catch (erro) {
        p.log?.warn({
          outcome: "modo_da_passagem_falhou",
          tenant_id: pedido.tenantId,
          error_code: porqueFalhou(erro),
        });
        if (eLimiteDeEspera(erro)) break;
      }
    }
    const { tenantId, conversationId, handoffId } = pedido;
    if (!mudou) {
      await p.fila
        .enfileirar(`modo:${handoffId}`, { tenant_id: tenantId, conversation_id: conversationId, handoff_id: handoffId })
        .catch(() => p.log?.error({ outcome: "modo_da_passagem_sem_fila", tenant_id: tenantId }));
    }
    const enviar = p.enviar;
    if (enviar === undefined) return;
    let mensagem = pedido.mensagem ?? MSG_HUMANO_A_CAMINHO;
    if (await jaDito) mensagem = mensagem.replace(...JA_COM_O_111);
    const devida = { tenantId, conversationId, handoffId, texto: mensagem, chave: chaveDaPassagem(handoffId) };
    await entregar(devida, "mensagem_da_passagem", { ...p, enviar }, (mandar) =>
      com(tenantId, (m) => mensagemDaPassagem({ ...pedido, mensagem }, m.bd, mandar)),
    );
  }
  return {
    acabar: async (tectoMs) => {
      await Promise.race([Promise.allSettled([...emCurso]), new Promise((r) => setTimeout(r, tectoMs).unref())]);
    },
    credencial: () => p.cofre.get(SEGREDO_DA_API), // kamba:secrets-inventory dinamico a constante SEGREDO_DA_API deste ficheiro e a dona do nome; alcanca agr_internal_token
    credencialDaEntrada: () => p.cofre.get(SEGREDO_DA_ENTRADA), // kamba:secrets-inventory dinamico a constante SEGREDO_DA_ENTRADA deste ficheiro e a dona do nome; alcanca hnd_internal_token
    segredoDoBot: (t) => p.cofre.get(`chatwoot_bot_secret/${t}`), // kamba:secrets-inventory dinamico chatwoot_bot_secret, uma instancia por tenant
    passagem: {
      abrir: async (pedido) => {
        const pedidoEm = new Date().toISOString();
        const jaDito = pedido.motivo === "perigo" && p.enviar !== undefined ? dizerParaOndeLigar(pedido, p.enviar) : undefined;
        if (jaDito !== undefined) void seguir(jaDito.then(() => undefined));
        const aberto = await com(pedido.tenantId, (m) => m.passagem.abrirNoProvedor(pedido)).catch((erro: unknown) =>
          guardarNaFila(pedido, pedidoEm, erro),
        );
        if (aberto.estado === "waiting") void depoisDeAberta(pedido, aberto, jaDito);
        // O modo muda depois da resposta: ver `depoisDeAberta`. O AGR só lê o `aberto`.
        return { aberto, modo: null };
      },
      receber: (tenantId, segredo, corpo) => com(tenantId, (m) => m.passagem.receber(tenantId, segredo, corpo)),
    },
    maquina: { disparar: (alvo, gatilho) => com(alvo.tenantId, (m) => m.maquina.disparar(alvo, gatilho)) },
    espelho: (jobId, carga) =>
      tratarDoEspelho(jobId, carga, com, p, async (pedido) => {
        // A passagem que o HND não recebeu (critério 10) e a do tecto dos avisos falhados
        // (decisão 6A): abre-a como o `POST /internal/handoff`.
        const aberto = await com(pedido.tenantId, (m) => m.passagem.abrirNoProvedor(pedido));
        if (aberto.estado === "waiting" && aberto.externalId !== "") await depoisDeAberta(pedido, aberto);
        return aberto;
      }),
    rascunho: {
      publicar: (r) =>
        com(r.tenantId, async (m) => {
          const chave = `kam377:rascunho:${r.tenantId}:${r.conversationId}`;
          await m.bd.query(SQL_TRANCAR_RASCUNHO, [chave]);
          const id = await m.chatwoot.publicarRascunho({
            conta: await m.handoff.ensureAccount(r.tenantId),
            chaveDoContacto: chaveDoContactoNoProvedor(r.tenantId, r.contactId),
            conversationId: r.conversationId,
            marca: marcaDoRascunho(r.draftId),
            nota: notaDoRascunho({ draftId: r.draftId, texto: r.texto, pergunta: r.pergunta }),
          });
          await m.bd.query(SQL_DESTRANCAR_RASCUNHO, [chave]);
          return id;
        }),
      decidir: (tenantId, nota) => decidirRascunho(tenantId, nota, com, p),
    },
    nota: (n) =>
      com(n.tenantId, async (m) => {
        const desfecho = await m.handoff.notaNaPassagem(n.tenantId, n.conversationId, n.texto);
        // A passagem existe e ainda não tem conversa no Chatwoot: o AGR volta daqui a pouco.
        if (desfecho === "por_abrir") throw new ProvedorIndisponivelError("nota_por_abrir");
        return desfecho === "espelhada";
      }),
    avisarPausa: (alvo) => seguir((async () => {
      const enviar = p.enviar;
      if (enviar === undefined) return;
      const { tenantId, conversationId } = alvo;
      // O instante fixa-se antes da primeira tentativa: uma chave por tentativa dava dois avisos.
      const agora = Date.now();
      if (alvo.motivo === "abuso") {
        const devida = { tenantId, conversationId, texto: textosDaPausa().abuso, chave: `hnd:abuso:${conversationId}:${agora}` };
        await entregar(devida, "aviso_da_abuso", { ...p, enviar }, (mandar) =>
          com(tenantId, (m) => avisoAoCliente(alvo, devida.texto, devida.chave, m.bd, mandar)),
        );
        return;
      }
      const chave = chaveDaDegradacao(conversationId, agora);
      const perigo = alvo.motivo === "handoff_degradado_perigo";
      // KAM-447: sem o atendimento configurado ninguém vai responder, e o aviso não o promete. Na
      // dúvida (a base ou o cofre em baixo) sai o de sempre.
      const porConfigurar = await com(tenantId, (m) => m.handoff.porConfigurar(tenantId)).catch(() => false);
      const devida = { tenantId, conversationId, chave, ...textoDaDegradacao(porConfigurar, perigo) };
      await entregar(devida, "aviso_da_degradacao", { ...p, enviar }, (mandar) =>
        com(tenantId, (m) => avisoDaDegradacao(alvo, m.bd, mandar, () => agora, porConfigurar, perigo)),
      );
    })()),
    ...(p.log === undefined ? {} : { log: p.log }),
  };
}

/**
 * A nota do operador vira decisão no AGR (KAM-377, D1). As leituras fazem-se numa ligação que se
 * devolve **antes** do pedido ao AGR: a retoma do grafo toma a tranca da conversa, e não há razão
 * para segurar uma ligação do *pool* enquanto espera.
 *
 * **O comando só decide um rascunho cuja nota está nesta conversa e é anterior a ele** (revisão
 * adversarial). Sem isto, o pendente mais recente do *thread* podia ser um que o operador nunca viu
 * — publicado depois do comando, um reenvio do *webhook*, ou não publicado de todo (HND em baixo) —
 * e um `/aprovar` dado a outro rascunho mandava-o ao cliente sem decisão humana sobre ele.
 */
export async function decidirRascunho(
  tenantId: string,
  nota: NotaDoOperador,
  com: Com,
  p: Pick<Portas, "agr" | "cofre" | "log">,
  decidir = clienteDaDecisao({
    agr: p.agr,
    credencial: () => p.cofre.get(SEGREDO_DA_API), // kamba:secrets-inventory dinamico a constante SEGREDO_DA_API deste ficheiro e a dona do nome; alcanca agr_internal_token
    segredoDoBot: (t) => p.cofre.get(`chatwoot_bot_secret/${t}`), // kamba:secrets-inventory dinamico chatwoot_bot_secret, uma instancia por tenant
  }),
): Promise<void> {
  const comando = lerComando(nota.conteudo);
  if (comando === null) return;
  const responder = (texto: string) =>
    com(tenantId, async (m) => m.chatwoot.nota(await m.handoff.ensureAccount(tenantId), nota.externalId, texto)).catch(() =>
      p.log?.warn({ outcome: "nota_ao_operador_falhou", tenant_id: tenantId }),
    );
  if (comando === "invalido") {
    await responder(RESPOSTAS_AO_OPERADOR.invalido);
    return;
  }
  let resultado: Awaited<ReturnType<typeof decidir>>;
  try {
    const alvo = await com(tenantId, async (m) => {
      const contacto = (await m.bd.query<{ contact_id: string }>(SQL_CONTACTO_DA_CONVERSA, [tenantId, nota.conversationId])).rows[0];
      if (contacto === undefined) return null;
      const threadId = threadDe(tenantId, contacto.contact_id);
      const pendentes = (await m.bd.query<{ draft_id: string }>(SQL_RASCUNHOS_PENDENTES, [tenantId, threadId])).rows;
      if (pendentes.length === 0) return null;
      const vistas = (await m.chatwoot.mensagens(await m.handoff.ensureAccount(tenantId), nota.externalId)).filter(
        (msg) => nota.mensagemId === null || msg.id < nota.mensagemId,
      );
      const visto = pendentes.find((r) => vistas.some((msg) => msg.content.includes(marcaDoRascunho(r.draft_id))));
      return visto === undefined ? null : { threadId, draftId: visto.draft_id };
    });
    if (alvo === null) {
      await responder(RESPOSTAS_AO_OPERADOR.sem_pendente);
      return;
    }
    resultado = await decidir({ ...alvo, comando });
  } catch (erro) {
    p.log?.warn({ outcome: "decisao_do_rascunho_falhou", tenant_id: tenantId, error_code: codigoDoErro(erro) });
    await responder(RESPOSTAS_AO_OPERADOR.falhou);
    return;
  }
  p.log?.info({ outcome: `rascunho_${resultado.desfecho}`, tenant_id: tenantId });
  if (resultado.desfecho === "recusado") {
    await responder(RESPOSTAS_AO_OPERADOR.sem_pendente);
  } else if (resultado.desfecho === "repetido") {
    await responder(RESPOSTAS_AO_OPERADOR.repetido);
  } else {
    await responder(
      RESPOSTAS_AO_OPERADOR[comando.decisao] + (resultado.numeroLivre ? `\n${RESPOSTAS_AO_OPERADOR.numero_livre}` : ""),
    );
  }
}

/**
 * A passagem abriu e o modo ficou por mudar (KAM-466). A máquina confere, com a tranca tomada, que o colega ainda
 * espera e que a conversa ainda está em `bot`: quem entretanto disse «PARAR» ou já foi atendido fica como está.
 */
async function mudarOModo(
  tenantId: string,
  carga: Readonly<Record<string, unknown>>,
  com: Com,
  p: Pick<Portas, "log" | "fila">,
): Promise<void> {
  const conversationId = texto(carga.conversation_id);
  const handoffId = texto(carga.handoff_id);
  const externalId = texto(carga.external_id);
  // `modo/resolvido/<handoff_id>`: o colega fechou, e a conversa ficou em `humano`.
  if (handoffId !== null && externalId !== null) return com(tenantId, (m) => m.passagem.resolvido(tenantId, handoffId, externalId));
  if (conversationId === null || handoffId === null) return;
  // Quem disse «PARAR» e depois «Continuar» está outra vez em `bot`, e não pediu o colega.
  const { ganhou } = (await parouNaPassagem(com, tenantId, handoffId))
    ? { ganhou: false }
    : await com(tenantId, (m) => m.maquina.disparar({ tenantId, conversationId, passagemAEspera: handoffId }, "handoff_pedido"));
  // O que ele escreveu entretanto foi ao assistente, que se cala com a passagem aberta, e o colega não o viu.
  if (ganhou) {
    const { rows } = await com(tenantId, (m) => m.bd.query<{ id: string; texto: string; criado_at: Date }>(SQL_ESCRITO_NA_PASSAGEM, [tenantId, handoffId]));
    for (const { id, texto: escrito, criado_at } of rows) {
      await p.fila
        .enfileirar(`espelho:${id}`, { tenant_id: tenantId, conversation_id: conversationId, wamid: id, wa_type: "text", texto: escrito, criado_em: new Date(criado_at).toISOString() })
        .catch(() => p.log?.error({ outcome: "espelho_sem_fila", tenant_id: tenantId }));
    }
  }
  p.log?.info({ outcome: ganhou ? "modo_da_passagem_recuperado" : "modo_da_passagem_sem_efeito", tenant_id: tenantId });
}

/** A passagem já existe (KAM-343, critério 10): o HND recebeu o pedido, e a fila não o abre outra vez. */
export const SQL_PASSAGEM_EXISTE = `
  SELECT 1 FROM platform.handoffs WHERE tenant_id = $1 AND handoff_id = $2`;

/** O modo de uma conversa: o pedido que o HND não recebeu só se abre se ela ainda espera por alguém. */
export const SQL_MODO_DA_CONVERSA = `
  SELECT mode FROM platform.conversations WHERE tenant_id = $1 AND id = $2`;

/** Alguma passagem da conversa: a que voltaria a `bot` sem passagem pode ter ganho uma entretanto. */
export const SQL_PASSAGEM_DA_CONVERSA = `
  SELECT 1 FROM platform.handoffs WHERE tenant_id = $1 AND conversation_id = $2 LIMIT 1`;

/** Uma volta da fila `hnd-espelho` sobre uma ligação do *pool*, com o tenant da carga. */
type Com = <T>(tenantId: string, f: (m: ReturnType<typeof montar>) => Promise<T>) => Promise<T>;

function texto(v: unknown): string | null {
  return typeof v === "string" && v.length > 0 ? v : null;
}

/**
 * A conversa em `humano` sem passagem volta a `bot`, com aviso (KAM-343, decisão 6A). Pela
 * máquina, com o `handoff_resolvido` (a única aresta `humano → bot`), e só se continua sem
 * passagem: o pedido da fila (critério 10) pode tê-la aberto entretanto. Um aviso que não sai
 * **lança**, e a fila volta a tentar: a conversa já está em `bot`, e a chave do aviso é a mesma.
 */
async function semPassagem(
  tenantId: string,
  carga: Readonly<Record<string, unknown>>,
  com: Com,
  p: Pick<Portas, "enviar" | "log">,
): Promise<void> {
  const conversa = texto(carga.conversation_id);
  if (conversa === null) return;
  const alvo = { tenantId, conversationId: conversa };
  const voltou = await com(tenantId, async (m) => {
    const { rows } = await m.bd.query(SQL_PASSAGEM_DA_CONVERSA, [tenantId, conversa]);
    if (rows.length > 0) return false;
    const r = await m.maquina.disparar(alvo, "handoff_resolvido");
    // Também quando já estava em `bot`: é a repetição de um *job* cujo aviso não saiu.
    return r.modo === "bot";
  });
  if (!voltou) {
    p.log?.info({ outcome: "sem_passagem_sem_efeito", tenant_id: tenantId });
    return;
  }
  p.log?.warn({ outcome: "humano_sem_passagem_voltou_ao_bot", tenant_id: tenantId });
  const enviar = p.enviar;
  if (enviar === undefined) return;
  const chave = `hnd:sem_passagem:${conversa}:${String(carga.hora ?? "")}`;
  const saiu = await com(tenantId, (m) => avisoAoCliente(alvo, MSG_SEM_PASSAGEM, chave, m.bd, enviar));
  if (!saiu) {
    p.log?.warn({ outcome: "aviso_sem_passagem_nao_saiu", tenant_id: tenantId });
    throw new Error("sem_passagem: o aviso nao saiu");
  }
}

/**
 * O turno que o AGR não conseguiu responder depois das tentativas todas (KAM-343, decisão
 * 6A): o cliente recebe uma mensagem, uma vez por `wamid`, se a conversa ainda está em `bot`
 * (em `humano` ou `pausada` responde outra pessoa, ou ninguém deve). Um aviso que não sai
 * **lança**, e a fila volta a tentar com a mesma chave.
 */
async function assistenteFalhou(
  tenantId: string,
  carga: Readonly<Record<string, unknown>>,
  com: Com,
  p: Pick<Portas, "enviar" | "log">,
): Promise<void> {
  const conversa = texto(carga.conversation_id);
  const wamid = texto(carga.wamid);
  const enviar = p.enviar;
  if (conversa === null || wamid === null || enviar === undefined) return;
  const alvo = { tenantId, conversationId: conversa };
  const saiu = await com(tenantId, async (m) => {
    const { rows } = await m.bd.query<{ mode: string }>(SQL_MODO_DA_CONVERSA, [tenantId, conversa]);
    if (rows[0]?.mode !== "bot") return null;
    return avisoAoCliente(alvo, MSG_ASSISTENTE_FALHOU, `agr:falhou:${wamid}`, m.bd, enviar);
  });
  if (saiu === null) {
    p.log?.info({ outcome: "falha_do_assistente_fora_do_bot", tenant_id: tenantId });
    return;
  }
  if (!saiu) {
    p.log?.warn({ outcome: "aviso_da_falha_nao_saiu", tenant_id: tenantId });
    throw new Error("assistente_falhou: o aviso nao saiu");
  }
  p.log?.warn({ outcome: "assistente_falhou_cliente_avisado", tenant_id: tenantId });
}

/** A repetição de uma mensagem do HND que levantou à primeira (KAM-487). Ver `entregar`. */
async function repetirMensagem(
  tenantId: string,
  carga: Readonly<Record<string, unknown>>,
  com: Com,
  p: Pick<Portas, "enviar" | "log">,
): Promise<void> {
  const conversationId = texto(carga.conversation_id);
  const corpo = texto(carga.texto);
  const chave = texto(carga.chave);
  const desde = texto(carga.desde);
  const enviar = p.enviar;
  if (conversationId === null || corpo === null || chave === null || desde === null || enviar === undefined) {
    METRICAS_DO_HND.contar(METRICA_PERDIDAS, "recusada");
    p.log?.warn({ outcome: "mensagem_ilegivel", tenant_id: tenantId });
    return;
  }
  const botoes = (Array.isArray(carga.botoes) ? carga.botoes : []) as readonly BotaoDoAviso[];
  // A ligação devolve-se antes de enviar, que toma outra do mesmo conjunto: quatro repetições ao
  // mesmo tempo com duas cada uma ocupavam-no todo, e uma passagem nova ficava sem ligação.
  const lido = await com(tenantId, async (m) => {
    const { rows } = await m.bd.query<{ saiu: boolean; parou: boolean; passou: boolean }>(SQL_MENSAGEM_DISPENSADA, [
      tenantId,
      conversationId,
      new Date(desde),
      texto(carga.handoff_id),
      chave,
    ]);
    const motivo = (["parou", "saiu", "passou"] as const).find((k) => rows[0]?.[k] === true);
    return motivo ?? (await pedidoDoAviso({ tenantId, conversationId }, corpo, chave, m.bd, botoes));
  });
  let desfecho: string;
  if (typeof lido === "string") desfecho = `dispensada_${lido}`;
  else {
    let semCredencial = false;
    const r = lido === null ? null : await enviar(lido).catch((erro: unknown) => {
      if (!(erro instanceof CanalSemCredencialError)) throw erro;
      semCredencial = true;
      return null;
    });
    if (semCredencial) METRICAS_DO_HND.contar(METRICA_PERDIDAS, "sem_credencial");
    else if (semProva(r)) METRICAS_DO_HND.contar(METRICA_PERDIDAS, "por_confirmar");
    else contarSeNaoSaiu(r);
    // `por_confirmar`: a linha já existia e a Meta não chegou a responder. Não se reenvia, e não se diz que saiu.
    if (r === null || !r.ok) desfecho = "recusada";
    else desfecho = semProva(r) ? "por_confirmar" : "aceite";
  }
  const nivel = desfecho === "recusada" || desfecho === "por_confirmar" ? "warn" : "info";
  p.log?.[nivel]({ outcome: `mensagem_repetida_${desfecho}`, tenant_id: tenantId });
}

/**
 * Um *job* da fila `hnd-espelho` (KAM-343). Levantar é voltar a tentar, com recuo.
 *
 * - `espelho/<wamid>`, corte 1: a mensagem do cliente na conversa da passagem. Uma
 *   passagem ainda sem conversa lá (degradada) espera pela reabertura.
 * - `abertura/<handoff_id>`, corte 3: reabre a passagem degradada se a conversa ainda
 *   espera por alguém (`pausada` ou `humano`), põe-na em `humano` e manda o «humano a
 *   caminho», ou o texto que ficou na base com a passagem, se ainda for verdade (KAM-476). Numa loja sem o
 *   atendimento configurado (KAM-447) levanta, e a conversa que estava em `humano` passa a esperar em
 *   `pausada`. Se o cliente voltou ao assistente, ou se há uma passagem mais nova na conversa, não a reabre (KAM-459). A passagem reaberta **fica** `degraded`: nunca `waiting` sem um `interrupt()` no AGR à espera dela.
 * - `aberta/<handoff_id>`, KAM-333: a passagem tem conversa no provedor; espelha a mensagem
 *   do cliente que a pediu e põe a conversa à vista dos agentes.
 * - `expirado/<handoff_id>/<hora>`, critérios 5 e 6: a volta do lote achou a passagem
 *   por concluir; fecha-a como `timeout` e, se não for órfã, manda as alternativas, uma vez
 *   por passagem. Uma repetição depois de ela fechar volta a mandá-las (a chave de-duplica).
 * - `repeticao/<k>/<chave>`, critério 8: a repetição `k` de uma mensagem do gate que não
 *   saiu (decisão 4A, ao fim de 1, 5 e 15 min). Não sai se alguma coisa já chegou ao cliente
 *   depois da falha, nem a um contacto que já não existe (KAM-524); se a última falhar, o painel vê `aviso_esgotado`. Ao 2.º aviso de
 *   consentimento esgotado na conversa (decisão 6A), abre a passagem como o «Falar com a loja».
 * - `mensagem/<chave>`, KAM-487: uma mensagem do HND que levantou à primeira (o «humano a caminho»,
 *   os avisos da pausa e do fim). Não sai se outra já chegou ao cliente ou se ele disse «PARAR».
 * - `modo/<handoff_id>`, KAM-466: a passagem abriu e a conversa não chegou a mudar para `humano`; com
 *   `resolvido`, o colega fechou-a e a conversa não chegou a voltar ao assistente.
 * - `por_registar/<handoff_id>`, KAM-579: a passagem que a base não deixou guardar. Regista-a já `degraded`, com a hora
 *   do pedido, e a `abertura/<handoff_id>` faz o resto.
 * - `passagem/<handoff_id>`, critério 10: o «Falar com a loja» que o HND não recebeu. Abre-o
 *   se a passagem ainda não existe e a conversa ainda espera por alguém.
 */
export async function tratarDoEspelho(
  jobId: string,
  carga: Readonly<Record<string, unknown>>,
  com: Com,
  p: Pick<Portas, "enviar" | "fila" | "log" | "conferir">,
  abrir?: (pedido: PedidoDaPassagem) => Promise<HandoffAberto>,
): Promise<void> {
  const tenantId = texto(carga.tenant_id);
  if (tenantId === null) return;
  if (jobId.startsWith("repeticao")) {
    await repetirAviso(tenantId, carga, com, p, abrir);
    return;
  }
  if (jobId.startsWith("mensagem")) {
    await repetirMensagem(tenantId, carga, com, p);
    return;
  }
  if (jobId.startsWith("modo")) {
    await mudarOModo(tenantId, carga, com, p);
    return;
  }
  if (jobId.startsWith("sem_passagem")) {
    await semPassagem(tenantId, carga, com, p);
    return;
  }
  if (jobId.startsWith("assistente_falhou")) {
    await assistenteFalhou(tenantId, carga, com, p);
    return;
  }
  if (jobId.startsWith("passagem") || jobId.startsWith("por_registar")) {
    const pedido = {
      tenantId,
      contactId: texto(carga.contact_id),
      conversationId: texto(carga.conversation_id),
      handoffId: texto(carga.handoff_id),
      motivo: texto(carga.motivo),
      resumo: texto(carga.resumo),
    };
    const { contactId, conversationId, handoffId, motivo, resumo } = pedido;
    const pedidoEm = texto(carga.pedido_em);
    if (contactId === null || conversationId === null || handoffId === null || motivo === null || resumo === null) {
      p.log?.warn({ outcome: "passagem_ilegivel", tenant_id: tenantId });
      return;
    }
    if (jobId.startsWith("por_registar")) {
      if (pedidoEm === null) {
        p.log?.warn({ outcome: "passagem_ilegivel", tenant_id: tenantId });
        return;
      }
      const registada = await com(tenantId, (m) =>
        m.handoff.registarDegradada(
          { tenantId, chaveDoContacto: chaveDoContactoNoProvedor(tenantId, contactId), conversationId, handoffId, motivo, resumo },
          new Date(pedidoEm),
        ),
      );
      if (!registada) p.log?.warn({ outcome: "registo_sem_efeito", tenant_id: tenantId });
      return;
    }
    if (abrir === undefined) return;
    const espera = await com(tenantId, async (m) => {
      const existe = await m.bd.query(SQL_PASSAGEM_EXISTE, [tenantId, handoffId]);
      if (existe.rows.length > 0) return false;
      // Quem disse «PARAR» depois de pedir a loja já não recebe o «humano a caminho».
      if (pedidoEm !== null) {
        const parou = await m.bd.query<{ parou: boolean }>(SQL_PAROU_DESDE, [tenantId, conversationId, new Date(pedidoEm)]);
        if (parou.rows[0]?.parou === true) return false;
      }
      const { rows } = await m.bd.query<{ mode: string }>(SQL_MODO_DA_CONVERSA, [tenantId, conversationId]);
      return rows[0]?.mode === "humano" || rows[0]?.mode === "pausada";
    });
    if (!espera) {
      p.log?.info({ outcome: "passagem_sem_efeito", tenant_id: tenantId });
      return;
    }
    await abrir({ tenantId, contactId, conversationId, handoffId, motivo, resumo });
    return;
  }
  if (jobId.startsWith("expirado")) {
    const handoffId = texto(carga.handoff_id);
    if (handoffId === null) return;
    const r = await com(tenantId, (m) => m.handoff.expirar(tenantId, handoffId));
    // So o `timeout`: uma passagem que um colega resolveu entretanto nao leva alternativas.
    if (r === null || r.estado !== "timeout") {
      p.log?.info({ outcome: "expiracao_sem_efeito", tenant_id: tenantId });
      return;
    }
    // A orfa estava em `bot`: o Vendedor volta a responder, e a retoma do AGR ja diz o resto.
    if (carga.orfa === true) return;
    // O `orfa` leu-se ao enfileirar; um «PARAR» depois disso tambem cala as alternativas.
    if (await parouNaPassagem(com, tenantId, handoffId)) {
      p.log?.info({ outcome: "alternativas_depois_do_parar", tenant_id: tenantId });
      return;
    }
    const enviar = p.enviar;
    if (enviar === undefined) return;
    const alvo = { tenantId, conversationId: r.conversationId };
    const saiu = await com(tenantId, (m) => avisoAoCliente(alvo, textosDaPausa().alternativas, `hnd:${handoffId}:timeout`, m.bd, enviar));
    if (!saiu) p.log?.warn({ outcome: "alternativas_nao_sairam", tenant_id: tenantId });
    return;
  }
  // Antes do `abertura`, de que nao e prefixo: o id chega com `/` (`idDoBullmq`).
  if (jobId.startsWith("aberta")) {
    const handoffId = texto(carga.handoff_id);
    if (handoffId === null) return;
    const pronta = await com(tenantId, (m) => m.handoff.prepararParaOAgente(tenantId, handoffId));
    p.log?.info({ outcome: pronta ? "conversa_pronta_para_o_agente" : "abertura_ao_agente_sem_efeito", tenant_id: tenantId });
    return;
  }
  if (jobId.startsWith("espelho")) {
    const conversa = texto(carga.conversation_id);
    const wamid = texto(carga.wamid);
    if (conversa === null || wamid === null) {
      p.log?.warn({ outcome: "espelho_sem_conversa", tenant_id: tenantId });
      return;
    }
    const r = await com(tenantId, (m) =>
      m.handoff.espelharNaPassagem(tenantId, conversa, {
        wamid,
        direccao: "entrada",
        waType: texto(carga.wa_type) ?? "desconhecido",
        texto: texto(carga.texto) ?? "",
        criadoEm: new Date(texto(carga.criado_em) ?? Date.now()),
      }),
    );
    if (r === "por_abrir") throw new Error("espelho: a passagem ainda nao tem conversa no provedor");
    p.log?.info({ outcome: `espelho_${r}`, tenant_id: tenantId });
    return;
  }
  if (!jobId.startsWith("abertura")) return;
  const handoffId = texto(carga.handoff_id);
  if (handoffId === null) return;
  const ler = () =>
    com(tenantId, async (m) => {
      const { rows } = await m.bd.query<{ conversation_id: string; external_id?: string | null; contact_id: string; mode: string; substituida?: boolean; dispensada?: boolean; sem_pausa?: boolean }>(
        SQL_CONVERSA_DA_REABERTURA,
        [tenantId, handoffId],
      );
      return rows[0];
    });
  const linha = await ler();
  if (linha === undefined) return; // ja nao esta degradada
  // Há outra passagem mais nova (KAM-459), ou o cliente escolheu o assistente, que já lhe responde (KAM-620). Uma volta
  // anterior deste *job* pode ter aberto a conversa no provedor e falhado a seguir: o colega que a vê fica avisado.
  if (linha.substituida === true || linha.dispensada === true) {
    const externo = linha.external_id ?? null;
    await com(tenantId, async (m) => {
      await m.handoff.close(handoffId, "cancelled");
      if (externo !== null) await m.handoff.notaDePassagemSemEfeito(tenantId, externo);
    });
    p.log?.info({ outcome: linha.substituida === true ? "reabertura_substituida" : "reabertura_dispensada", tenant_id: tenantId });
    return;
  }
  // Quem disse «PARAR» depois de a passagem abrir: nao se reabre, e a volta do lote fecha-a.
  if (await parouNaPassagem(com, tenantId, handoffId)) {
    p.log?.info({ outcome: "reabertura_depois_do_parar", tenant_id: tenantId });
    return;
  }
  // KAM-466: a pausa pedida pelo assistente desiste ao fim de 90 s e ninguém a repete. Passado o dobro, já não vem, e
  // o cliente continua à espera do colega que pediu: abre-se a partir do `bot`.
  if (linha.mode !== "pausada" && linha.mode !== "humano" && !(linha.mode === "bot" && linha.sem_pausa === true)) {
    // O *job* nasce quando a passagem degrada, e o modo so muda depois: a pausa do AGR
    // entra quando o turno larga a tranca, o `humano` do «Falar com a loja» depois da
    // resposta HTTP. Cancelar aqui perdia a corrida quase sempre; levanta-se, e a fila
    // volta a tentar. O cliente que volta ao assistente cancela a passagem (`SQL_CANCELAR_DEGRADADAS`,
    // KAM-459), e a linha deixa de vir.
    // shortcut: esgotadas as tentativas a passagem fica degraded, revê-se com a fase 3 (órfãs).
    throw new Error("reabertura: a conversa ainda nao saiu do bot");
  }
  const externo = await com(tenantId, (m) =>
    m.handoff.reabrir(tenantId, handoffId, texto(carga.chave_do_contacto) ?? "", texto(carga.resumo) ?? ""),
  ).catch(async (erro: unknown) => {
    // KAM-447: em `humano`, sem ninguém a chegar, o cliente ficava sem resposta até às 24 h. Vem para
    // aqui o pedido que a entrada pôs em `humano` com o HND em baixo (`passagem/<id>`).
    if (!(erro instanceof AtendimentoPorConfigurarError)) throw erro;
    if (linha.mode === "humano") await esperarEmPausa(tenantId, linha.conversation_id, handoffId, com, p);
    if (!erro.passouAOutroJob) throw erro;
    return null;
  });
  if (externo === null) return;
  const alvo = { tenantId, conversationId: linha.conversation_id };
  if (linha.mode !== "humano") {
    // KAM-459: o cliente pode ter voltado ao assistente durante a abertura. A máquina confere-o
    // com a tranca tomada; se voltou (ou se abriu uma mais nova), não há «humano a caminho», a
    // passagem fecha e o colega fica avisado.
    const r = await com(tenantId, (m) => m.maquina.disparar({ ...alvo, passagemPorReabrir: handoffId }, "handoff_pedido"));
    if (!r.ganhou) {
      await com(tenantId, async (m) => {
        await m.handoff.close(handoffId, "cancelled");
        await m.handoff.notaDePassagemSemEfeito(tenantId, externo);
      });
      p.log?.info({ outcome: "reabertura_sem_efeito", tenant_id: tenantId });
      return;
    }
  }
  const enviar = p.enviar;
  if (enviar === undefined) return;
  const mensagem = await textoDaRecuperada(tenantId, handoffId, com, p);
  // A confirmação no AGR pode demorar. Se entretanto o colega fechou a passagem, o cliente voltou ao assistente
  // ou pediu outra, «um colega vai falar consigo» já não é verdade.
  const agora = await ler();
  if (agora === undefined || agora.substituida === true || agora.mode !== "humano") {
    p.log?.info({ outcome: "mensagem_da_passagem_sem_efeito", tenant_id: tenantId });
    return;
  }
  if (await parouNaPassagem(com, tenantId, handoffId)) {
    p.log?.info({ outcome: "mensagem_da_passagem_depois_do_parar", tenant_id: tenantId });
    return;
  }
  const passagem = { tenantId, contactId: linha.contact_id, conversationId: linha.conversation_id, handoffId };
  let r: Awaited<ReturnType<EnviarResposta>> | null = null;
  // Se levantar, a fila repete o *job* inteiro: o texto continua na base, e a chave não deixa sair dois.
  const saiu = await com(tenantId, (m) =>
    mensagemDaPassagem({ ...passagem, ...(mensagem === null ? {} : { mensagem }) }, m.bd, async (pedido) => (r = await enviar(pedido))),
  );
  if (!saiu) {
    p.log?.warn({ outcome: "mensagem_da_passagem_nao_saiu", tenant_id: tenantId });
    if (janelaFechada(r)) await com(tenantId, (m) => m.handoff.notaNaConversa(tenantId, externo, NOTA_DO_CLIENTE_POR_AVISAR));
  }
  await com(tenantId, (m) => m.handoff.largarMensagem(tenantId, handoffId));
}

const janelaFechada = (r: Awaited<ReturnType<EnviarResposta>> | null): boolean => r !== null && !r.ok && r.motivo === "WINDOW_CLOSED";

/**
 * O texto com que a passagem foi pedida, se ainda for verdade (KAM-476). `null` é o genérico: não tinha texto
 * próprio, ou veio de um evento e o AGR já não o confirma. O que o cliente pediu ele mesmo não tem evento, e
 * não há nada a confirmar.
 *
 * shortcut: com o AGR em baixo nesse instante sai o genérico, e não se espera por ele, porque a conversa já
 * está aberta e o colega vê o motivo no resumo; rever se `texto_da_passagem_por_confirmar` aparecer no registo.
 */
async function textoDaRecuperada(
  tenantId: string,
  handoffId: string,
  com: Com,
  p: Pick<Portas, "conferir" | "log">,
): Promise<string | null> {
  const guardada = await com(tenantId, (m) => m.handoff.mensagemGuardada(tenantId, handoffId));
  if (guardada === null) return null;
  const { mensagem, eventId } = guardada;
  if (eventId === null) return mensagem;
  try {
    if (await p.conferir?.({ tenantId, eventId, mensagem })) return mensagem;
    p.log?.info({ outcome: "texto_da_passagem_ja_nao_vale", tenant_id: tenantId });
  } catch (erro) {
    p.log?.warn({ outcome: "texto_da_passagem_por_confirmar", tenant_id: tenantId, error_code: codigoDoErro(erro) });
  }
  return null;
}

/**
 * A passagem que a fila tratou numa loja sem o atendimento configurado (KAM-447): a conversa espera em
 * `pausada`, donde o cliente sai a escrever, e não em `humano`, donde ninguém o tirava antes das 24 h.
 *
 * De `humano` só se chega lá por `bot`: a tabela não tem a aresta directa. As duas mudanças fazem-se com
 * a mesma tranca, para uma mensagem que chegue a meio não ir ao assistente e perder a resposta.
 *
 * Sem botão: quem chega por aqui pode não ter visto o aviso de consentimento, e o «Continuar»
 * registava a prova dele.
 */
async function esperarEmPausa(
  tenantId: string,
  conversationId: string,
  handoffId: string,
  com: Com,
  p: Pick<Portas, "enviar" | "fila" | "log">,
): Promise<void> {
  const alvo = { tenantId, conversationId };
  await com(tenantId, async (m) => {
    const { rows } = await m.bd.query<{ mode: string }>(SQL_MODO_DA_CONVERSA, [tenantId, conversationId]);
    if (rows[0]?.mode === "humano") await m.maquina.disparar(alvo, "handoff_resolvido", "pausa_do_assistente");
    else await m.maquina.disparar(alvo, "pausa_do_assistente");
  });
  const enviar = p.enviar;
  if (enviar === undefined) return;
  const devida = { ...alvo, texto: TEXTOS_POR_CONFIGURAR.aoCliente, chave: `hnd:${handoffId}:por_configurar` };
  await entregar(devida, "aviso_por_configurar", { ...p, enviar }, (mandar) =>
    com(tenantId, (m) => avisoAoCliente(alvo, devida.texto, devida.chave, m.bd, mandar)),
  );
}

/** O contacto da passagem disse «PARAR» depois de ela abrir? */
async function parouNaPassagem(com: Com, tenantId: string, handoffId: string): Promise<boolean> {
  const { rows } = await com(tenantId, (m) => m.bd.query<{ parou: boolean }>(SQL_PAROU_NA_PASSAGEM, [tenantId, handoffId]));
  return rows[0]?.parou === true;
}

/** O resumo que o agente lê na passagem do tecto dos avisos falhados (decisão 6A). *Proposta*. */
export const RESUMO_DO_TECTO =
  "O aviso de consentimento não chegou ao cliente duas vezes; a conversa passou para a loja.";

/**
 * O tecto absoluto dos avisos que falharam (KAM-343, decisão 6A): a última repetição de um
 * aviso de consentimento falhou, e com esta são `AVISOS_ESGOTADOS_ANTES_DO_HUMANO` na conversa.
 * Abre a passagem como o «Falar com a loja» — no Chatwoot, sem prova de consentimento — e, se
 * a passagem ficou degradada, põe já a conversa em `humano`, como o «Falar com a loja» faz
 * quando o HND não abre: a reabertura degradada só reabre o que espera por alguém. Só com a
 * conversa em `bot` ou `pausada`: uma que já está com alguém não se mexe. E nunca a quem já
 * disse «PARAR» na conversa, a qualquer momento: a fase 4 não dá passagem a quem pediu para parar.
 *
 * O tecto é **absoluto**, como a decisão diz: depois de uma passagem resolvida, cada aviso que
 * volte a esgotar-se abre outra. A passagem identifica-se pela chave da repetição esgotada: a
 * repetição do *job* volta à mesma, e uma passagem que já existe (`repetido`) não mexe no modo.
 *
 * shortcut: a contagem e o modo lêem-se sem a tranca da conversa, e dois avisos que se esgotem
 * no mesmo instante podem abrir duas passagens; revê-se se o painel mostrar
 * `tecto_dos_avisos_falhados` duplicado na mesma conversa.
 */
async function tectoDosAvisos(
  alvo: { readonly tenantId: string; readonly contactId: string; readonly conversationId: string; readonly chave: string },
  com: Com,
  p: Pick<Portas, "enviar" | "fila" | "log">,
  abrir: (pedido: PedidoDaPassagem) => Promise<HandoffAberto>,
): Promise<void> {
  const { tenantId, contactId, conversationId, chave } = alvo;
  const padrao = `${PREFIXO_DO_AVISO}:${conversationId}:%:r${REPETICOES_DO_AVISO_MS.length}%`;
  const passa = await com(tenantId, async (m) => {
    const { rows } = await m.bd.query<{ esgotados: number | string }>(SQL_AVISOS_ESGOTADOS, [tenantId, conversationId, padrao]);
    if (Number(rows[0]?.esgotados ?? 0) < AVISOS_ESGOTADOS_ANTES_DO_HUMANO) return false;
    const modo = await m.bd.query<{ mode: string }>(SQL_MODO_DA_CONVERSA, [tenantId, conversationId]);
    if (modo.rows[0]?.mode !== "bot" && modo.rows[0]?.mode !== "pausada") return false;
    const parou = await m.bd.query<{ parou: boolean }>(SQL_PAROU_DESDE, [tenantId, conversationId, new Date(0)]);
    return parou.rows[0]?.parou !== true;
  });
  if (!passa) return;
  const h = createHash("sha256").update(`tecto:${tenantId}:${chave}`).digest("hex");
  const handoffId = `${h.slice(0, 8)}-${h.slice(8, 12)}-4${h.slice(13, 16)}-8${h.slice(17, 20)}-${h.slice(20, 32)}`;
  const aberto = await abrir({ tenantId, contactId, conversationId, handoffId, motivo: MOTIVO_SEM_ESCOLHA, resumo: RESUMO_DO_TECTO });
  // Só a que ficou sem conversa no provedor; uma que já existia (resolvida, cancelada) não.
  if (aberto.porConfigurar === true) {
    if (!aberto.repetido) await esperarEmPausa(tenantId, conversationId, handoffId, com, p);
  } else if (!aberto.repetido && (aberto.estado === "degraded" || (aberto.estado === "waiting" && aberto.externalId === ""))) {
    await com(tenantId, (m) => m.maquina.disparar({ tenantId, conversationId }, "handoff_pedido"));
  }
  p.log?.warn({ outcome: "tecto_dos_avisos_falhados", tenant_id: tenantId });
}

/** Uma repetição do aviso do gate (KAM-343, critério 8). Ver `tratarDoEspelho`. */
async function repetirAviso(
  tenantId: string,
  carga: Readonly<Record<string, unknown>>,
  com: Com,
  p: Pick<Portas, "enviar" | "fila" | "log">,
  abrir?: (pedido: PedidoDaPassagem) => Promise<HandoffAberto>,
): Promise<void> {
  const conversationId = texto(carga.conversation_id);
  const contactId = texto(carga.contact_id);
  const channelId = texto(carga.channel_id);
  const phoneNumberId = texto(carga.phone_number_id);
  const original = texto(carga.original);
  const chave = texto(carga.chave);
  const versao = texto(carga.versao_do_aviso);
  const corpo = carga.corpo as Parameters<EnviarResposta>[0]["corpo"] | undefined;
  if (
    conversationId === null || contactId === null || channelId === null || phoneNumberId === null ||
    original === null || chave === null || typeof corpo !== "object" || corpo === null
  ) {
    p.log?.warn({ outcome: "repeticao_ilegivel", tenant_id: tenantId });
    return;
  }
  const enviar = p.enviar;
  if (enviar === undefined) return;
  const motivo = await com(tenantId, async (m) => {
    const { rows } = await m.bd.query<{ saiu: boolean; parou: boolean; sem_contacto: boolean }>(SQL_REPETICAO_DISPENSADA, [
      tenantId,
      conversationId,
      original,
    ]);
    // KAM-524: sem isto, a identidade levantava, e cada repetição gastava as oito tentativas da fila.
    if (rows[0]?.sem_contacto === true) return "sem_contacto";
    if (rows[0]?.parou === true) return "parou";
    if (rows[0]?.saiu === true) return "saiu";
    if (versao === null) return null;
    // Um aviso de um texto que deixou de vigorar não se repete (achado 4 da revisão da fase 4):
    // o «Continuar» seguinte gravava a prova do texto novo, que o cliente não viu.
    const vigente = await m.bd.query<{ version: string }>(SQL_TEXTO_VIGENTE, [FINALIDADE_DO_AVISO, null]);
    return vigente.rows[0]?.version === versao ? null : "texto_mudou";
  });
  if (motivo !== null) {
    p.log?.info({ outcome: `repeticao_dispensada_${motivo}`, tenant_id: tenantId });
    return;
  }
  const r = await enviar({
    tenantId,
    channelId,
    contactId,
    conversationId,
    phoneNumberId,
    idempotencyKey: chave,
    corpo,
    // A mensagem é da plataforma: o guarda calava a do bot numa conversa em `pausada`.
    doBot: false,
  }).catch((erro: unknown) => {
    if (erro instanceof CanalSemCredencialError) return null;
    throw erro;
  });
  if (r !== null && r.ok) {
    p.log?.info({ outcome: "aviso_repetido", tenant_id: tenantId });
    return;
  }
  // A última que falha é o que o painel vê: o cliente ficou sem o aviso (decisão 4A).
  if (carga.ultima !== true) {
    p.log?.warn({ outcome: "repeticao_do_aviso_falhou", tenant_id: tenantId });
    return;
  }
  p.log?.error({ outcome: "aviso_esgotado", tenant_id: tenantId });
  // Só o aviso de consentimento: a confirmação do «PARAR» e o «Saber mais» não abrem passagem.
  if (abrir !== undefined && original.startsWith(`${PREFIXO_DO_AVISO}:`)) {
    await tectoDosAvisos({ tenantId, contactId, conversationId, chave }, com, p, abrir);
  }
}

/** O `Saida` deste processo: o *token* do canal pela KEK, o destinatário pela identidade. */
async function envioDoHnd(
  pool: pg.Pool,
  cofre: Secrets,
  ambiente: "dev" | "staging" | "prod",
  log: Logger,
  base: string | undefined,
): Promise<EnviarResposta> {
  const identidades = new pg.Pool({
    connectionString: exigir("KAMBA_HND_IDENTITY_DB_URL"),
    ...LIMITES_DO_HND,
    // Não emite eventos: o nome só identifica a ligação `kamba_identity`.
    application_name: "worker-canal:hnd-identidade",
    max: 2,
    connectionTimeoutMillis: ESPERA_PELA_IDENTIDADE_MS,
  });
  vigiarConjunto(identidades, "ligacao_da_identidade_caiu", log);
  const identidade = await Identidade.arrancar({
    chaves: new EnvKeyProvider({ ambiente, env: process.env }),
    env: process.env,
    soLeEndpoints: true,
  });
  return envioPeloSaida({
    tomar: () => pool.connect(),
    devolver: (ligacao, erro) => (ligacao as pg.PoolClient).release(erro === undefined ? undefined : true),
    meta: clienteDaGraphPorCanal({ cofre, ...(base === undefined ? {} : { base }) }),
    destinatario: destinatarioPelaIdentidade({
      identidade,
      tomar: async (): Promise<ClienteDeIdentidade> => identidades.connect(),
      devolver: (ligacao, erro) => (ligacao as pg.PoolClient).release(erro === undefined ? undefined : true),
    }),
    log,
    // KAM-353: as desistências e a janela fechada dos textos do HND contam no registo que o `/metrics` expõe.
    metricas: METRICAS_DA_SAIDA,
  });
}

async function principal(): Promise<void> {
  const log = instalar(SERVICE);
  const ambiente = process.env.KAMBA_ENV?.trim() ?? "dev";
  if (!isAmbiente(ambiente)) throw new Error("KAMBA_ENV fora de dev/staging/prod");
  // KAM-332: o token de cada WABA pelo projecto Doppler dele, se o token de
  // leitura estiver no ambiente; sem ele, o cofre do ambiente, como antes.
  const { cofre: comWaba } = await cofreDosTokensDoWaba({ base: new EnvSecretProvider({ ambiente }), env: process.env });
  // KAM-448: e os três segredos do atendimento de cada loja pelo projecto deles, pela mesma regra.
  const { cofre: provider, semProjecto } = await cofreDoAtendimento({
    base: comWaba,
    env: process.env,
    aoMudar: (codigo) =>
      codigo === null ? log.info({ outcome: "atendimento_legivel" }) : log.warn({ outcome: "atendimento_ilegivel", error_code: codigo }),
  });
  log.info({ outcome: semProjecto === null ? "atendimento_pelo_projecto" : "atendimento_pelo_ambiente" });
  const cofre = await Secrets.arrancar({
    servico: SERVICE,
    provider,
    obrigatorios: ambiente === "dev" ? [SEGREDO_DA_API] : [SEGREDO_DA_API, SEGREDO_DA_ENTRADA, REF_DA_KEK],
  });
  // O `application_name` e o `produtor` do `conversation.mode_changed` (KAM-282):
  // sem ele o publicador bloqueia o evento. O tecto de espera por uma ligacao livre
  // cabe no do AGR com as tres chamadas ao Chatwoot (8,7 s + 1 s < 10 s).
  const pool = new pg.Pool({
    connectionString: exigir("KAMBA_HND_DB_URL"),
    ...LIMITES_DO_HND,
    application_name: "worker-canal:hnd",
    max: LIGACOES,
    min: LIGACOES_PRONTAS,
    connectionTimeoutMillis: ESPERA_POR_LIGACAO_MS,
  });
  vigiarConjunto(pool, "ligacao_da_base_caiu", log);
  // KAM-346: em `dev` so envia com a base do Graph falso (as jornadas do cliente);
  // sem ela, como antes, nao envia. Fora de `dev` a variavel recusa o arranque.
  const base = baseDaGraphNoAmbiente(ambiente, process.env);
  const enviar =
    ambiente === "dev" && base === undefined ? undefined : await envioDoHnd(pool, cofre, ambiente, log, base);
  const fila = criarFilaDoEspelho(exigir("KAMBA_QUEUE_URL"));
  const callback = exigir("KAMBA_HND_CALLBACK_URL").replace(/\/+$/, "");
  const agr = exigir("KAMBA_AGR_URL").replace(/\/+$/, "");
  const montada = montagem(pool, {
    cofre,
    chatwoot: exigir("KAMBA_CHATWOOT_URL"),
    agr,
    conferir: clienteDaConferencia({ agr, credencial: () => cofre.get(SEGREDO_DA_API) }), // kamba:secrets-inventory dinamico a constante SEGREDO_DA_API deste ficheiro e a dona do nome; alcanca agr_internal_token
    saida: (t) => `${callback}/hnd/callback/${t}`,
    fila,
    metricas: METRICAS_DO_HND,
    ...(enviar === undefined ? {} : { enviar }),
    log,
  });
  const app = criarAppDoHnd(montada);
  app.route("/", criarApp());
  // KAM-343: o consumidor da fila do espelho e das reaberturas.
  // KAM-378: a classe do erro e o tipo do job (o prefixo do `jobId`), nunca a mensagem nem o id.
  const consumidor = criarConsumidorDoEspelho(exigir("KAMBA_QUEUE_URL"), montada.espelho, aoFalharNaFila(log));

  const bruto = process.env.HND_PORT?.trim();
  const porta = bruto ? Number(bruto) : PORTA_POR_OMISSAO;
  if (!Number.isInteger(porta) || porta <= 0 || porta > 65_535) throw new Error("HND_PORT invalida");
  const servidor = serve({ fetch: app.fetch, hostname: process.env.HOST?.trim() || "127.0.0.1", port: porta });
  log.info({ outcome: "service_started" });

  const paragem = new AbortController();
  for (const sinal of ["SIGTERM", "SIGINT"] as const) process.on(sinal, () => paragem.abort());
  await new Promise<void>((pronto) => paragem.signal.addEventListener("abort", () => pronto(), { once: true }));
  // shortcut: o que se perde daqui em diante fica no registo e ninguém lê a métrica; rever se `mensagem_esgotada` aparecer em paragens.
  servidor.close();
  await montada.acabar(ESPERA_NA_PARAGEM_MS);
  await consumidor.fechar().catch(() => {});
  await fila.fechar().catch(() => {});
  await pool.end().catch(() => {});
}

if (import.meta.main) {
  await principal();
}
