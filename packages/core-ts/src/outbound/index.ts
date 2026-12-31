/**
 * A saída de canal: o `ChannelAdapter` do KAM-015.
 *
 * O que o serviço importa daqui é a `Saida` e as quatro portas que ela precisa.
 * O resto é exportado porque os testes e os tickets a jusante o consomem — o
 * `decidir` é a tabela do §8.2 e o KAM-018 vai querer chamá-lo, o `ingerir` é a
 * monotonia e o `microUsdDe` é o custo.
 */

export {
  CATEGORIAS,
  CATEGORIAS_DE_TEMPLATE,
  CATEGORIAS_DO_PILOTO,
  ESTADOS,
  ESTADOS_DE_TEMPLATE,
  FREE_TIER_DE_SERVICE,
  IDIOMA_BASE,
  MAXIMO_DA_IMAGEM,
  MAXIMO_DE_BOTOES,
  MAXIMO_DE_LINHAS,
  MAXIMO_DO_PEDIDO_DE_LOCALIZACAO,
  MOTIVOS_DE_RECUSA,
  ORDEM_DOS_ESTADOS,
  QUALIDADES,
  TERMINAIS,
  TIPO_DA_IMAGEM,
  WINDOW_CLOSED,
  type Categoria,
  type CategoriaDeTemplate,
  type ClienteDaMeta,
  type ClienteSql,
  type Corpo,
  type CorpoDeBotoes,
  type CorpoDeImagem,
  type CorpoDeLista,
  type CorpoDeLocalizacao,
  type CorpoDeTemplate,
  type CorpoLivre,
  type Destinatario,
  type Estado,
  type EstadoDeTemplate,
  type EstadoDoFreeTier,
  type EstadoParaEnvio,
  type MotivoDeRecusa,
  type ObterDestinatario,
  type ObterEstado,
  type Pedido,
  type PreSendGuard,
  type Pricing,
  type Qualidade,
  type RespostaDaMeta,
  type Resultado,
  type Template,
} from "./contrato.ts";

export {
  EFECTIVAS_EM,
  MICRO_USD_POR_CATEGORIA,
  MICRO_USD_POR_USD,
  ZONA,
  categoriaDesconhecida,
  microUsdDe,
  paraMostrar,
} from "./tarifas.ts";

export {
  categoriaDe,
  decidir,
  formaInvalida,
  janelaAberta,
  type Decisao,
  type Janela,
} from "./decisao.ts";

export { avancar, ingerir, terminal, type FreeTier, type Ingestao, type Transicao } from "./estados.ts";

export {
  BASE_DO_BACKOFF_MS,
  Balde,
  ESPERA_MAXIMA_DE_DEBITO_MS,
  MAXIMO_DE_PARES,
  ACCAO_DO_CODIGO,
  accaoDoCodigo,
  type AccaoDoCodigo,
  CODIGOS_QUE_SE_REPETEM,
  eDefinitivo,
  Janela as JanelaDeContagem,
  Limites,
  MPS_POR_CANAL,
  MPS_POR_MODO,
  MPS_POR_PAR,
  mpsDoModo,
  POR_MINUTO_POR_PAR,
  REPETICOES,
  TENTATIVAS,
  atrasoMs,
  vaiRepetir,
} from "./limites.ts";

export {
  ANFITRIAO_DA_GRAPH,
  CODIGO_DO_CARREGAMENTO,
  CODIGO_SEM_CODIGO,
  ClienteDaGraph,
  ESPERA_MAXIMA_MS,
  ESPERA_PELO_CARREGAMENTO_MS,
  VERSAO_DA_GRAPH,
  corpoDaImagem,
  corpoDaMeta,
  type Configuracao,
} from "./cliente.ts";

export {
  CONTADORES,
  GAUGES,
  METRICAS_DA_SAIDA,
  METRICA_CUSTO,
  METRICA_DURACAO,
  METRICA_ENVIADAS,
  METRICA_JANELA_FECHADA,
  METRICA_RECUSADAS,
  METRICA_TRAVADAS,
  MetricaDesconhecidaError,
  MetricasDaSaida,
  ORIGENS_DA_TRAVAGEM,
  type OrigemDaTravagem,
  SufixoInvalidoError,
} from "./metricas.ts";

export {
  SQL_AVANCAR_ESTADO,
  SQL_BLOQUEAR_TEMPLATE,
  SQL_CUSTO_DO_TENANT,
  SQL_ENFILEIRAR,
  SQL_ESTADO_DO_TEMPLATE,
  SQL_JANELA,
  SQL_MARCAR_ENVIADA,
  SQL_MARCAR_FALHADA,
  SQL_POR_CHAVE,
  SQL_POR_WAMID,
  SQL_TEMPLATE,
} from "./consultas.ts";

export {
  Saida,
  SEM_CODIGO_NO_REGISTO,
  SemGuardaError,
  VARIAVEL_DO_AMBIENTE,
  codigoParaRegisto,
  type Dependencias,
} from "./adapter.ts";

export {
  DESFECHOS_DO_ESTAGIO,
  ESTADOS_DA_META,
  EstagioNaoEnviaError,
  estagioDosStatuses,
  saidaQueSoIngere,
  type DependenciasDoEstagio,
  type DesfechoDoEstagio,
} from "./estagio.ts";
