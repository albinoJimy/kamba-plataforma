/**
 * O processo de lote do onboarding (KAM-198): a composição, separada da casca.
 *
 * ```text
 * lerConfiguracao     as variáveis de arranque; sem as credenciais de lote, não arranca
 * verificarPapeis     cada ligação é do papel que diz ser (`kamba_batch`, `kamba_app`)
 * montarProcesso      a fila sobre os adaptadores SQL, o ciclo, as duas portas do KAM-092,
 *                     o T&S ligado à fila com as suas varreduras (KAM-200), e o avanço
 *                     do caso até `es_concluido` que emite o `tenant.provisioned` (KAM-215)
 * consumidorDoTrust   o consumidor dos sete tipos de evento de T&S, como `kamba_app`
 * consumidorDoPainel  o consumidor da resposta do AGR de canal `painel` (KAM-224)
 * cicloDoOffboarding  as fases do encerramento deste lado, agendadas (KAM-210)
 * criarApp            `/healthz` e `/metrics`, e mais nada
 * arrancar            os papéis verificados, o processo montado e a app das métricas dele
 * opcoesDoConjunto    a ligação de cada papel, com limites de tempo
 * ```
 *
 * A casca que abre as ligações, serve a porta e agenda o ciclo é o `../lote.ts`.
 * Está partido em dois pela razão do `services/com/src/payments/arranque.ts`: o
 * que pode errar em silêncio — a configuração, a verificação dos papéis, a
 * composição — fica aqui, com bateria, e a casca fica com o `pg.Pool` e o
 * `serve`, que só uma pilha levantada exercita.
 *
 * ## É infraestrutura de lote do onboarding, e não só da fila
 *
 * O bloco do KAM-198 pede-o assim: a reconciliação da saga (KAM-091) vai correr
 * aqui também, e escrever um processo só para a fila era escrever dois. Por isso
 * o processo tem nome próprio (`onboarding-lote` no compose) e a fila é a
 * primeira coisa que ele corre, não a única que pode correr.
 *
 * ## Dois papéis, e porquê o segundo
 *
 * A fila corre como `kamba_batch`: atravessa tenants por natureza, e é o papel
 * com `BYPASSRLS`, que é o auditado (`../../../../packages/core-ts/src/revisao/sql.ts`).
 * Mas **um** efeito de uma decisão não é da fila: a decisão humana de screening
 * grava-se em `platform.screening_decision`, onde o `kamba_batch` só lê e o
 * `INSERT` é do `kamba_app` com `app.tenant_id` posto (revisão `0044`). Em vez
 * de dar ao lote um privilégio novo — uma revisão de base de dados —, o processo
 * abre uma segunda ligação, como `kamba_app`, e grava dentro do `comTenant` do
 * tenant do caso. A RLS dessa tabela continua a ser a guarda.
 *
 * ## Trust & Safety corre aqui (KAM-200)
 *
 * Três coisas, e as três são do lote porque atravessam tenants ou mudam o estado
 * de um tenant:
 *
 * * **O efeito de uma decisão** sobre um caso `trust` ou `recurso`: o
 *   `ServicoDeTrust` do lado do lote é o `trust` das dependências do
 *   `ServicoDeRevisao`. Sem ele, decidir um desses casos falhava fechado
 *   (`EfeitoPorAplicarError`) e o caso ficava para reaplicar para sempre.
 * * **As varreduras**, agendadas (`CicloDoTrust`), cada corrida no `audit_log`.
 * * **O consumidor** dos sete tipos do critério 1 do KAM-097, com o
 *   `efeitoDeTrust`, sobre ligações do `kamba_app` (a marca de consumo e os
 *   sinais sob a RLS do tenant do envelope). As subscrições estão declaradas em
 *   `registry/trust.yaml`.
 *
 * O aviso de uma sanção ao dono é o mesmo caso do aviso da fila, abaixo: sem
 * agregador nem telefone em claro, levanta, e o efeito fica por reaplicar.
 *
 * ## A confiança gradual corre aqui também (KAM-203)
 *
 * O recálculo do nível de cada tenant (`@kamba/core-ts/confianca`, KAM-096) em
 * quatro sítios, todos neste processo: a volta diária e a varredura das
 * descidas (`CicloDaConfianca`, que a casca agenda), o `order.delivered` depois
 * de o consumidor de T&S o consumir (`depoisDoTrust`), e cada aprovação que
 * passa pela porta (`OnboardingsQueRecalculam`). O nome do consumidor que marca
 * a independência é o da subscrição (`SUBSCRICAO_DO_TRUST`), e não um literal.
 *
 * ## O off-boarding corre aqui (KAM-210)
 *
 * As três fases do encerramento deste lado que correm sem pedido — o canal, os
 * pendentes e a revogação; o pedido corre-o quem o recebe — correm num ciclo
 * agendado, como `kamba_batch` (`CicloDoOffboarding`). As métricas dele contam as
 * **sete** fases, lidas da base, e são as do alerta da fase parada
 * (`infra/compose/prometheus/regras/kamba-offboarding.yml`). As três do lado dos
 * dados correm pelo `correr_volta` do `kamba_core.offboarding.processo`, que
 * ainda não tem processo que o chame (credor KAM-218).
 *
 * **A Meta está ligada desde o KAM-218** (`portasDoOffboarding`): o
 * `CanalDaMetaPelaGraph` com o *token* de cada WABA lido do cofre
 * (`tokenDoWabaPeloCofre`, a `kek_token_cliente` e o ambiente que o lançador
 * do cofre enche, ADR-L002), pelo `proxy-saida`. **A revogação está ligada
 * desde o KAM-233** ao LiteLLM (a chave pelo alias) e ao Chatwoot (a conta
 * suspensa), na rede interna. Uma fase que precise de uma porta sem adaptador falha
 * pelo nome e fica parada, com alerta — nunca «feita» sem o lado de fora saber.
 * **Um LiteLLM sem base também**: um proxy que arranque sem a `kamba_litellm`
 * (a base dele desde o KAM-247) responde 500 ao `/key/list` (medido), e a fase
 * `revogacao` pára na chave.
 *
 * ## O aviso ao dono não sai deste processo, e é de propósito
 *
 * O aviso precisa do telefone registado em claro (`DadosPessoais`) e de um
 * agregador de SMS. **Nenhum dos dois existe em produção**: o agregador não está
 * escolhido (fundador, KAM-116), e o telefone cifrado do `onboarding_case` não
 * se decifra **neste** processo — tem decifrador desde o KAM-215, mas a KEK dele
 * (`kek_telefone_do_caso`) só a recebem o `onboarding-web` e o consumidor `dono`
 * (decisão do fundador de 2026-11-20), e o lote corre como `kamba_batch`. O duplo `FakeSmsProvider` não entra aqui — um
 * aviso «enviado» para lado nenhum resolvia o efeito e o dono nunca sabia.
 * O SMS do KAM-483 também sai daqui e não muda isto: o número é o que o dono deu para esse fim, com
 * a chave dele, e em produção não há envio.
 * O `AvisoSemVia` levanta `AvisoSemDestinoError`: a fase e o screening aplicam-se
 * (vêm antes), o efeito fica por reaplicar, e o ciclo di-lo em cada volta.
 */

import { LIGACOES_DE_UM_CONSUMIDOR_LEVE, LIMITES_DO_CONSUMO, healthz } from "@kamba/core-ts";
import {
  CicloDaActivacao,
  filaDoTeste,
  type MapaDeTratamentos,
  type ResultadoDoCicloDaActivacao,
} from "@kamba/core-ts/activacao";
import type { Logger } from "@kamba/core-ts/logger";
import {
  AuditoriaSql,
  AvisoSemDestinoError,
  abrirNomes,
  CicloDaFila,
  emitirNomeRevisto,
  EfeitosPorReaplicarSql,
  FERIADOS_POR_OMISSAO,
  LeitorDaFilaSql,
  MetricasDaRevisao,
  OnboardingsSql,
  RevisaoSql,
  ServicoDeRevisao,
  aprovacaoDoKyc,
  decisaoHumanaDeScreening,
  varrerAprovacoes,
  type Aviso,
  type AvisoAoDono,
  type Cifra,
  type ConjuntoSql,
  type DadosPessoais,
  type DocumentosDaRevisao,
  type EfeitosPorReaplicar,
  type MotivoPublico,
  type Relogio,
  type ResultadoDaAbertura,
  type ResultadoDoCiclo,
  type ViaDoAviso,
} from "@kamba/core-ts/revisao";
import type { AprovacaoDoKyc } from "@kamba/core-ts/kyc";
import {
  CicloDaConfianca,
  MetricasDaConfianca,
  RecalculoDaConfianca,
  SQL_NIVEL_DO_TENANT,
  type ResultadoDoCicloDaConfianca,
} from "@kamba/core-ts/confianca";
import { METRICAS, MaquinaNaBase, filasDe, type Envelope } from "@kamba/core-ts/eventos";
// Só os tipos: o `bullmq` e o `ioredis` carregam-se na casca, **depois** de a
// porta abrir (ver o `consumidorDoTrust`).
import type { criarTrabalhadores, Trabalhadores } from "@kamba/core-ts/eventos/trabalhador_bullmq";
import {
  CicloDoProvisionamento,
  METRICAS as METRICAS_DA_SAGA,
  refDaChaveDoTenant,
  varrerProvisionamentos,
  type OpcoesDoCicloDoProvisionamento,
} from "@kamba/core-ts/provisioning";
import { CONSUMIDOR_DO_PAINEL, efeitoDoPainel } from "@kamba/core-ts/resposta";
import { EscritorSql, LeitorSql, politicaCorrente, type EscritorDeDecisoes } from "@kamba/core-ts/screening";
import { isAmbiente } from "@kamba/core-ts/secrets";
import { estadoDaCorrelacao, type EstadoDaCorrelacao } from "@kamba/core-ts/identity";
import { METRICAS_DA_COEXISTENCIA } from "@kamba/core-ts/coexistencia";
import { METRICAS_DA_GUARDA, comTenant } from "@kamba/core-ts/tenant_guard";
import {
  CANAL_SEM_ADAPTADOR,
  CONFERIDA_NO_PAINEL,
  CanalDaMetaPelaGraph,
  ChaveDoLlmPeloProxy,
  CicloDoOffboarding,
  INTERVALO_DO_OFFBOARDING_POR_OMISSAO_MS,
  MetricasDoOffboarding,
  PURGA_SEM_ADAPTADOR,
  PortaSemAdaptadorError,
  REVOGACAO_SEM_ADAPTADOR,
  TELEFONES_SEM_ADAPTADOR,
  abrirPedido,
  canceladoEm,
  filaPelaValkey,
  provasConferidasNaBase,
  telefonesPeloCofre,
  tokenDoWabaPeloCofre,
  type PoolDaIdentidade,
  type PortaDosTelefones,
  type CofreDoToken,
  type PortasDaPurgaExterna,
  type PortasDoCiclo,
  type ResultadoDoCicloDoOffboarding,
  type RespostaDoPedido as RespostaDoPedidoDoLote,
} from "@kamba/core-ts/offboarding";
import { ArquivoDoChatwoot, apagarSegredosDoAtendimento, arquivarContaDoTenant } from "@kamba/core-ts/hnd";
import type { PoolDaInscricao } from "@kamba/core-ts/inscricao";
import { EnvKeyProvider, Identidade } from "@kamba/core-ts/identity";
import {
  criarStorageS3,
  lerConfig as lerConfigDoStorage,
  type CofreLeitor,
  type StorageProvider,
} from "@kamba/core-ts/storage";
import { GraphHttp, versaoDaGraph } from "@kamba/core-ts/onboarding";
import { ANFITRIAO_DA_GRAPH } from "@kamba/core-ts/outbound";
import { EnvSecretProvider, type CofreDaLigacao } from "@kamba/core-ts/secrets";
import {
  CONSUMIDOR_DE_TRUST,
  CicloDoTrust,
  EstadoDosTenantsSql,
  INTERVALO_DO_TRUST_POR_OMISSAO_MS,
  MetricasDoTrust,
  RepositorioDeTrustSql,
  ServicoDeTrust,
  efeitoDeTrust,
  type AvisoDeSancao,
  type ResultadoDoCicloDoTrust,
} from "@kamba/core-ts/trust";
import { ListaDeEspera, ListaSql, MetricasDaLista, type AvisoDaLista } from "@kamba/core-ts/capacidade";
import { gatesDoGuiaNaBase, type Conferencia, type VoltaDaSincronizacao, type VoltaDoPagamento } from "@kamba/core-ts/guia";
import {
  avisosPorSmsLigados,
  cifraDoContacto,
  MetricasDoSms,
  voltaDoSmsAoDono,
  type OpcoesDaVolta,
} from "@kamba/core-ts/avisos";
import type { VoltaDosModelos } from "@kamba/core-ts/modelos_da_meta";
import { projectarRestricao, type ConjuntoDoLote } from "@kamba/core-ts/qualidade";
import { anelDoPepper as anelDoPepperDoSms, envioEmProducao, fornecedorDeSms } from "@kamba/core-ts/sms";
import { MaquinaDeModos, prazoDaPausaLigado, voltaDaInactividade, voltaDasPassagens } from "@kamba/core-ts/modos";
import { filaDoGuia } from "@kamba/core-ts/revisao";
import { Hono } from "hono";
import pg from "pg";

