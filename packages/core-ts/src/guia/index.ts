/**
 * O passo guiado do Embedded Signup v4 — o KAM-093.
 *
 * O que um serviço importa daqui é o `PassoGuiado` e a sua `Dependencias`; o
 * `onboarding-web` serve-o na página `/ligar`. As portas e os duplos são
 * exportados porque as três tabelas que o bloco nomeia não existem — ver a
 * nota do `./contrato.ts` — e os adaptadores SQL vão encaixar nelas.
 */

export {
  DETALHES,
  ESTADOS_DA_RELIGACAO,
  ESTADOS_DO_GUIA,
  FASE_DA_RELIGACAO,
  FASES_POR_ABRIR,
  FEATURE_TYPE_CLOUD_ONLY,
  GuiaRecusadoError,
  ITENS_DO_PREFLIGHT,
  JANELA_DE_ONBOARDINGS_DIAS,
  LIMITE_DE_ONBOARDINGS,
  MENSAGENS_AO_DONO,
  MOTIVOS_DE_FALHA,
  MOTIVOS_QUE_PRENDEM,
  PONTOS_DE_PARTIDA_DA_RELIGACAO,
  PRAZO_DE_ABANDONO_MIN,
  TIPO_DO_ITEM,
  TRANSICOES_DO_GUIA,
  VERSAO_MINIMA_DA_APP,
  transicaoDoGuiaValida,
} from "./contrato.ts";
export type {
  Atestados,
  AvisoDoGuia,
  CapacityGate,
  Detalhe,
  DetectorDePagamento,
  EstadoDoGuia,
  EstadoDoPagamento,
  EstadoGuardado,
  FilaDeRevisao,
  GateDoEs,
  GatesDoOnboarding,
  ItemAvaliado,
  ItemDoPreflight,
  LigadorDeCanal,
  MensagemAoDono,
  MotivoDeFalha,
  Preflight,
  RepositorioDoGuia,
  ResultadoDaLigacao,
  Rota,
  Screening,
  TipoDeItem,
} from "./contrato.ts";

export { ESTADOS_COM_CONTA, PassoGuiado } from "./guia.ts";
export type {
  Conclusao,
  ConfiguracaoDoPopup,
  Dependencias,
  Finish,
  Inicio,
  SinalDeSincronizacao,
  VerificacaoDoPagamento,
} from "./guia.ts";

export {
  AvisosEmMemoria,
  CapacidadeEmMemoria,
  GatesEmMemoria,
  GuiaEmMemoria,
  RevisaoEmMemoria,
} from "./memoria.ts";

export {
  LeituraDoNumeroError,
  MINUTOS_ENTRE_LEITURAS,
  NUMEROS_POR_VOLTA,
  SQL_CONFIRMAR_NUMERO,
  SQL_NUMERO_POR_CONFIRMAR,
  SQL_PRENDER_NUMERO,
  SQL_RECLAMAR_POR_CONFERIR,
  conferirNumeros,
  lerNumeroNaMeta,
} from "./conferencia.ts";
export type { Conferencia, LeituraDoNumero, OpcoesDaConferencia } from "./conferencia.ts";
export {
  MINUTOS_ENTRE_PEDIDOS,
  PedidoDeSincronizacaoError,
  pedirSincronizacaoAMeta,
  SINCRONIZACOES_POR_VOLTA,
  sincronizarLojas,
  SQL_DERIVAR_GUIA,
  SQL_LIGACOES_POR_ABRIR,
  SQL_RECLAMAR_POR_PEDIR,
  SQL_SINCRONIZACAO_POR_ACABAR,
  SQL_SINCRONIZACAO_POR_PEDIR,
} from "./sincronizacao.ts";
export type { OpcoesDaSincronizacao, PedidoDeSincronizacao, VoltaDaSincronizacao } from "./sincronizacao.ts";
export {
  CONTAS_POR_VOLTA,
  HORAS_DE_UMA_LEITURA_LIMPA,
  HORAS_QUE_VALE_UMA_LEITURA,
  LeituraDoPagamentoError,
  MINUTOS_ENTRE_LEITURAS_DO_PAGAMENTO,
  SQL_LIMITAR_POR_PAGAMENTO,
  SQL_PAGAMENTO_POR_FECHAR,
  SQL_RECLAMAR_PAGAMENTOS,
  SQL_RECONCILIAR_PAGAMENTO,
  SQL_SOLTAR_DO_PAGAMENTO,
  VARIAVEL_DO_CARTAO,
  lerPagamentoNaMeta,
  pagamentoDoEstado,
  quemConfirmaOCartao,
  vigiarPagamentos,
} from "./pagamento.ts";
export type { LeituraDoPagamento, OpcoesDoPagamento, QuemConfirma, VoltaDoPagamento } from "./pagamento.ts";
export { numeroCoincide } from "./numero.ts";
export { avaliarPreflight, lerVersao, normalizarNome, versaoPeloMenos } from "./preflight.ts";
export type { Factos } from "./preflight.ts";
export { aplicarWebhook, sinaisDoWebhook } from "./sinais.ts";
export type { Aplicacao, Sinal } from "./sinais.ts";
export {
  CasoDoGuiaInexistenteError,
  GateSemCasoError,
  RECONCILIADOS_POR_VOLTA,
  SQL_ABANDONAR_VENCIDOS,
  SQL_CASO_POR_NUMERO,
  SQL_PRESOS_SEM_REVISAO,
  SQL_RECONCILIAR_META_ES,
  VarreduraNoLoteError,
  abandonarVencidosNaBase,
  abrirRevisoesEmFaltaNaBase,
  gatesDoGuiaNaBase,
  guiaNaBase,
  preflightDosItens,
  reconciliarMetaEsNaBase,
} from "./sql.ts";
export type { OpcoesDoGuiaNaBase } from "./sql.ts";
