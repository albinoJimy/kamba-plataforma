/**
 * A qualidade do canal, o estado `restrito` e a monitorização de limites: o
 * KAM-021.
 *
 * O que um serviço importa daqui é a `GestaoDeCanal` e a sua `Dependencias` — é ela
 * que preenche o braço `gestaoDeCanal` do `Encaminhador` que o KAM-013 deixou a
 * registar e mais nada. O resto é exportado porque os testes e os tickets a
 * jusante o consomem: o `accaoDaQualidade` é a tabela do critério 2 e o
 * KAM-115 vai querer saber quando um canal foi restrito; o
 * `utilizacaoDoEscalao` é o medidor do critério 7 e alimenta o KAM-083 sem
 * recalcular.
 *
 * **O critério 3 — `tenants.estado` projecta `restrito` — não é da
 * `GestaoDeCanal`.** A revisão `0007` retirou o `UPDATE (estado)` a `kamba_app`
 * de propósito — «o sujeito da condição não pode ser quem a retira» —, com um
 * teste a prendê-lo. Desde o KAM-325 projecta-o o lote, como `kamba_batch`,
 * pela `projectarRestricao` de `projeccao.ts`.
 */

export {
  ESTADO_ACTIVO,
  ESTADO_RESTRITO,
  EVENTOS_DE_CANAL,
  FRACCAO_DE_AVISO,
  MOTIVO_DE_QUALIDADE,
  QUALIDADES,
  TECTO_POR_ESCALAO,
  traduzirQualidade,
  type Canal,
  type ClienteSql,
  type Emitir,
  type EventoDeCanal,
  type Invalidar,
  type Qualidade,
  type Transicao,
  type Utilizacao,
} from "./contrato.ts";

export {
  SQL_CANAL,
  SQL_ESCREVER_LIMITES,
  SQL_ESCREVER_QUALIDADE,
  SQL_MARCAR_TEMPLATES,
  SQL_PAUSAR_TEMPLATE,
  SQL_QUALIDADE_DO_TEMPLATE,
  SQL_REGISTAR_TRANSICAO,
  SQL_REPOR,
  SQL_RESTRINGIR,
  SQL_UNICOS_FORA_DA_JANELA,
} from "./consultas.ts";

export {
  accaoDaQualidade,
  avisaDeAmarelo,
  estadoDepois,
  utilizacaoDoEscalao,
  type Accao,
} from "./decisao.ts";

export {
  CONTADORES,
  GAUGES,
  METRICAS_DA_QUALIDADE,
  METRICA_EVENTOS,
  METRICA_QUALIDADE,
  METRICA_RESTRICOES,
  METRICA_UTILIZACAO,
  MOTIVOS,
  MetricaDesconhecidaError,
  MetricasDaQualidade,
  SufixoInvalidoError,
} from "./metricas.ts";

export { GestaoDeCanal, type Dependencias } from "./qualidade.ts";

export {
  ACTOR_DA_PROJECCAO,
  MOTIVO_CANAIS_RESTRITOS,
  MOTIVO_CANAIS_SEM_RESTRICAO,
  SQL_PROJECCAO_DO_TENANT,
  SQL_PROJECCAO_POR_FAZER,
  SQL_PROJECCAO_TRANCAR_CASO,
  SQL_PROJECCAO_TRANSITAR,
  projectarRestricao,
  type ConjuntoDoLote,
  type RelatorioDaProjeccao,
} from "./projeccao.ts";