import { SERVICE, VERSION } from "../meta.ts";
import { RevogacoesNaBase } from "../painel/revogacoes_sql.ts";
import { umaLinhaPorFalha } from "./falhas.ts";
import { comprovativoDoLote } from "./comprovativo.ts";
import type { LerCopia } from "../copia/contrato.ts";
import { AvisoDeSancaoPelaBase, AvisoPelaBase } from "./documentos/avisos.ts";
import { ASSINATURAS, AVISO_POR_DAR, ENTREGA, LIMPEZA, REGISTO_PARADO } from "./documentos/ciclo.ts";
import { montarDocumentos, type MontagemDosDocumentos, type PortasDosDocumentos } from "./documentos/montagem.ts";
import { CicloDoGuia, criarAppInterna, type ResultadoDoCicloDoGuia } from "./interno.ts";
import { saidaDoLote } from "./saida.ts";
import { SEM_DONO } from "./cofre.ts";
import { ORFAOS } from "./orfaos.ts";
import { APAGAMENTOS } from "./apagamentos.ts";
import { CONVERSAS_DO_ATENDIMENTO } from "./conversas.ts";
import { MENSALIDADE } from "./mensalidade.ts";
import { PAGAMENTOS } from "./pagamentos.ts";
import { ORCAMENTOS } from "./orcamentos.ts";
import { FOTOGRAFIAS_POR_APAGAR } from "./fotografias.ts";
import { PARTICOES } from "./particoes.ts";
import { LOJAS_PARADAS } from "./provisionamento.ts";
import { RELEITURA } from "./releitura.ts";
import { MODELOS_PARADOS, MODELO_POR_APROVAR } from "./modelos.ts";
import { ACTIVACAO_PARADA, DIVERGENCIAS_ABERTAS, NUMERO_POR_CONFIRMAR, NUMERO_POR_REGISTAR, PAGAMENTO_POR_FECHAR, RETIDOS, SINCRONIZACAO_POR_ACABAR, SINCRONIZACAO_POR_PEDIR, SUSPENSAS } from "./retidos.ts";

/** As variáveis que o processo lê. Nenhuma outra. */
export const VARIAVEIS_DO_LOTE = {
  ambiente: "KAMBA_AMBIENTE",
  /** A cadeia de ligação do `kamba_batch`. A palavra-passe vem do cofre (KAM-010). */
  lote: "KAMBA_LOTE_DB_URL",
  /**
   * A do `kamba_app`: as leituras que só a aplicação faz (o catálogo e o teste da
   * activação, KAM-202) e os consumidores de eventos. A decisão humana de
   * screening deixou de passar por aqui (KAM-202, critério 6).
   */
  app: "KAMBA_LOTE_APP_DB_URL",
  porta: "LOTE_PORT",
  intervalo: "LOTE_INTERVALO_MS",
  /** A fila de eventos (Valkey), de onde o consumidor de T&S lê (KAM-200). */
  fila: "KAMBA_QUEUE_URL",
  /** O intervalo das varreduras de T&S. */
  intervaloDoTrust: "LOTE_TRUST_INTERVALO_MS",
  /** O intervalo do ciclo do off-boarding (KAM-210). */
  intervaloDoOffboarding: "LOTE_OFFBOARDING_INTERVALO_MS",
  /** O dia em que a amostragem das aprovações automáticas começou (`AAAA-MM-DD`). */
  amostragem: "ONBOARDING_LOTE_AMOSTRAGEM_DESDE",
  /**
   * A porta da rota interna do guia (KAM-239). **Sem ela, a rota não se serve**:
   * o guia do `onboarding-web` fica sem lote, e em `prod` ele recusa montá-lo.
   * Nunca a das métricas.
   */
  portaInterna: "LOTE_INTERNO_PORT",
  /**
   * O anfitrião onde a rota interna escuta. `127.0.0.1` por omissão; no compose,
   * um nome que só a rede `app` resolve, para que ela não escute fora dela.
   */
  anfitriaoInterno: "LOTE_INTERNO_HOST",
  /** A origem pública do `onboarding-web`, para a ligação do convite da lista. */
  origem: "ONBOARDING_ORIGEM",
  /**
   * O interruptor da correlação entre tenants (KAM-208, D1): `ligada` liga a
   * varredura `compradores_do_dono`; em `prod` está trancado no código.
   */
  correlacao: "KAMBA_CORRELACAO_ENTRE_TENANTS",
} as const;

/** A rota interna do guia, quando configurada. */
export interface ConfiguracaoDaRotaInterna {
  readonly porta: number;
  readonly anfitriao: string;
  readonly origem: string;
}

/**
 * A subscrição do consumidor de T&S, **uma vez**: o consumidor corre com ela, e
 * o recálculo da confiança lê dela o nome que marca a independência (KAM-203,
 * critério 5). Dois literais eram dois sítios a mudar, e um esquecido deixava
 * o recálculo a perguntar por marcas de um consumidor que não existe — com
 * todos os pedidos `por_avaliar`, e ninguém a subir.
 */
export const SUBSCRICAO_DO_TRUST = { consumer: CONSUMIDOR_DE_TRUST, exigeOrdem: true } as const;

/**
 * A subscrição do consumidor da resposta do AGR no painel (KAM-224). Sem ordem:
 * o `agent.replied` não transita estado nenhum, e cada resposta é uma linha.
 */
export const SUBSCRICAO_DO_PAINEL = { consumer: CONSUMIDOR_DO_PAINEL, exigeOrdem: false } as const;

/** A porta da sonda e das métricas do processo de lote. */
export const PORTA_POR_OMISSAO = 3014;

/** Uma volta por minuto: o alerta dos 80% é de um prazo em dias úteis. */
export const INTERVALO_POR_OMISSAO_MS = 60_000;

/** O intervalo da volta das 24 h dos modos (KAM-343, decisão 4A do fundador): 15 min. */
export const INTERVALO_DAS_24H_MS = 15 * 60_000;

/** O nome do papel de cada ligação, como o `current_user` o devolve. */
export const PAPEIS_DO_LOTE = { lote: "kamba_batch", app: "kamba_app" } as const;

export interface ConfiguracaoDoLote {
  readonly ambiente: "dev" | "staging" | "prod";
  readonly urlDoLote: string;
  readonly urlDaApp: string;
  readonly porta: number;
  readonly intervaloMs: number;
  readonly inicioDaAmostragem: Date | null;
  readonly urlDaFila: string;
  readonly intervaloDoTrustMs: number;
  readonly intervaloDoOffboardingMs: number;
  /** A rota interna do guia (KAM-239), ou `null` sem a porta. */
  readonly interno: ConfiguracaoDaRotaInterna | null;
  /** O interruptor do KAM-208, já com a tranca de `prod` aplicada. */
  readonly correlacao: EstadoDaCorrelacao;
}

/**
 * Falta uma variável de que o processo precisa para arrancar. **O valor nunca
 * entra na mensagem**: é uma cadeia de ligação com palavra-passe.
 */
export class ConfiguracaoDoLoteError extends Error {
  override readonly name = "ConfiguracaoDoLoteError";
  readonly variavel: string;

  constructor(variavel: string, motivo: "em_falta" | "invalida") {
    super(
      motivo === "em_falta"
        ? `${variavel} em falta: o processo de lote do onboarding nao arranca sem as credenciais de lote`
        : `${variavel} invalida`,
    );
    this.variavel = variavel;
  }
}

type Ambiente = Readonly<Record<string, string | undefined>>;

function exigir(env: Ambiente, nome: string): string {
  const valor = (env[nome] ?? "").trim();
  if (valor === "") throw new ConfiguracaoDoLoteError(nome, "em_falta");
  return valor;
}

function inteiro(env: Ambiente, nome: string, omissao: number, minimo: number, maximo: number): number {
  const bruto = (env[nome] ?? "").trim();
  if (bruto === "") return omissao;
  const n = Number(bruto);
  if (!Number.isInteger(n) || n < minimo || n > maximo) throw new ConfiguracaoDoLoteError(nome, "invalida");
  return n;
}

/**
 * A configuração do processo. **Em `prod` arranca** — é a diferença para o
 * `server.ts` do `onboarding-web`, que recusa `prod` por correr sobre
 * repositórios em memória — e em nenhum ambiente arranca sem as duas
 * credenciais: uma fila sem base não é uma fila vazia, é um processo verde que
 * não faz nada.
 */
export function lerConfiguracao(env: Ambiente): ConfiguracaoDoLote {
  const ambiente = exigir(env, VARIAVEIS_DO_LOTE.ambiente);
  if (!isAmbiente(ambiente)) throw new ConfiguracaoDoLoteError(VARIAVEIS_DO_LOTE.ambiente, "invalida");
  const urlDoLote = exigir(env, VARIAVEIS_DO_LOTE.lote);
  const urlDaApp = exigir(env, VARIAVEIS_DO_LOTE.app);
  // **Obrigatória**, como as credenciais: sem a fila o consumidor de T&S não
  // consome, e um processo verde que não consome é o defeito do KAM-187.
  const urlDaFila = exigir(env, VARIAVEIS_DO_LOTE.fila);
  const porta = inteiro(env, VARIAVEIS_DO_LOTE.porta, PORTA_POR_OMISSAO, 1, 65_535);
  const intervaloMs = inteiro(env, VARIAVEIS_DO_LOTE.intervalo, INTERVALO_POR_OMISSAO_MS, 1_000, 86_400_000);
  const intervaloDoTrustMs = inteiro(
    env,
    VARIAVEIS_DO_LOTE.intervaloDoTrust,
    INTERVALO_DO_TRUST_POR_OMISSAO_MS,
    1_000,
    86_400_000,
  );
  const intervaloDoOffboardingMs = inteiro(
    env,
    VARIAVEIS_DO_LOTE.intervaloDoOffboarding,
    INTERVALO_DO_OFFBOARDING_POR_OMISSAO_MS,
    1_000,
    86_400_000,
  );
  const bruto = (env[VARIAVEIS_DO_LOTE.amostragem] ?? "").trim();
  let inicioDaAmostragem: Date | null = null;
  if (bruto !== "") {
    // Um dia, e só um dia: `2026-02-30` passava num `new Date` e virava março.
    if (!/^\d{4}-\d{2}-\d{2}$/.test(bruto)) throw new ConfiguracaoDoLoteError(VARIAVEIS_DO_LOTE.amostragem, "invalida");
    const dia = new Date(`${bruto}T00:00:00Z`);
    if (Number.isNaN(dia.getTime()) || dia.toISOString().slice(0, 10) !== bruto) {
      throw new ConfiguracaoDoLoteError(VARIAVEIS_DO_LOTE.amostragem, "invalida");
    }
    inicioDaAmostragem = dia;
  }
  // A rota interna do guia, só com a porta; e então a origem é obrigatória — um
  // convite sem origem era uma ligação para lado nenhum. A porta das métricas
  // não serve: a rota interna não pode estar onde o Prometheus lê.
  let interno: ConfiguracaoDaRotaInterna | null = null;
  if ((env[VARIAVEIS_DO_LOTE.portaInterna] ?? "").trim() !== "") {
    const portaInterna = inteiro(env, VARIAVEIS_DO_LOTE.portaInterna, 0, 1, 65_535);
    if (portaInterna === porta) throw new ConfiguracaoDoLoteError(VARIAVEIS_DO_LOTE.portaInterna, "invalida");
    const origem = exigir(env, VARIAVEIS_DO_LOTE.origem);
    if (!/^https?:\/\/[^\s/]+$/.test(origem)) throw new ConfiguracaoDoLoteError(VARIAVEIS_DO_LOTE.origem, "invalida");
    const anfitriao = (env[VARIAVEIS_DO_LOTE.anfitriaoInterno] ?? "").trim() || "127.0.0.1";
    interno = { porta: portaInterna, anfitriao, origem };
  }
  return {
    ambiente,
    urlDoLote,
    urlDaApp,
    porta,
    intervaloMs,
    inicioDaAmostragem,
    urlDaFila,
    intervaloDoTrustMs,
    intervaloDoOffboardingMs,
    interno,
    correlacao: estadoDaCorrelacao(ambiente, env[VARIAVEIS_DO_LOTE.correlacao]),
  };
}

