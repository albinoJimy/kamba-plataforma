/**
 * O último troço do onboarding — catálogo mínimo, teste ponta a ponta e
 * activação (KAM-094).
 *
 * O que um serviço importa daqui é a `Activacao`, o `CatalogoMinimo` e o
 * `SmokeOwnerAssisted`, com as portas que eles pedem. Os duplos são exportados
 * pela razão do `../guia/`: CI e `dev` correm sobre eles.
 */

export {
  ActivacaoRecusadaError,
  CATALOGO_MINIMO,
  CAUSAS_DO_TESTE,
  FALHAS_ATE_A_FILA,
  GATES_DE_ACTIVACAO,
  MENSAGEM_DE_FALHA_AO_DONO,
  PALAVRA_DO_TESTE,
  PRAZO_DO_TESTE_S,
  REMETENTES_DO_TESTE,
  RemetenteVedadoError,
  TesteNaoIniciadoError,
} from "./contrato.ts";
export type {
  CasoDeActivacao,
  CatalogoDoTenant,
  CategoriaDoTenant,
  CausaDoTeste,
  EstadoDaOferta,
  FactosDoTeste,
  FaseDoCaso,
  FilaDoTeste,
  GateDeActivacao,
  GateDoKam094,
  GatesDaActivacao,
  MaquinaDoCaso,
  MarcadorDeTeste,
  ObservadorDoTeste,
  PrecoTipo,
  ProdutoDoCatalogo,
  RegistoDoTeste,
  RemetenteDoTeste,
  SmokeProbe,
  TentativaDoTeste,
} from "./contrato.ts";

export { CatalogoMinimo, motivoDeExclusao } from "./catalogo_minimo.ts";
export type { Contagem, DependenciasDoCatalogo, MotivoDeExclusao, ResultadoDaPublicacao } from "./catalogo_minimo.ts";

export {
  causaDosFactos,
  eMensagemDeTeste,
  identificaAssistenteELoja,
  mensagemAoDono,
  normalizarTexto,
  remetenteDoTeste,
  SmokeOwnerAssisted,
  tipoDaFila,
} from "./smoke.ts";
export type { DependenciasDoTeste } from "./smoke.ts";

export { ACTOR_DA_ACTIVACAO, Activacao } from "./gates.ts";
export {
  CanaisSql,
  SinaisSql,
  SQL_ACTIVACAO_PARADA,
  SQL_LIGAR_CANAIS,
  SQL_LIGAR_CANAIS_ESQUECIDOS,
  SQL_SINAIS_DOS_GATES,
} from "./sinais.ts";
export type { CanaisDaLoja, SinaisDosGates, SinalDeGate } from "./sinais.ts";
export {
  avaliarGoLive,
  codigoDaFalta,
  CONDICOES_DO_GO_LIVE,
  GoLiveSql,
  SQL_DESTINOS_DO_TENANT,
  SQL_DPA_ACEITE,
} from "./golive.ts";
export type {
  AvaliacaoDeGoLive,
  CondicaoDoGoLive,
  FaltaDeGoLive,
  GateDeGoLive,
  MapaDeTratamentos,
  OpcoesDoGoLiveSql,
  RazaoDaFalta,
  SinaisDeGoLive,
} from "./golive.ts";
export { abrirEncadeado, filaDoTeste } from "./fila.ts";
export type { DependenciasDaActivacao } from "./gates.ts";

export {
  CatalogoSql,
  CategoriaSql,
  GatesSql,
  MaquinaSql,
  MarcadorSql,
  RegistoDoTesteSql,
  SQL_AVANCAR,
  SQL_CATEGORIA_DECLARADA,
  SQL_FALHAS_SEGUIDAS,
  SQL_FECHAR_TENTATIVA,
  SQL_GATES_EM_FALTA,
  SQL_INICIAR_TENTATIVA,
  SQL_LER_CASO,
  SQL_MARCAR_CONVERSA_DE_TESTE,
  SQL_MARCAR_GATE,
  SQL_PRODUTOS,
  SQL_TENTATIVA_CORRENTE,
  SQL_ZERAR_FALHAS,
} from "./sql.ts";

export {
  CicloDaActivacao,
  leituraDaApp,
  INTERVALO_DA_ACTIVACAO_POR_OMISSAO_MS,
  PASSOS_DA_ACTIVACAO,
  SQL_CASOS_DA_ACTIVACAO,
} from "./ciclo.ts";
export type { GoLiveDoCaso, OpcoesDoCicloDaActivacao, PassoDaActivacao, ResultadoDoCicloDaActivacao } from "./ciclo.ts";

export { ASSISTENTE_DO_TESTE, ObservadorSql, SQL_FACTOS_DO_TESTE } from "./observador_sql.ts";
export { ObservadorPorWebhook } from "./observador.ts";
export type { LojaDoTeste } from "./observador.ts";

export {
  CatalogoEmMemoria,
  CategoriaEmMemoria,
  FilaDoTesteEmMemoria,
  GatesEmMemoria,
  MaquinaEmMemoria,
  MarcadorEmMemoria,
  RegistoDoTesteEmMemoria,
} from "./memoria.ts";

export { gateDoAtendimento } from "./atendimento.ts";
export type { AvaliacaoDoAtendimento, GateDoAtendimento } from "./atendimento.ts";
