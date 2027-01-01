/**
 * O consentimento no 1.º contacto (KAM-022).
 *
 * O desenho está em `docs/consentimento.md`. O que sai daqui é o que outro
 * módulo precisa: a barreira (`ConsentGate`), a matriz e as funções puras que a
 * compõem — para quem as queira testar ou reutilizar sem base de dados —, o SQL
 * (para a *suite* do *gate* 8 correr **estas** cadeias e não cópias delas), e as
 * métricas.
 *
 * **O `prova.ts` sai inteiro de propósito.** O `evidence_hash` tem de ser
 * reprodutível por quem audita, e uma função de resumo que só existisse dentro
 * de uma classe privada era uma promessa de reprodutibilidade sem forma de a
 * cumprir.
 */

export {
  ACCOES,
  AVISOS_ANTES_DO_HUMANO,
  BOTOES,
  AVISOS_ESGOTADOS_ANTES_DO_HUMANO,
  ESTADOS,
  FINALIDADES,
  FINALIDADE_DE_MARKETING,
  FINALIDADE_DO_AVISO,
  FINALIDADE_DO_HUMANO,
  PREFIXO_DO_AVISO,
  REPETICOES_DO_AVISO_MS,
  SUFIXO_EM_PAUSA,
  TITULOS_DOS_BOTOES,
  chaveDaRepeticao,
  type Accao,
  type BotaoDoAviso,
  type ClienteSql,
  type CorpoDoAviso,
  type Decisao,
  type Dependencias,
  type DestinoDoAviso,
  type Emitir,
  type Entrada,
  type EnviarAviso,
  type EstadoDoConsentimento,
  type Finalidade,
  type MudarModo,
  type OrigemDaMudanca,
  type RepetirAviso,
  type TextoVigente,
} from "./contrato.ts";

export {
  SQL_AVISOS_DO_TECTO,
  SQL_AVISOS_ESGOTADOS,
  SQL_INICIO_DA_PAUSA,
  SQL_ESTADO,
  SQL_NOME_DA_LOJA,
  SQL_PARAR_ULTRAPASSADO,
  SQL_PAROU_DESDE,
  SQL_PAROU_NA_PASSAGEM,
  SQL_REPETICAO_DISPENSADA,
  SQL_MENSAGEM_DISPENSADA,
  SQL_REGISTAR,
  SQL_TEXTO_VIGENTE,
} from "./consultas.ts";

export {
  LINHAS,
  accaoDoAviso,
  autorizaAgr,
  botaoDaLinha,
  enviaMensagem,
  estadoDoConsentimento,
  linhaDaEntrada,
  registaProva,
  type Linha,
} from "./decisao.ts";

export { PALAVRAS_DE_PARAR, eContinuar, eParar, normalizar } from "./parar.ts";

export {
  MARCADOR_DA_LOJA,
  SEPARADOR,
  preencher,
  provaDeConsentimento,
  resumoDoTexto,
  type CamposDaProva,
} from "./prova.ts";
export { MAXIMO_DO_CORPO_COM_BOTOES, comAvisoDePausa } from "./consentimento.ts";
export {
  TEXTO_DA_CONFIRMACAO_DO_PARAR,
  TEXTO_DA_CONFIRMACAO_DO_PARAR_PARADA,
  TEXTO_DO_AVISO_DE_PAUSA,
  TEXTO_DO_SABER_MAIS,
  VERSAO_DOS_TEXTOS_DO_GATE,
} from "./textos.ts";

export {
  CONTADORES,
  GAUGES,
  METRICAS_DO_CONSENTIMENTO,
  METRICA_ACEITES,
  METRICA_AVISOS,
  METRICA_BARRADAS,
  METRICA_OPTOUT,
  METRICA_RACIO,
  MetricaDesconhecidaError,
  MetricasDoConsentimento,
  SufixoInvalidoError,
} from "./metricas.ts";

export { ConsentGate, type Mensagem, type Resultado } from "./consentimento.ts";