/** As variáveis da revogação (KAM-233). A base de cada um, na rede interna. */
export const VARIAVEIS_DA_REVOGACAO = {
  litellm: "KAMBA_LLM_PROXY_URL",
  chatwoot: "KAMBA_CHATWOOT_URL",
} as const;

/**
 * As portas do off-boarding deste processo (KAM-218, critério 3; KAM-233,
 * critério 2): a Meta, o LiteLLM e o Chatwoot ligados.
 *
 * **A revogação** (decisão do fundador de 2026-11-21, Q1 = A): a chave do
 * tenant apaga-se no proxy pelo alias, com a `litellm_master_key`, e a conta do
 * Chatwoot do tenant suspende-se pela Platform API, com o
 * `chatwoot_platform_token` — as duas pelo cofre, lidas **a cada chamada**, como
 * o *token* do WABA, para que uma rotação não peça reinício. A conta lê-se da
 * `handoff_accounts` pela ligação do lote (`arquivarContaDoTenant`, a mesma
 * função do `archiveAccount` do `HandoffProvider`). Sem a base de um deles no
 * ambiente, essa porta fica sem adaptador e a fase pára nela, com alerta. A
 * *inbox* continua sem adaptador, e só se chama quando a saga a registou. **As sessões do painel**
 * cortam-se na `platform.painel_revogacao` da `0084` (KAM-236), pela ligação do
 * `kamba_app` e sob a RLS do tenant que sai (`RevogacoesNaBase`, a mesma do
 * painel): o `kamba_batch` não tem `INSERT` nela.
 *
 * O *token* de cada WABA lê-se do cofre a cada fase (`tokenDoWabaPeloCofre`),
 * pela ligação do lote — a leitura da `tenant_channels` não tem tenant do
 * pedido, e o leitor recusa um WABA de dois tenants. A Graph é a do KAM-016
 * (`GraphHttp`), só com as duas operações que o adaptador usa: o `app_id` e o
 * `app_secret` servem a troca do *code*, que não corre neste processo, e por isso
 * vão vazios — o tipo `Pick` impede de a chamar.
 *
 * **O resto da purga** (KAM-332, critério 6): a conta do Chatwoot apaga-se pela
 * mesma Platform API e o mesmo *token*, e os trabalhos do tenant saem da fila da
 * `KAMBA_QUEUE_URL`. Sem a base ou a fila no ambiente, a unidade fica sem
 * adaptador: falha, e a purga do lado dos dados espera por ela.
 */
export function portasDoOffboarding(o: {
  readonly lote: ConjuntoSql;
  readonly ambiente: "dev" | "staging" | "prod";
  readonly env: Ambiente;
  /** O cofre. Por omissão, o do ambiente do processo (ADR-L002). */
  readonly cofre?: CofreDoToken;
  /** O `fetch` da Graph. Porta para os ensaios. */
  readonly buscar?: typeof fetch;
  /** O cofre dos segredos do atendimento (KAM-448). */
  readonly atendimento?: Pick<CofreDaLigacao, "apagar"> | null;
  /** O cofre das chaves do modelo (KAM-537): a cópia sai com a chave, senão toda a loja encerrada deixava um segredo sem loja. */
  readonly chavesDoLlm?: Pick<CofreDaLigacao, "apagar"> | null;
  /** Os telefones para a exportação (KAM-233). Sem ela, o fecho dos `pendentes` pára. */
  readonly telefones?: PortaDosTelefones;
  /** As ligações do `kamba_app`, para o corte das sessões do painel. Sem elas, o passo pára. */
  readonly app?: PoolDaInscricao;
}): PortasDoCiclo {
  const graph: Pick<GraphHttp, "subscrever" | "anularSubscricao"> = new GraphHttp({
    base: ANFITRIAO_DA_GRAPH,
    versao: versaoDaGraph(o.env),
    appId: "",
    appSecret: "",
    ...(o.buscar === undefined ? {} : { buscar: o.buscar }),
  });
  const cofre = o.cofre ?? new EnvSecretProvider({ ambiente: o.ambiente, env: o.env as NodeJS.ProcessEnv });
  const buscar = o.buscar === undefined ? {} : { buscar: o.buscar };
  const baseDoLlm = (o.env[VARIAVEIS_DA_REVOGACAO.litellm] ?? "").trim();
  const baseDoChatwoot = (o.env[VARIAVEIS_DA_REVOGACAO.chatwoot] ?? "").trim();
  const proxy = async () =>
    new ChaveDoLlmPeloProxy({ base: baseDoLlm, chaveMestra: await cofre.get("litellm_master_key"), ...buscar });
  const chatwoot = async () =>
    new ArquivoDoChatwoot({ base: baseDoChatwoot, tokenDaPlataforma: await cofre.get("chatwoot_platform_token"), ...buscar });
  const urlDaFila = (o.env[VARIAVEIS_DO_LOTE.fila] ?? "").trim();
  return {
    canal: new CanalDaMetaPelaGraph(graph, tokenDoWabaPeloCofre({ bd: o.lote, cofre })),
    telefones: o.telefones ?? TELEFONES_SEM_ADAPTADOR,
    revogacao: {
      ...REVOGACAO_SEM_ADAPTADOR,
      chaveDeLlm:
        baseDoLlm === ""
          ? REVOGACAO_SEM_ADAPTADOR.chaveDeLlm
          : {
              // Se o cofre falhar a fase segue: a cópia já não abre nada, e travá-la aqui deixava as sessões e os canais por cortar.
              // Fica como recurso sem loja, com alerta na noite seguinte ao fim da fase.
              revogarDoTenant: async (tenantId) => {
                const desfecho = await (await proxy()).revogarDoTenant(tenantId);
                await o.chavesDoLlm?.apagar(refDaChaveDoTenant(tenantId)).catch(() => undefined);
                return desfecho;
              },
            },
      contaDeAtendimento:
        baseDoChatwoot === ""
          ? REVOGACAO_SEM_ADAPTADOR.contaDeAtendimento
          : {
              archiveAccount: async (tenantId) =>
                arquivarContaDoTenant({
                  bd: o.lote,
                  arquivo: new ArquivoDoChatwoot({
                    base: baseDoChatwoot,
                    tokenDaPlataforma: await cofre.get("chatwoot_platform_token"),
                    ...buscar,
                  }),
                  tenantId,
                  provedor: "chatwoot",
                }),
            },
      sessoesDoPainel: o.app === undefined ? REVOGACAO_SEM_ADAPTADOR.sessoesDoPainel : new RevogacoesNaBase(o.app),
    },
    purga: {
      chatwoot:
        baseDoChatwoot === ""
          ? PURGA_SEM_ADAPTADOR.chatwoot
          : {
              apagarConta: async (accountId) => (await chatwoot()).apagarConta(accountId),
              esperarQueDesapareca: async (accountId) => (await chatwoot()).esperarQueDesapareca(accountId),
            },
      fila: urlDaFila === "" ? PURGA_SEM_ADAPTADOR.fila : filaPelaValkey(urlDaFila),
      segredos: segredosNaPurga(o.atendimento ?? null, o.ambiente),
    },
  };
}

/**
 * Os segredos do atendimento na purga (KAM-448). **Sem o cofre, em `prod` uma loja
 * com conta não se dá por purgada**: ficavam lá os segredos dela e ninguém o dizia.
 * Fora de `prod` a loja de ensaio tem-nos no ambiente, e não há o que apagar.
 */
export function segredosNaPurga(
  cofre: Pick<CofreDaLigacao, "apagar"> | null,
  ambiente: "dev" | "staging" | "prod",
): PortasDaPurgaExterna["segredos"] {
  return {
    apagarDoTenant: async (tenantId, temConta) => {
      if (cofre !== null) return apagarSegredosDoAtendimento(cofre, tenantId);
      if (ambiente === "prod" && temConta) return PURGA_SEM_ADAPTADOR.segredos.apagarDoTenant(tenantId, temConta);
    },
  };
}

/** A cadeia de ligação do `kamba_identity`, para os telefones da exportação (KAM-233). */
export const VARIAVEL_DA_IDENTIDADE_DO_LOTE = "KAMBA_LOTE_IDENTITY_DB_URL";

/**
 * Os telefones para a exportação do off-boarding (KAM-233; decisões do fundador
 * de 2026-11-21, Q2 = B, e de 2026-11-22, Q2b = A): o cofre de contactos como
 * `kamba_identity`, com a `kek_contact_dek` e **só** o `lerEndpoints` (o
 * arranque confere só a KEK, como o COM do KAM-206), e o STO do tenant com o
 * par de credenciais e o destino ADR-008 do ambiente — os mesmos do
 * `offboarding-dados`, que lê o objecto.
 *
 * **O papel confere-se antes**: uma `KAMBA_LOTE_IDENTITY_DB_URL` com outro papel
 * decifrava sob uma RLS que não é a do cofre. Uma falha aqui **não** derruba o
 * processo de lote — a casca regista-a e monta os telefones sem adaptador, e o
 * fecho dos `pendentes` pára nele, com alerta.
 */
export async function telefonesDoLote(o: {
  readonly identidades: PoolDaIdentidade & { query<T>(sql: string): Promise<{ readonly rows: readonly T[] }> };
  readonly ambiente: "dev" | "staging" | "prod";
  readonly env: Ambiente;
  /** O cofre. Por omissão, o do ambiente do processo (ADR-L002). */
  readonly cofre?: CofreLeitor;
  /** Portas para os ensaios. */
  readonly identidade?: Pick<Identidade, "lerEndpoints">;
  readonly armazenamento?: StorageProvider;
}): Promise<PortaDosTelefones> {
  const papel = await o.identidades.query<{ papel: string }>("SELECT current_user::text AS papel");
  if (papel.rows[0]?.papel !== "kamba_identity") {
    throw new PapelErradoError(VARIAVEL_DA_IDENTIDADE_DO_LOTE, "kamba_identity");
  }
  const env = o.env as NodeJS.ProcessEnv;
  const identidade =
    o.identidade ??
    (await Identidade.arrancar({ chaves: new EnvKeyProvider({ ambiente: o.ambiente, env }), env, soLeEndpoints: true }));
  const armazenamento =
    o.armazenamento ??
    criarStorageS3({
      config: lerConfigDoStorage({ ambiente: o.ambiente, env }),
      secrets: o.cofre ?? new EnvSecretProvider({ ambiente: o.ambiente, env }),
    });
  return telefonesPeloCofre({ pool: o.identidades, identidade, armazenamento });
}

