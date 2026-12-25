/**
 * Lembretes de marcação e *template utility* (KAM-048).
 *
 *     contrato.ts    o vocabulário: tipos, domínios fechados, constantes
 *     consultas.ts   as duas cadeias SQL próprias, confrontadas pelo gate 8
 *     schedule.ts    quando o lembrete sai (função pura; a fila é a do KAM-438)
 *     template.ts    o corpo e os parâmetros, **só de factos da marcação**
 *     deliver.ts     os portões e o envio pelo Outbound
 *     metricas.ts    os três contadores
 *
 * O que este ticket **liga** em vez de escrever — contrato do evento, decisão de
 * janela, portão do *template*, idempotência e gate de consentimento — está
 * listado com a fonte de cada um na nota do `contrato.ts`. Vale a pena lê-la
 * antes de acrescentar aqui uma peça que já existe noutro módulo.
 */

export {
  CAMPOS_DE_FACTO,
  ETIQUETA_DA_ORDEM,
  FINALIDADE_DO_LEMBRETE,
  FUSO_DE_APRESENTACAO,
  IDIOMA_DO_LEMBRETE,
  MINIMO_PARA_ENVIO_MS,
  MOTIVOS_DE_BLOQUEIO,
  PARAMETROS_DO_LEMBRETE,
  PROVENIENCIA,
  TEMPLATE_DO_LEMBRETE,
  TIPO_BOOKING_REMINDER_DUE,
  VERSAO_BOOKING_REMINDER_DUE,
  type AvisarDono,
  type AvisoDeTemplateBloqueado,
  type BookingReminderDue,
  type CampoDeFacto,
  type ClienteSql,
  type DesfechoDoLembrete,
  type DestinoDoLembrete,
  type FactosDaMarcacao,
  type MotivoDeBloqueio,
  type PortaDeSaida,
} from "./contrato.ts";

export {
  PADRAO_DE_LEMBRETE,
  SQL_CUSTO_DOS_LEMBRETES,
  SQL_DESTINO,
  SQL_LEMBRETES_DO_TENANT,
} from "./consultas.ts";

export {
  ESTADO_QUE_LEMBRA,
  MOTIVOS_DE_NAO_AGENDAR,
  agendamentoDaMarcacao,
  type Agendamento,
  type MotivoDeNaoAgendar,
} from "./schedule.ts";

export {
  CAMPOS_LIDOS,
  CORPO_DO_TEMPLATE,
  InicioInvalidoError,
  LINGUA_DA_FORMATACAO,
  corpoComParametros,
  dataDeLuanda,
  horaDeLuanda,
  parametrosDoLembrete,
  provenienciaCoerente,
  textoDoLembrete,
} from "./template.ts";

export {
  RECUSAS_DE_TEMPLATE,
  canalDoKind,
  chaveDoLembrete,
  entregarLembrete,
  etiquetaDoMotivo,
  repetidoSaiu,
  type Dependencias,
  type LeituraDoLembrete,
} from "./deliver.ts";

export {
  CANAIS_DO_LEMBRETE,
  CONTADORES,
  DESFECHOS_DO_AGENDAMENTO,
  METRICA_AGENDADOS,
  METRICA_ENVIADOS,
  METRICA_TRAVADOS,
  MOTIVOS_TRAVADOS,
  MetricaDesconhecidaError,
  MetricasDoLembrete,
  SufixoInvalidoError,
  type CanalDoLembrete,
  type Contador,
} from "./metricas.ts";