/** O armazenamento do lote, com a credencial que lê. Levanta sem a configuração dele. */
export function armazenamentoDoLote(o: { readonly ambiente: "dev" | "staging" | "prod"; readonly env: Ambiente; readonly tempoLimiteMs?: number }): StorageProvider {
  const env = o.env as NodeJS.ProcessEnv;
  return criarStorageS3({
    config: lerConfigDoStorage({ ambiente: o.ambiente, env }),
    secrets: new EnvSecretProvider({ ambiente: o.ambiente, env }),
    ...(o.tempoLimiteMs === undefined ? {} : { tempoLimiteMs: o.tempoLimiteMs }),
  });
}

/** Uma ligação que não é do papel que a variável promete. */
export class PapelErradoError extends Error {
  override readonly name = "PapelErradoError";
  readonly esperado: string;

  constructor(variavel: string, esperado: string) {
    // O papel obtido **não** sai: uma cadeia trocada pode ser a do dono da base,
    // e o nome dele não tem de ir parar ao registo.
    super(`${variavel} nao e do papel ${esperado}: o processo de lote nao arranca com outro papel`);
    this.esperado = esperado;
  }
}

/**
 * **Cada ligação é do papel que diz ser.** Uma `KAMBA_LOTE_DB_URL` com o dono da
 * base corria a fila sem o papel auditado — e o `BYPASSRLS` do `kamba_batch` é
 * aceitável **porque** é auditado; o de outro papel não é. E uma
 * `KAMBA_LOTE_APP_DB_URL` com o `kamba_batch` gravava o screening sem a RLS que
 * a guarda. O arranque recusa as duas trocas.
 */
export async function verificarPapeis(lote: ConjuntoSql, app: ConjuntoSql): Promise<void> {
  for (const [ligacao, variavel, esperado] of [
    [lote, VARIAVEIS_DO_LOTE.lote, PAPEIS_DO_LOTE.lote],
    [app, VARIAVEIS_DO_LOTE.app, PAPEIS_DO_LOTE.app],
  ] as const) {
    const r = await ligacao.query<{ papel: string }>("SELECT current_user::text AS papel");
    if (r.rows[0]?.papel !== esperado) throw new PapelErradoError(variavel, esperado);
  }
}

/**
 * O aviso ao dono, **sem via**. Ver a nota do módulo: levanta sempre, e o
 * efeito fica por reaplicar até haver agregador e telefone em claro.
 */
export class AvisoSemVia implements AvisoAoDono {
  async avisar(pedido: {
    readonly onboardingId: string;
    readonly via: ViaDoAviso;
    readonly aviso: Aviso;
    readonly motivoPublico: MotivoPublico | null;
  }): Promise<void> {
    throw new AvisoSemDestinoError(pedido.via);
  }
}

/** O que o lote nunca faz: decidir com nota, ler um dado pessoal, abrir um documento. */
export class OperacaoForaDoLoteError extends Error {
  override readonly name = "OperacaoForaDoLoteError";

  constructor(operacao: string) {
    super(`${operacao} nao corre no processo de lote: e de quem decide na consola por chave`);
  }
}

const SEM_CIFRA: Cifra = {
  cifrar: async () => {
    throw new OperacaoForaDoLoteError("cifrar a nota do revisor");
  },
  decifrar: async () => {
    throw new OperacaoForaDoLoteError("decifrar a nota do revisor");
  },
};

const SEM_DADOS: DadosPessoais = {
  ler: async () => {
    throw new OperacaoForaDoLoteError("ler um dado pessoal");
  },
};

const SEM_DOCUMENTOS: DocumentosDaRevisao = {
  url: async () => {
    throw new OperacaoForaDoLoteError("abrir um documento");
  },
};

/**
 * O escritor da decisão humana de screening: `kamba_batch`, dentro do
 * `comTenant` do tenant da linha, e **idempotente**.
 *
 * **O `kamba_batch` e não o `kamba_app`** (KAM-202, critério 6, decisão do
 * fundador de 2026-11-20): a base só aceita a `origem = 'humano'` do papel do
 * lote (*trigger* `screening_decision_humano_so_do_lote`). Era a aplicação que a
 * gravava, e uma linha `humano`/`permitida` levanta qualquer recusa de produto
 * no `assertPublishable` e na base — um defeito da aplicação podia publicar o que
 * a fila nunca aprovou.
 *
 * A idempotência é deste adaptador e não do `EscritorSql`, e é medida: a
 * `screening_decision` é *append-only* e sem unicidade sobre a chave, e o
 * `reaplicarEfeitos` corre o screening em **cada** volta enquanto o aviso (que
 * vem depois) falhar. Sem isto, um caso `categoria` aprovado ganhava uma linha
 * `humano`/`permitida` por minuto. Uma linha igual à última da chave — mesma
 * decisão, mesma origem — não se repete; uma diferente (o recurso que inverte a
 * primeira, ou uma decisão do motor pelo meio) grava-se.
 */
export function escritorHumanoDeScreening(lote: ConjuntoSql): EscritorDeDecisoes {
  return {
    async gravar(linha) {
      const ligacao = await lote.connect();
      let estragada: Error | undefined;
      try {
        // A `ligacao` e não o cliente que o `comTenant` entrega: são o mesmo
        // objecto, e o tipo do `tenant_guard` só promete `Promise<unknown>`.
        await comTenant(ligacao, linha.tenantId, async () => {
          const ultima = (
            await new LeitorSql(ligacao).decisoes({
              tenantId: linha.tenantId,
              sujeitoTipo: linha.sujeitoTipo,
              sujeitoRef: linha.sujeitoRef,
              versaoPolitica: linha.versaoPolitica,
              conteudoSha256: linha.conteudoSha256,
            })
          ).at(-1);
          if (ultima !== undefined && ultima.origem === linha.origem && ultima.decisao === linha.decisao) return;
          await new EscritorSql(ligacao).gravar(linha);
          // KAM-503: o dono sabe-o pelo assistente. Na mesma transacção: sem o aviso a decisão não fica, e a volta seguinte repete as duas.
          if (linha.sujeitoTipo === "produto") {
            await emitirNomeRevisto(ligacao, { tenantId: linha.tenantId, sku: linha.sujeitoRef, decisao: linha.decisao });
          }
        });
      } catch (erro) {
        // O `comTenant` engole uma falha do `ROLLBACK`, e então não se sabe se
        // a transacção ficou fechada: a ligação devolve-se **com** o erro, e o
        // `pg` descarta-a em vez de a dar ao próximo (achado 9 da revisão
        // adversarial).
        estragada = erro instanceof Error ? erro : new Error("escrita do screening falhou");
        throw erro;
      } finally {
        ligacao.release(estragada);
      }
    },
  };
}

/**
 * A lista de efeitos por reaplicar do processo: a coluna
 * `review_case.efeito_pendente_at` da revisão `0053`, como `kamba_batch`.
 * **Sobrevive a um reinício** (critério 2), e é a mesma que a consola marca
 * quando tiver o serviço montado sobre a base.
 */
export function efeitosDoLote(lote: ConjuntoSql, opcoes: { readonly carenciaMs?: number } = {}): EfeitosPorReaplicar {
  return new EfeitosPorReaplicarSql(lote, opcoes);
}

/** Uma aprovação vem antes da loja: até a criação dela correr, não há a quem dar nível (KAM-530). */
export const SQL_LOJA_EXISTE = "SELECT 1 FROM platform.tenants WHERE id = $1";

/**
 * Os onboardings da fila, com o recálculo da confiança **depois** de cada
 * aprovação (KAM-203, critério 3).
 *
 * O `aprovar` é a porta por onde passam as aprovações deste processo — a
 * decisão humana da fila e o varrimento do ciclo, e o `k1_ok` do KYC do
 * `documentos/montagem.ts`, que se monta sobre o `aprovacaoDoKyc` daqui (KAM-531) —, e é a mesma transacção que emite o `tenant.approved`. **Quem
 * aprovar por outro `OnboardingsSql`** não passa por aqui: o nível nasce com a loja (KAM-530) ou na volta
 * diária, e até lá não cobra. Quando devolve `aprovado` a
 * transacção já confirmou, e o recálculo dá ao tenant o nível 0 antes de
 * qualquer cobrança: até ele correr não há nível, e sem nível o *trigger* da
 * cobrança recusa (KAM-096) — falha fechada, e nunca um tecto por omissão.
 *
 * **O `aoAprovar` não lança**: a aprovação já está feita, e uma falha do
 * recálculo não a pode fazer parecer recusada a quem a pediu. Quem o passa
 * conta e regista a falha; a volta diária repara-a.
 */
export class OnboardingsQueRecalculam extends OnboardingsSql {
  readonly #aoAprovar: (onboardingId: string) => Promise<void>;

  constructor(lote: ConjuntoSql, aoAprovar: (onboardingId: string) => Promise<void>) {
    super(lote);
    this.#aoAprovar = aoAprovar;
  }

  override async aprovar(
    id: string,
    evento: Parameters<OnboardingsSql["aprovar"]>[1],
    actor: string,
  ): ReturnType<OnboardingsSql["aprovar"]> {
    const r = await super.aprovar(id, evento, actor);
    if (r.estado === "aprovado") await this.#aoAprovar(id);
    return r;
  }
}

/**
 * O `depois` do consumidor de T&S (KAM-203, critério 2): o `order.delivered`,
 * já consumido, recalcula o tenant do evento. Corre **depois** do `COMMIT` do
 * consumo, numa ligação `kamba_batch` sua, e por isso vê a marca de consumo do
 * `order.paid` que dá a independência — que veio antes, na mesma partição.
 *
 * Uma falha **lança**: o BullMQ repete, a repetição chega como `duplicado`, e o
 * recálculo corre outra vez. A reentrega do mesmo evento recalcula outra vez e
 * não escreve nada, porque o recálculo é idempotente.
 */
export function depoisDoTrust(recalculo: Pick<RecalculoDaConfianca, "recalcular">) {
  return async (envelope: Envelope): Promise<void> => {
    if (envelope.tipo !== "order.delivered") return;
    await recalculo.recalcular(envelope.tenant_id, "entrega");
  };
}

export interface OpcoesDoProcesso {
  /** O conjunto de ligações do `kamba_batch`. */
  readonly lote: ConjuntoSql;
  /** O conjunto de ligações do `kamba_app`. */
  readonly app: ConjuntoSql;
  readonly efeitos: EfeitosPorReaplicar;
  readonly log: Pick<Logger, "warn">;
  readonly inicioDaAmostragem?: Date | null;
  readonly relogio?: Relogio;
  /** Quantos casos da triagem, e quantos efeitos, numa volta. */
  readonly limite?: number;
  /** As métricas de T&S. Por omissão, uma instância nova. */
  readonly metricasDoTrust?: MetricasDoTrust;
  /** O aviso de uma sanção. Por omissão, o que a escreve na base, para a volta dos documentos a mandar (KAM-540). */
  readonly avisoDeSancao?: AvisoDeSancao;
  /** O aviso ao dono de um registo (KAM-531). Por omissão, sem via. */
  readonly aviso?: AvisoAoDono;
  /** As métricas do recálculo da confiança. Por omissão, uma instância nova. */
  readonly metricasDaConfianca?: MetricasDaConfianca;
  /** KAM-676: escreve o limite do pago e por entregar. Por omissão, desligado. */
  readonly limitaPorEntregar?: boolean;
  /** As métricas do off-boarding. Por omissão, uma instância nova. */
  readonly metricasDoOffboarding?: MetricasDoOffboarding;
  /** As portas do off-boarding. Por omissão, as sem adaptador (ver a nota do módulo). */
  readonly portasDoOffboarding?: PortasDoCiclo;
  /** O cofre dos segredos do atendimento (KAM-448). */
  readonly atendimento?: Pick<CofreDaLigacao, "ler"> | null;
  /** O interruptor do KAM-208. Por omissão, `desligada`. */
  readonly correlacao?: EstadoDaCorrelacao;
  /**
   * O guia do ES (KAM-239): a origem pública do `onboarding-web`, para a ligação
   * do convite da lista. Sem ele, o processo não monta a lista, os *gates* nem a
   * volta do guia.
   */
  readonly guia?: { readonly origem: string };
  /** Confere os números ligados na volta do guia (KAM-541). `null` sem a chave do telefone. */
  readonly conferirNumeros?: (() => Promise<Conferencia>) | null;
  /** As mensagens-modelo de cada loja, na volta do guia (KAM-550). `null` com o interruptor desligado. */
  readonly tratarModelos?: (() => Promise<VoltaDosModelos>) | null;
  /** Pede e acaba a sincronização das lojas na volta do guia (KAM-543). */
  readonly sincronizarLojas?: () => Promise<VoltaDaSincronizacao>;
  /** Vigia o pagamento de cada loja à Meta (KAM-544). */
  readonly vigiarPagamentos?: () => Promise<VoltaDoPagamento>;
  /** O ambiente do gate de go-live (KAM-442). **Sem ele, é `prod`** e uma falta recusa. */
  readonly ambiente?: string | undefined;
  /** Só para os ensaios (KAM-513). O `arrancar` não o recebe: no processo, o mapa é o da imagem. */
  readonly mapa?: MapaDeTratamentos | undefined;
  /** A criação de lojas (KAM-530). Por omissão, desligada: conta quem espera e mais nada. */
  readonly provisionamento?: OpcoesDoCicloDoProvisionamento["portas"];
}

/**
 * O aviso do convite da lista **sem via**, e não levanta (KAM-239).
 *
 * O convite sai por SMS ou e-mail ao dono, e **nenhum dos dois tem adaptador**
 * (o agregador é do KAM-116, o canal do KAM-115). Levantar, como o `AvisoSemVia`
 * da fila, desfazia o convite e mandava o caso para o fim da fila em cada volta:
 * a cabeça rodava, e a fila deixava de ser FIFO. Assim, o convite fica, e o dono
 * que volta à página dentro das 48 h gasta-o ao carregar em «Ligar» (o `reserve`
 * aceita o convite vivo sem o código). O que falta diz-se numa linha por convite,
 * sem caso nem ligação, para que um convite por entregar se veja.
 *
 * **E não entrega** (`entrega: false`, KAM-254): a lista conta-o `por_entregar`
 * na métrica, e um convite destes que vence às 48 h manda o caso para o fim da
 * fila **sem gastar tentativa** — um dono que nunca soube do convite não é
 * abandonado por ele (decisão do fundador de 2026-11-24, A).
 *
 * **Com os documentos ligados, o convite sai por SMS** (KAM-538): a volta deles lê o
 * `convidado_em` e escreve o aviso `ligar_numero`, uma vez por convite. Esta porta fica
 * na mesma sem entregar: se o SMS saiu diz-se no aviso, e a lista não muda por isso (KAM-550).
 * Por isso a métrica conta-o `por_entregar`, e quem deixa passar o convite volta à fila sem gastar
 * tentativa, mesmo que o SMS tenha saído: mudar isso é mudar a decisão de 2026-11-24.
 */
export class AvisoDaListaSemVia implements AvisoDaLista {
  readonly #log: Pick<Logger, "warn">;
  readonly #porSms: boolean;
  readonly entrega = false;

  constructor(log: Pick<Logger, "warn">, porSms = false) {
    this.#log = log;
    this.#porSms = porSms;
  }

  async convidar(): Promise<void> {
    if (this.#porSms) return;
    this.#log.warn({ outcome: "lista_espera_convite_por_entregar" });
  }
}

/** O guia do lado do lote: o que a rota interna serve, e a volta dele. */
export interface GuiaDoLote {
  readonly lista: ListaDeEspera;
  readonly gates: ReturnType<typeof gatesDoGuiaNaBase>;
  readonly revisao: ReturnType<typeof filaDoGuia>;
  readonly ciclo: CicloDoGuia;
}

/** O processo montado: o ciclo, o serviço da fila e o gancho do KAM-092. */
export interface ProcessoDeLote {
  readonly servico: ServicoDeRevisao;
  readonly ciclo: CicloDaFila;
  /** O T&S do lado do lote: o efeito das decisões da fila e o `fecharEncerramentos`. */
  readonly trust: ServicoDeTrust;
  /** As varreduras de T&S, para a casca agendar (KAM-200, critério 2). */
  readonly cicloDoTrust: CicloDoTrust;
  readonly metricasDoTrust: MetricasDoTrust;
  /** O recálculo da confiança de um tenant (KAM-203), para o consumidor de T&S. */
  readonly recalculo: RecalculoDaConfianca;
  /** A volta diária e a varredura das descidas, para a casca agendar. */
  readonly cicloDaConfianca: CicloDaConfianca;
  readonly metricasDaConfianca: MetricasDaConfianca;
  /** As fases do encerramento deste lado, para a casca agendar (KAM-210, critério 1). */
  readonly cicloDoOffboarding: CicloDoOffboarding;
  readonly metricasDoOffboarding: MetricasDoOffboarding;
  /** A activação dos casos, para a casca agendar (KAM-202, critério 2). */
  readonly cicloDaActivacao: CicloDaActivacao;
  /** De um caso aprovado a uma loja, para a casca agendar (KAM-530). */
  readonly cicloDoProvisionamento: CicloDoProvisionamento;
  /**
   * **O ponto onde o KAM-092 chama o `amostrar`** sobre cada aprovação
   * automática, que é ele quem conhece (critério 4). Corre neste processo, com
   * as credenciais de lote, e devolve o caso `auditoria` aberto quando a
   * aprovação cai na amostra — `null` fora da janela, fora da fracção, ou sem
   * `inicioDaAmostragem`.
   */
  aprovacaoAutomatica(onboardingId: string, tenantId: string): Promise<ResultadoDaAbertura | null>;
  /**
   * **A porta do `k1_ok`** (KAM-092): o `aprovacao` das dependências do
   * `ServicoKyc`. Aprova pela porta da base (`platform.advance_case`, como
   * `kamba_batch` sob o `app.tenant_id` do caso) e, sem intervenção humana,
   * passa a aprovação ao `aprovacaoAutomatica` acima.
   */
  readonly aprovacaoDoKyc: AprovacaoDoKyc;
  /** O guia do ES (KAM-239), só com a origem dele; `null` sem ela. */
  readonly guia: GuiaDoLote | null;
}

/**
 * A fila sobre os adaptadores SQL. **Nenhum duplo em memória**: o repositório,
 * os onboardings, a auditoria, o leitor das métricas e o screening são SQL; o
 * que não é deste processo (cifra, dados pessoais, documentos) recusa em vez de
 * fingir, e o aviso levanta (ver a nota do módulo).
 */
export function montarProcesso(o: OpcoesDoProcesso): ProcessoDeLote {
  const metricasDaConfianca = o.metricasDaConfianca ?? new MetricasDaConfianca();
  const recalculo = new RecalculoDaConfianca({
    lote: o.lote,
    app: o.app,
    consumidorDeTrust: SUBSCRICAO_DO_TRUST.consumer,
    metricas: metricasDaConfianca,
    limitaPorEntregar: o.limitaPorEntregar === true,
    ...(o.relogio === undefined ? {} : { relogio: o.relogio }),
  });
  // O nível com que uma loja nasce (KAM-203). Chama-o a aprovação, se a linha da loja já existir, e a
  // criação dela (KAM-530), que é quando passa a existir.
  const darNivel = async (tenantId: string): Promise<void> => {
    try {
      if ((await o.lote.query(SQL_LOJA_EXISTE, [tenantId])).rows.length === 0) return;
      // **Só faz nascer.** A aprovação repete-se — a fila reaplica a decisão de
      // um caso já `aprovado` em cada volta enquanto o aviso ao dono não tiver
      // via —, e um recálculo por minuto e por caso só para dizer «sem mudança»
      // era tranca e duas ligações por nada (achado 5 da revisão adversarial).
      // Quem já tem nível é da volta diária e da varredura das descidas.
      if ((await o.lote.query(SQL_NIVEL_DO_TENANT, [tenantId])).rows.length > 0) return;
      await recalculo.recalcular(tenantId, "aprovacao");
    } catch {
      // A falha do recálculo já contou (`desfecho="falhou"`); só o nome do
      // passo vai para o registo, como no ciclo.
      o.log.warn({ outcome: "confianca_aprovacao_falhou" });
    }
  };
  const onboardings: OnboardingsSql = new OnboardingsQueRecalculam(o.lote, async (onboardingId) => {
    const ob = await onboardings.porId(onboardingId).catch(() => {
      o.log.warn({ outcome: "confianca_aprovacao_falhou" });
      return null;
    });
    if (ob !== null) await darNivel(ob.tenantId);
  });
  const metricasDoTrust = o.metricasDoTrust ?? new MetricasDoTrust();
  // O T&S propõe sanções **à** fila e a fila aplica as decisões **pelo** T&S: um
  // precisa do outro. A fila do T&S é o serviço de revisão, lido quando é
  // chamada — antes de ele existir não há proposta nenhuma a abrir.
  let revisao: ServicoDeRevisao | undefined;
  const trust = new ServicoDeTrust({
    repositorio: new RepositorioDeTrustSql(o.lote, "lote"),
    tenants: new EstadoDosTenantsSql(o.lote),
    aviso: o.avisoDeSancao ?? new AvisoDeSancaoPelaBase(o.lote),
    fila: {
      abrir: (p) => exigirRevisao(revisao).abrir(p),
      abrirRecurso: (casoId) => exigirRevisao(revisao).abrirRecurso(casoId),
    },
    contadores: metricasDoTrust,
    ...(o.relogio === undefined ? {} : { relogio: o.relogio }),
  });
  const servico = new ServicoDeRevisao({
    repositorio: new RevisaoSql(o.lote, { conjunto: o.lote }),
    onboardings,
    auditoria: new AuditoriaSql(o.lote),
    aviso: o.aviso ?? new AvisoSemVia(),
    // Só o motivo: o caso e o tipo não estão na *allowlist* do registo, e quem
    // quer saber qual é lê a fila.
    alerta: (motivo) => o.log.warn({ outcome: motivo }),
    cifra: SEM_CIFRA,
    dados: SEM_DADOS,
    documentos: SEM_DOCUMENTOS,
    // KAM-202, critério 6: o `humano` só o grava o `kamba_batch`.
    screening: decisaoHumanaDeScreening(escritorHumanoDeScreening(o.lote)),
    // A mesma lista que o ciclo reaplica: o serviço marca antes dos efeitos.
    efeitos: o.efeitos,
    // KAM-200, critério 9: decidir um caso `trust` ou `recurso` aplica a sanção.
    trust,
    inicioDaAmostragem: o.inicioDaAmostragem ?? null,
    ...(o.relogio === undefined ? {} : { relogio: o.relogio }),
  });
  revisao = servico;
  const cicloDoTrust = new CicloDoTrust({
    lote: o.lote,
    servico: trust,
    metricas: metricasDoTrust,
    ...(o.correlacao === undefined ? {} : { correlacao: o.correlacao }),
    ...(o.relogio === undefined ? {} : { relogio: o.relogio }),
  });
  const ciclo = new CicloDaFila({
    servico,
    leitor: new LeitorDaFilaSql(o.lote),
    efeitos: o.efeitos,
    feriados: FERIADOS_POR_OMISSAO,
    // KAM-201: aprova o que já pode ser aprovado e ninguém aprovou — a última
    // condição do agregador (o aceite) não chama a porta.
    aprovar: (limite) =>
      varrerAprovacoes({
        cliente: o.lote,
        onboardings,
        amostrar: (onboardingId, tenantId) => servico.amostrar(onboardingId, tenantId),
        limite,
      }),
    // KAM-215: o caso avança até `es_concluido` pela porta da base, como
    // `kamba_batch`, e é aí que sai o `tenant.provisioned`.
    provisionar: (limite) => varrerProvisionamentos({ lote: o.lote, limite }),
    // KAM-503: o COM não abre o caso de um nome que fica por rever, porque corre como `kamba_app`.
    nomes: (limite) => abrirNomes({ cliente: o.lote, servico, limite, versaoPolitica: politicaCorrente().versao }),
    ...(o.limite === undefined ? {} : { limite: o.limite }),
  });
  const aprovacaoAutomatica = (onboardingId: string, tenantId: string) =>
    ciclo.aprovacaoAutomatica(onboardingId, tenantId);
  const metricasDoOffboarding = o.metricasDoOffboarding ?? new MetricasDoOffboarding();
  const cicloDoOffboarding = new CicloDoOffboarding({
    lote: o.lote,
    portas: o.portasDoOffboarding ?? {
      canal: CANAL_SEM_ADAPTADOR,
      revogacao: REVOGACAO_SEM_ADAPTADOR,
      telefones: TELEFONES_SEM_ADAPTADOR,
      purga: PURGA_SEM_ADAPTADOR,
    },
    metricas: metricasDoOffboarding,
    ...(o.relogio === undefined ? {} : { relogio: o.relogio }),
  });
  // KAM-202: a activação no lote, com a fila do teste falhado sobre o serviço
  // da fila deste processo.
  const cicloDaActivacao = new CicloDaActivacao({
    lote: o.lote,
    app: o.app,
    fila: (maquina) => filaDoTeste(servico, maquina),
    // KAM-442: em `prod`, sem o gate de go-live a loja não se activa.
    ambiente: o.ambiente,
    mapa: o.mapa,
    // KAM-448: e sem a conta e os segredos do atendimento também não.
    atendimento: o.atendimento,
    ...(o.relogio === undefined ? {} : { relogio: o.relogio }),
  });
  // KAM-530: de um caso aprovado a uma loja.
  const cicloDoProvisionamento = new CicloDoProvisionamento({
    lote: o.lote,
    app: o.app,
    portas: o.provisionamento ?? "desligado",
    servico,
    aoNascer: darNivel,
    metricas: METRICAS_DA_SAGA,
  });
  // KAM-239: a lista sobre a base, os dois gates do guia e o `es_falhado` na
  // fila deste processo, todos como `kamba_batch`; e a volta que saiu do
  // `onboarding-web` (os 30 minutos e a lista).
  let guia: GuiaDoLote | null = null;
  if (o.guia !== undefined) {
    const lista = new ListaDeEspera({
      repositorio: new ListaSql(o.lote),
      aviso: new AvisoDaListaSemVia(o.log, o.aviso !== undefined),
      origem: o.guia.origem,
      metricas: new MetricasDaLista(),
      ...(o.relogio === undefined ? {} : { relogio: o.relogio }),
    });
    const revisao = filaDoGuia(servico, onboardings);
    guia = {
      lista,
      gates: gatesDoGuiaNaBase(o.lote),
      revisao,
      ciclo: new CicloDoGuia({ lote: o.lote, lista, revisao, conferir: o.conferirNumeros ?? undefined, sincronizar: o.sincronizarLojas, pagar: o.vigiarPagamentos, modelos: o.tratarModelos ?? undefined, ...(o.relogio === undefined ? {} : { relogio: o.relogio }) }),
    };
  }
  return {
    guia,
    servico,
    ciclo,
    trust,
    cicloDoTrust,
    metricasDoTrust,
    recalculo,
    cicloDaConfianca: new CicloDaConfianca({ lote: o.lote, recalculo }),
    metricasDaConfianca,
    cicloDoOffboarding,
    metricasDoOffboarding,
    cicloDaActivacao,
    cicloDoProvisionamento,
    aprovacaoAutomatica,
    aprovacaoDoKyc: aprovacaoDoKyc(onboardings, aprovacaoAutomatica),
  };
}

function exigirRevisao(s: ServicoDeRevisao | undefined): ServicoDeRevisao {
  if (s === undefined) throw new Error("a fila de revisao ainda nao esta montada");
  return s;
}

/**
 * **O consumidor de T&S** (KAM-200, critério 1): as dezasseis filas
 * `evt.trust.p<n>`, com o `efeitoDeTrust`, numa ligação `kamba_app` por entrega —
 * a marca de consumo e os sinais confirmam juntos, sob a RLS do tenant do
 * envelope. `exigeOrdem`, porque dois dos sete tipos são `payment.*` (a
 * restrição `evt_subscricoes_payment_exige_ordem` da `0005`).
 *
 * **E com a máquina de estados das encomendas** (`orders_mirror`, a do
 * consumidor de pagamentos do COM): o `consumir` exige-a para os `payment.*`,
 * que têm estado pretendido, e lança sem ela. T&S não transita nada, mas a
 * pré-condição é a mesma: um pagamento sobre uma encomenda que a réplica ainda
 * não tem **adia**, e sobre uma já paga vai ao efeito como excepção (KAM-050).
 *
 * Aqui, e não na casca, para que o *gate* 4 veja o nome, as filas, o papel e as
 * métricas com que ele nasce. **O `criar` é obrigatório**, e é o
 * `criarTrabalhadores` que a casca importa dinamicamente depois de abrir a
 * porta: carregar o `bullmq` e o `ioredis` numa montagem do Windows leva dezenas
 * de segundos, e à cabeça do módulo atrasava a sonda do `/healthz`.
 */
export function consumidorDoTrust(o: {
  readonly urlDaApp: string;
  readonly urlDaFila: string;
  readonly metricasDoTrust: MetricasDoTrust;
  /** O recálculo que o `order.delivered` corre depois do consumo (KAM-203). */
  readonly recalculo: Pick<RecalculoDaConfianca, "recalcular">;
  readonly log: Pick<Logger, "info">;
  readonly criar: typeof criarTrabalhadores;
}): Trabalhadores {
  return o.criar({
    ligar: async () => {
      const cliente = new pg.Client({
        connectionString: o.urlDaApp,
        ...LIMITES_DO_CONSUMO,
        application_name: "onboarding-lote:trust",
      });
      await cliente.connect();
      return cliente;
    },
    maximoDeLigacoes: LIGACOES_DE_UM_CONSUMIDOR_LEVE,
    subscricao: SUBSCRICAO_DO_TRUST,
    filas: filasDe(SUBSCRICAO_DO_TRUST.consumer),
    efeito: efeitoDeTrust({ contadores: o.metricasDoTrust }),
    depois: depoisDoTrust(o.recalculo),
    maquina: new MaquinaNaBase("orders_mirror"),
    metricas: METRICAS,
    url: o.urlDaFila,
    // Só o desfecho: o `event_id` e a fila não estão na *allowlist* do registo.
    log: (dados) => o.log.info({ outcome: `trust_${String(dados["desfecho"])}` }),
  });
}

/**
 * O consumidor da resposta do AGR de canal `painel` (KAM-224), como `kamba_app`.
 *
 * A decisão 1 do fundador de 2026-11-19 (bloco do KAM-217) põe a resposta a
 * voltar ao painel pelo canal `painel`. O efeito marca a linha da
 * `agent_replies` como entregue, uma vez, sob a RLS do tenant do envelope; a
 * rota que a mostra ao dono é a `OwnerPort` do **KAM-223**. Corre aqui, e não no
 * `server.ts`, porque o servidor recusa `prod` e este processo não.
 */
export function consumidorDoPainel(o: {
  readonly urlDaApp: string;
  readonly urlDaFila: string;
  readonly log: Pick<Logger, "info">;
  readonly criar: typeof criarTrabalhadores;
}): Trabalhadores {
  return o.criar({
    ligar: async () => {
      // Com prazo: uma linha trancada por outro parava a partição sem fim (KAM-462).
      const cliente = new pg.Client({
        connectionString: o.urlDaApp,
        ...LIMITES_DO_CONSUMO,
        application_name: "onboarding-lote:painel",
      });
      await cliente.connect();
      return cliente;
    },
    maximoDeLigacoes: LIGACOES_DE_UM_CONSUMIDOR_LEVE,
    subscricao: SUBSCRICAO_DO_PAINEL,
    filas: filasDe(SUBSCRICAO_DO_PAINEL.consumer),
    efeito: efeitoDoPainel({ aoTratar: (desfecho) => o.log.info({ outcome: `painel_${desfecho}` }) }),
    metricas: METRICAS,
    url: o.urlDaFila,
    log: (dados) => o.log.info({ outcome: `painel_consumo_${String(dados["desfecho"])}` }),
  });
}

/**
 * A linha de registo de uma volta. **Por nome de passo**, nunca pela mensagem do
 * erro (`../../../../packages/core-ts/src/revisao/ciclo.ts`).
 */
export function registarVolta(log: Pick<Logger, "info" | "error">, r: ResultadoDoCiclo): void {
  if (r.falhas.length === 0) log.info({ outcome: "ciclo_concluido" });
  else umaLinhaPorFalha(log, "ciclo_com_falhas", r.falhas);
}

/** A linha de registo de uma volta do off-boarding: pelo nome da fase, nunca pelo tenant. */
export function registarVoltaDoOffboarding(log: Pick<Logger, "info" | "error">, r: ResultadoDoCicloDoOffboarding): void {
  if (r.falhas.length === 0) log.info({ outcome: "offboarding_volta_concluida" });
  else umaLinhaPorFalha(log, "offboarding_volta_com_falhas", r.falhas);
}

/**
 * Uma volta da projecção do `restrito` dos canais no tenant (KAM-325), e a sua
 * linha de registo: em números, nunca pelo tenant. Uma volta que nem chegou a
 * listar diz-se pelo nome, e a seguinte corre.
 */
export async function voltaDaProjeccao(lote: ConjuntoDoLote, log: Pick<Logger, "info" | "error">): Promise<void> {
  try {
    const r = await projectarRestricao(lote);
    if (r.falhas.length === 0) log.info({ outcome: "projeccao_restrito_concluida" });
    else log.error({ outcome: "projeccao_restrito_com_falhas", error_code: "transicao_falhou" });
  } catch {
    log.error({ outcome: "projeccao_restrito_falhou", error_code: "projeccao_restrito_falhou" });
  }
}

/**
 * A máquina de modos do lote (KAM-327): só para o `sem_humano_24h`. Cada
 * transacção dela empresta uma ligação `kamba_app` e devolve-a no fim; emite o
 * `conversation.mode_changed` v3 pela omissão, com o `application_name` do
 * conjunto como produtor.
 */
export function maquinaDoLote(app: ConjuntoDoLote): MaquinaDeModos {
  return new MaquinaDeModos({
    comTenant: async (tenant, trabalho) => {
      const ligacao = await app.connect();
      let estragada: Error | undefined;
      try {
        return await comTenant(ligacao, tenant, () => trabalho(ligacao));
      } catch (erro) {
        estragada = erro instanceof Error ? erro : new Error("comTenant falhou");
        throw erro;
      } finally {
        // Uma ligação que falhou a meio não volta ao conjunto, como na projecção.
        ligacao.release(estragada);
      }
    },
  });
}

/**
 * Uma volta das 24 h dos modos (KAM-327, critério 9), e a sua linha de
 * registo: em números, nunca pelo tenant. Uma volta que nem chegou a listar
 * diz-se pelo nome, e a seguinte corre.
 */
export async function voltaDosModos(
  lote: ConjuntoDoLote,
  maquina: Pick<MaquinaDeModos, "pausarPorInactividade"> & Partial<Pick<MaquinaDeModos, "reactivarPausasVencidas">>,
  log: Pick<Logger, "info" | "error">,
  /** KAM-353, D1: o prazo da pausa (`KAMBA_PAUSA_COM_PRAZO=ligada`), desligado por omissão. */
  prazoDaPausa = prazoDaPausaLigado(process.env),
): Promise<void> {
  try {
    const r = await voltaDaInactividade(lote, maquina, prazoDaPausa);
    if (r.falhas === 0) log.info({ outcome: "modos_inactividade_concluida" });
    else log.error({ outcome: "modos_inactividade_com_falhas", error_code: "pausa_falhou" });
  } catch {
    log.error({ outcome: "modos_inactividade_falhou", error_code: "modos_inactividade_falhou" });
  }
}

/**
 * Uma volta das passagens por concluir (KAM-343, critérios 5 e 6), e a sua linha de registo:
 * cada tenant `ativo` com o `kamba_app` no `comTenant` dele, como a máquina do lote.
 */
export async function voltaDasPassagensDoLote(
  lote: ConjuntoDoLote,
  app: ConjuntoDoLote,
  enfileirar: (jobId: string, carga: Readonly<Record<string, unknown>>) => Promise<boolean>,
  log: Pick<Logger, "info" | "error">,
): Promise<void> {
  const daTenant = async (tenantId: string, sql: string, valores: readonly unknown[]) => {
    const ligacao = await app.connect();
    let estragada: Error | undefined;
    try {
      return await comTenant(ligacao, tenantId, async () => (await ligacao.query(sql, [...valores])).rows);
    } catch (erro) {
      estragada = erro instanceof Error ? erro : new Error("comTenant falhou");
      throw erro;
    } finally {
      ligacao.release(estragada);
    }
  };
  try {
    const r = await voltaDasPassagens(lote, daTenant, enfileirar);
    if (r.falhas === 0) log.info({ outcome: "passagens_volta_concluida" });
    else log.error({ outcome: "passagens_volta_com_falhas", error_code: "passagem_falhou" });
  } catch {
    log.error({ outcome: "passagens_volta_falhou", error_code: "passagens_volta_falhou" });
  }
}

/**
 * O que a volta do SMS ao dono precisa (KAM-483), ou `null` com ela desligada.
 *
 * **Em `prod` manda a `KAMBA_SMS_ENVIO`** (KAM-574): com `desligado`, ligar a flag não manda nada, e o
 * registo di-lo. O falso não entra em `prod`, porque um SMS «enviado» para lado nenhum dava o dono como
 * avisado. O arranque do lote já recusou a escolha em falta e o `ligado` sem chave (`exigirEnvioDeSms`).
 */
export async function smsAoDono(o: {
  readonly lote: ConjuntoDoLote;
  readonly app: ConjuntoDoLote;
  readonly ambiente: "dev" | "staging" | "prod";
  readonly env: Ambiente;
  readonly metricas: MetricasDoSms;
  readonly log: Pick<Logger, "error">;
}): Promise<OpcoesDaVolta | null> {
  if (!avisosPorSmsLigados(o.env)) return null;
  const desligado = (motivo: string): null => {
    o.log.error({ outcome: motivo, error_code: motivo });
    return null;
  };
  if (o.ambiente === "prod" && envioEmProducao(o.env) === "desligado") return desligado("sms_ao_dono_desligado");
  const cofre = new EnvSecretProvider({ ambiente: o.ambiente, env: o.env as NodeJS.ProcessEnv });
  let chaves: Pick<OpcoesDaVolta, "cifra" | "pepper">;
  try {
    const cifra = cifraDoContacto(cofre);
    await cifra.conferir();
    const [pepper] = await anelDoPepperDoSms(cofre);
    chaves = { cifra, pepper };
  } catch {
    return desligado("sms_ao_dono_sem_chave");
  }
  const alerta = (motivo: string): void => o.log.error({ outcome: motivo, error_code: motivo });
  try {
    const sms = await fornecedorDeSms({ ambiente: o.ambiente, env: o.env, cofre, pepper: chaves.pepper, alerta });
    return { lote: o.lote, app: o.app, sms, ...chaves, metricas: o.metricas };
  } catch {
    return desligado("sms_ao_dono_sem_fornecedor");
  }
}

/** Em `prod`, o lote não arranca sem a escolha do envio, nem com ele ligado e a chave ou a autorização em falta. */
export async function exigirEnvioDeSms(ambiente: "dev" | "staging" | "prod", env: Ambiente): Promise<void> {
  if (ambiente !== "prod" || envioEmProducao(env) === "desligado") return;
  const cofre = new EnvSecretProvider({ ambiente, env: env as NodeJS.ProcessEnv });
  const [pepper] = await anelDoPepperDoSms(cofre);
  await fornecedorDeSms({ ambiente, env, cofre, pepper, alerta: () => undefined });
}

/** Uma volta do SMS ao dono, e a sua linha de registo: em números, nunca pela loja. */
export async function voltaDoSms(opcoes: OpcoesDaVolta, log: Pick<Logger, "info" | "error">): Promise<void> {
  try {
    const r = await voltaDoSmsAoDono(opcoes);
    if (r.falhas > 0) log.error({ outcome: "sms_ao_dono_com_falhas", error_code: "sms_falhou" });
    else if (r.enviados > 0) log.info({ outcome: "sms_ao_dono_enviado" });
  } catch {
    log.error({ outcome: "sms_ao_dono_falhou", error_code: "sms_ao_dono_falhou" });
  }
}

/** A linha de registo de uma volta da activação (KAM-202): o que falhou, pelo passo. */
/** Uma volta do guia: os abandonados contam-se, e cada passo que falhou diz-se pelo nome. */
export function registarVoltaDoGuia(log: Pick<Logger, "info" | "warn" | "error">, r: ResultadoDoCicloDoGuia): void {
  if (r.abandonados > 0) log.info({ outcome: "es_popups_abandonados" });
  if (r.numerosConfirmados > 0) log.info({ outcome: "es_numero_confirmado" });
  if (r.numerosDivergentes > 0) log.warn({ outcome: "es_numero_divergente" });
  if (r.modelos.pedidos > 0) log.info({ outcome: "templates_da_loja_pedidos" });
  if (r.modelos.parados > 0) log.warn({ outcome: "templates_da_loja_parados" });
  for (const motivo of new Set(r.modelos.falhas)) log.warn({ outcome: "template_da_loja_por_tratar", error_code: motivo });
  for (const motivo of r.numerosPorLer) log.warn({ outcome: "numero_da_loja_por_ler", error_code: motivo });
  const s = r.sincronizacao;
  if (s !== null) {
    // O alerta, o fecho e a falha dos prazos di-los o `varrerPrazos`.
    if (s.pedidos > 0) log.info({ outcome: "sincronizacao_pedida" });
    if (s.verificados > 0) log.info({ outcome: "es_sincronizado" });
    for (const motivo of new Set(s.falhas)) log.warn({ outcome: "sincronizacao_por_pedir", error_code: motivo });
  }
  const p = r.pagamento;
  if (p !== null) {
    if (p.verdes > 0) log.info({ outcome: "meta_pagamento_verde" });
    if (p.vermelhos > 0) log.info({ outcome: "meta_pagamento_vermelho" });
    if (p.limitadas > 0) log.warn({ outcome: "canal_restrito_payment_method" });
    if (p.soltas > 0) log.info({ outcome: "canal_liberto_payment_method" });
    for (const motivo of new Set(p.falhas)) log.warn({ outcome: "pagamento_da_loja_por_ler", error_code: motivo });
  }
  if (r.gatesReconciliados > 0 || r.revisoesAbertas > 0) log.warn({ outcome: "guia_efeitos_reconciliados" });
  for (const passo of r.falhou) log.error({ outcome: `guia_volta_${passo}_falhou`, error_code: `guia_volta_${passo}_falhou` });
}

export function registarVoltaDaActivacao(log: Pick<Logger, "info" | "warn" | "error">, r: ResultadoDoCicloDaActivacao): void {
  // KAM-442: uma linha por falta, com a loja, para a operação saber qual falta.
  for (const g of r.goLive) {
    for (const falta of g.faltas) {
      log.warn({ tenant_id: g.tenantId, outcome: g.recusada ? "activacao_sem_go_live" : "activacao_com_aviso_de_go_live", error_code: falta });
    }
  }
  // KAM-547: uma loja que já vendia e não respondia a ninguém.
  if (r.canaisLigados > 0) log.warn({ outcome: "canais_esquecidos_ligados" });
  if (r.falhas.length === 0) log.info({ outcome: "activacao_volta_concluida" });
  else umaLinhaPorFalha(log, "activacao_volta_com_falhas", r.falhas);
}

/** A linha de registo de uma volta das varreduras de T&S: pelo nome da varredura. */
export function registarVoltaDoTrust(log: Pick<Logger, "info" | "error">, r: ResultadoDoCicloDoTrust): void {
  if (r.falhas.length === 0) log.info({ outcome: "trust_varreduras_concluidas" });
  else umaLinhaPorFalha(log, "trust_varreduras_com_falhas", r.falhas);
}

/** A linha de registo de uma volta da confiança: o que correu e falhou, em números. */
export function registarVoltaDaConfianca(
  log: Pick<Logger, "info" | "error">,
  qual: "diaria" | "descida",
  r: ResultadoDoCicloDaConfianca,
): void {
  if (r.falhas === 0) log.info({ outcome: `confianca_${qual}_concluida` });
  else log.error({ outcome: `confianca_${qual}_com_falhas`, error_code: "recalculo_falhou" });
}

/**
 * A aplicação HTTP do processo: a sonda e as métricas da fila, e mais nada.
 *
 * `/metrics` serve as quatro séries do dicionário §3.61 da **mesma** instância
 * que o ciclo recalcula; as de T&S (KAM-200) da mesma instância que o serviço,
 * o consumidor e as varreduras contam; e as do consumo de eventos (`METRICAS`
 * do KAM-006), que aqui são as do consumidor de T&S. Sem argumento, instâncias
 * vazias: é como o condutor da bateria X-01 a levanta nas sondas. As etiquetas
 * são domínios fechados e nenhuma leva tenant nem caso (`OBS-I`); o caso X-01
 * do `/metrics` mede-o com um caso de outro tenant na fila.
 */
export function criarApp(
  metricas: MetricasDaRevisao = new MetricasDaRevisao(),
  metricasDoTrust: MetricasDoTrust = new MetricasDoTrust(),
  metricasDaConfianca: MetricasDaConfianca = new MetricasDaConfianca(),
  metricasDoOffboarding: MetricasDoOffboarding = new MetricasDoOffboarding(),
  metricasDoSms: MetricasDoSms = new MetricasDoSms(),
): Hono {
  const app = new Hono();
  app.onError((_erro, c) => c.json({ error: "internal" }, 500));
  app.get("/healthz", (c) => c.json(healthz(SERVICE, VERSION)));
  app.get("/metrics", (c) =>
    c.text(
      metricas.exposicao() +
        metricasDoTrust.exposicao() +
        metricasDaConfianca.exposicao() +
        metricasDoOffboarding.exposicao() +
        metricasDoSms.exposicao() +
        METRICAS.exposicao() +
        // KAM-433: o pagamento retido mais antigo.
        RETIDOS.exposicao() +
        // KAM-495: e a suspensão de confirmações mais antiga.
        SUSPENSAS.exposicao() +
        // KAM-541: o número de loja ligado há mais tempo e por confirmar.
        NUMERO_POR_CONFIRMAR.exposicao() +
        // KAM-543: a sincronização por pedir e a que ainda não acabou, e o que este processo fechou ou falhou.
        NUMERO_POR_REGISTAR.exposicao() +
        PAGAMENTO_POR_FECHAR.exposicao() +
        SINCRONIZACAO_POR_PEDIR.exposicao() +
        SINCRONIZACAO_POR_ACABAR.exposicao() +
        METRICAS_DA_COEXISTENCIA.exposicao() +
        // KAM-547: a loja que passou o teste há mais tempo e não se activou.
        ACTIVACAO_PARADA.exposicao() +
        // KAM-550: a loja à espera de uma mensagem-modelo há mais tempo, e as que não podem sair.
        MODELO_POR_APROVAR.exposicao() +
        MODELOS_PARADOS.exposicao() +
        // KAM-531: o registo de loja mais antigo por decidir, e o aviso mais antigo por dar.
        REGISTO_PARADO.exposicao() +
        AVISO_POR_DAR.exposicao() +
        // E as assinaturas do antivírus, e a limpeza dos documentos.
        ASSINATURAS.exposicao() +
        LIMPEZA.exposicao() +
        ENTREGA.exposicao() +
        // KAM-530: as lojas aprovadas que não nascem, e os passos da criação.
        LOJAS_PARADAS.exposicao() +
        METRICAS_DA_SAGA.exposicao() +
        // KAM-571: as lojas que estão a acabar o tecto de gasto do modelo.
        ORCAMENTOS.exposicao() +
        // KAM-582: os meses seguintes das tabelas partidas.
        PARTICOES.exposicao() +
        // KAM-606: a fotografia tirada mais antiga por apagar.
        FOTOGRAFIAS_POR_APAGAR.exposicao() +
        // KAM-499: o que a releitura dos conteúdos deixou por fazer.
        RELEITURA.map((m) => m.exposicao()).join("") +
        // KAM-514: as credenciais do cofre que nada na base aponta.
        SEM_DONO.exposicao() +
        ORFAOS.exposicao() +
        // KAM-564: as lojas com conversas do Chatwoot fora do prazo.
        CONVERSAS_DO_ATENDIMENTO.exposicao() +
        APAGAMENTOS.exposicao() +
        // KAM-533: as anomalias de pagamento por ver, e a hora das duas tarefas.
        PAGAMENTOS.map((m) => m.exposicao()).join("") +
        DIVERGENCIAS_ABERTAS.exposicao() +
        // KAM-534
        MENSALIDADE.exposicao() +
        // KAM-219: o 42501 sobre o tecto, visto pelo `comTenant`/`comBatch` deste processo.
        METRICAS_DA_GUARDA.exposicao(),
      200,
      {
        "content-type": "text/plain; version=0.0.4; charset=utf-8",
      },
    ),
  );
  return app;
}

/**
 * A ligação de um papel, com **limites de tempo** (achado 5 da revisão
 * adversarial). Sem eles, uma sessão presa a segurar o trinco da quota
 * congelava o `pg_advisory_xact_lock` do lote sem limite, e o `correr()`, que
 * devolve a volta em curso, congelava todas as seguintes com o `/healthz` verde.
 * Com eles, a espera falha, o passo diz-se no registo, e a volta seguinte corre.
 *
 * *Propostas*, sem medição de carga: uma instrução da fila não passa de
 * milissegundos, e trinta segundos é folga de duas ordens de grandeza.
 */
export function opcoesDoConjunto(url: string, papel: "lote" | "app") {
  return {
    connectionString: url,
    // Uma volta corre em série, e o trinco empresta uma ligação de cada vez. A
    // da `app` serve o screening e a leitura dos pedidos do recálculo da
    // confiança (KAM-203), que toma **uma de cada conjunto** por tenant: a do
    // lote primeiro e só depois a da aplicação, pela mesma ordem em todos os
    // chamadores, para que dois recálculos não fiquem cada um com metade.
    max: 4,
    statement_timeout: 30_000,
    lock_timeout: 10_000,
    idle_in_transaction_session_timeout: 60_000,
    application_name: `onboarding-lote:${papel}`,
  };
}

/** O que a casca precisa depois de arrancar: o processo e a app que o serve. */
export interface Arranque {
  readonly processo: ProcessoDeLote;
  readonly app: Hono;
  /**
   * A rota interna do guia (KAM-239), **noutra app e noutra porta** que a das
   * métricas; `null` sem o guia configurado.
   */
  readonly interna: Hono | null;
  /** Os documentos das lojas novas (KAM-531), ou `null` sem a flag. */
  readonly documentos: MontagemDosDocumentos | null;
}

/** O guia configurado sem a credencial: a rota interna nunca se serve aberta. */
export class CredencialDoGuiaEmFaltaError extends Error {
  override readonly name = "CredencialDoGuiaEmFaltaError";

  constructor() {
    super("a rota interna do guia nao se serve sem a onboarding_lote_token");
  }
}

/**
 * O pedido de encerramento do titular (KAM-332, critério 1), aberto pelo lote.
 * **Duas ligações só deste pedido**: o `kamba_batch` para o `abrirPedido`, que
 * abre uma transacção nela, e o `kamba_app` para conferir, sob a RLS do tenant,
 * que o painel consumiu as duas provas — o `kamba_batch` não as lê.
 */
export function encerramentoDoLote(lote: ConjuntoSql, app: ConjuntoSql): { abrir(tenantId: string): Promise<RespostaDoPedidoDoLote> } {
  return {
    async abrir(tenantId) {
      const l = await lote.connect();
      let estragada: Error | undefined;
      try {
        const a = await app.connect();
        try {
          // Dois tipos para o mesmo objecto do `pg` (os três `ClienteSql` do
          // `core-ts`, KAM-200): o do offboarding declara o `rowCount`, e a
          // ligação tem-no. O mesmo cast do `CicloDoOffboarding`.
          type ClienteDoOffboarding = Parameters<typeof abrirPedido>[0];
          const marca = CONFERIDA_NO_PAINEL;
          const depoisDe = await canceladoEm(l as unknown as ClienteDoOffboarding, tenantId);
          return await abrirPedido(
            l as unknown as ClienteDoOffboarding,
            { origem: "titular", tenantId, otp: marca, tokenDoEmail: marca, agora: new Date() },
            provasConferidasNaBase(a as unknown as ClienteDoOffboarding, undefined, depoisDe),
          );
        } catch (erro) {
          // Uma ligação com a transacção a meio não volta ao conjunto.
          estragada = erro instanceof Error ? erro : new Error("encerramento falhou");
          throw erro;
        } finally {
          a.release(estragada);
        }
      } finally {
        l.release(estragada);
      }
    },
  };
}

/**
 * **O arranque inteiro, menos as ligações e a porta.** Verifica os papéis antes
 * de montar o que quer que seja, monta o processo sobre a lista de efeitos da
 * base, e devolve a app que serve as métricas **do ciclo** — a mesma instância
 * que ele recalcula. Está aqui, e não na casca, para que os ensaios do *gate* 4
 * o alcancem: com ele no `../lote.ts`, servir uma instância vazia ou saltar a
 * verificação dos papéis passavam todos os ensaios (achado 6 da revisão
 * adversarial).
 */
export async function arrancar(o: {
  readonly lote: ConjuntoSql;
  readonly app: ConjuntoSql;
  readonly log: Pick<Logger, "info" | "warn" | "error">;
  readonly inicioDaAmostragem: Date | null;
  /** O limite do pago e por entregar (KAM-676). Por omissão, desligado. */
  readonly limitaPorEntregar?: boolean;
  /** As portas do off-boarding (KAM-218). Por omissão, as sem adaptador. */
  readonly portasDoOffboarding?: PortasDoCiclo;
  /** O cofre dos segredos do atendimento (KAM-448). */
  readonly atendimento?: Pick<CofreDaLigacao, "ler"> | null;
  /** A criação de lojas (KAM-530). Por omissão, desligada. */
  readonly provisionamento?: OpcoesDoCicloDoProvisionamento["portas"];
  /** O guia do ES (KAM-239): a origem e a credencial da rota interna. */
  readonly guia?: { readonly origem: string; readonly credencial: string };
  /** Confere os números ligados na volta do guia (KAM-541). */
  readonly conferirNumeros?: (() => Promise<Conferencia>) | null;
  /** As mensagens-modelo de cada loja (KAM-550). `null` com o interruptor desligado. */
  readonly tratarModelos?: (() => Promise<VoltaDosModelos>) | null;
  /** Pede e acaba a sincronização das lojas na volta do guia (KAM-543). */
  readonly sincronizarLojas?: () => Promise<VoltaDaSincronizacao>;
  /** Vigia o pagamento de cada loja à Meta (KAM-544). */
  readonly vigiarPagamentos?: () => Promise<VoltaDoPagamento>;
  /** O interruptor do KAM-208. Por omissão, `desligada`. */
  readonly correlacao?: EstadoDaCorrelacao;
  /** Os SMS ao dono (KAM-483), que o `lote.ts` conta. */
  readonly metricasDoSms?: MetricasDoSms;
  /** O ambiente do gate de go-live (KAM-442). Sem ele, `prod`. */
  readonly ambiente?: string | undefined;
  /** A cópia dos dados de um cliente (KAM-576). Só com a flag. */
  readonly copia?: LerCopia;
  /** Onde está o pacote dos dados de quem sai (KAM-098). Só com a flag: sem ele, as rotas da saída respondem 503. */
  readonly armazenamento?: () => Pick<StorageProvider, "get">;
  /** O armazenamento dos comprovativos (KAM-402). Só com a flag. */
  readonly comprovativos?: Pick<StorageProvider, "get">;
  /** As portas dos documentos das lojas novas (KAM-531). Só com a flag, e com a rota interna. */
  readonly documentos?: PortasDosDocumentos;
}): Promise<Arranque> {
  if (o.guia !== undefined && o.guia.credencial.trim() === "") throw new CredencialDoGuiaEmFaltaError();
  await verificarPapeis(o.lote, o.app);
  const processo = montarProcesso({
    lote: o.lote,
    app: o.app,
    efeitos: efeitosDoLote(o.lote),
    log: o.log,
    inicioDaAmostragem: o.inicioDaAmostragem,
    ambiente: o.ambiente,
    ...(o.limitaPorEntregar === undefined ? {} : { limitaPorEntregar: o.limitaPorEntregar }),
    ...(o.provisionamento === undefined ? {} : { provisionamento: o.provisionamento }),
    ...(o.portasDoOffboarding === undefined ? {} : { portasDoOffboarding: o.portasDoOffboarding }),
    ...(o.atendimento === undefined ? {} : { atendimento: o.atendimento }),
    ...(o.guia === undefined ? {} : { guia: { origem: o.guia.origem } }),
    ...(o.conferirNumeros === undefined ? {} : { conferirNumeros: o.conferirNumeros }),
    ...(o.tratarModelos === undefined ? {} : { tratarModelos: o.tratarModelos }),
    ...(o.sincronizarLojas === undefined ? {} : { sincronizarLojas: o.sincronizarLojas }),
    ...(o.vigiarPagamentos === undefined ? {} : { vigiarPagamentos: o.vigiarPagamentos }),
    ...(o.correlacao === undefined ? {} : { correlacao: o.correlacao }),
    // Só com a entrega montada: sem ela ninguém manda o que se escrevesse.
    ...(o.documentos === undefined || o.guia === undefined ? {} : { aviso: new AvisoPelaBase(o.lote) }),
  });
  const documentos =
    o.documentos === undefined || o.guia === undefined
      ? null
      : montarDocumentos({
          portas: o.documentos,
          lote: o.lote,
          app: o.app,
          revisao: processo.servico,
          aprovacao: processo.aprovacaoDoKyc,
          credencial: o.guia.credencial,
          log: o.log,
        });
  const interna =
    o.guia === undefined || processo.guia === null
      ? null
      : criarAppInterna({
          lista: processo.guia.lista,
          gates: processo.guia.gates,
          revisao: processo.guia.revisao,
          credencial: o.guia.credencial,
          encerramento: encerramentoDoLote(o.lote, o.app),
          ...(o.armazenamento === undefined || o.app === undefined
            ? {}
            : {
                saida: saidaDoLote({
                  lote: o.lote,
                  app: o.app as never,
                  canal: o.portasDoOffboarding?.canal ?? CANAL_SEM_ADAPTADOR,
                  armazenamento: o.armazenamento,
                }),
              }),
          ...(o.comprovativos === undefined
            ? {}
            : { comprovativo: comprovativoDoLote({ app: o.app as never, armazenamento: o.comprovativos }) }),
          ...(o.copia === undefined ? {} : { copia: o.copia }),
          ...(documentos === null ? {} : { documentos: documentos.documentos }),
          log: o.log,
        });
  return {
    processo,
    interna,
    documentos,
    app: criarApp(
      processo.ciclo.metricas,
      processo.metricasDoTrust,
      processo.metricasDaConfianca,
      processo.metricasDoOffboarding,
      o.metricasDoSms,
    ),
  };
}
