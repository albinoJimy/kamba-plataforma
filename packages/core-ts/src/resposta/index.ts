/**
 * A resposta do AGR, do lado de quem a entrega (KAM-224). Ver `./contrato.ts`.
 */

export * from "./contrato.ts";
export * from "./sql.ts";
export {
  CONSUMIDORES_DA_RESPOSTA,
  DESFECHOS_DA_RESPOSTA,
  ESTADOS_QUE_SAIRAM,
  CODIGOS_AMBIGUOS,
  ESPERA_DA_RECUSA_DO_CONTEUDO_S,
  ESPERA_DO_REENVIO_S,
  ESPERA_MAXIMA_DO_REENVIO_S,
  MOTIVOS_DE_FALHA,
  ArteSemLeitorError,
  ReenvioAdiadoError,
  SUFIXO_DA_IMAGEM,
  SUFIXO_DA_LOCALIZACAO,
  SUFIXO_DO_REENVIO,
  TEXTO_DO_BOTAO_DA_LOCALIZACAO,
  chaveDaImagem,
  chaveDaLocalizacao,
  chaveDoReenvio,
  decidirEnvio,
  eAmbiguo,
  efeitoDoOutbound,
  efeitoDoPainel,
  pedidoDaImagem,
  pedidoDaLocalizacao,
  pedidoDaResposta,
  respostaParaEnviar,
  type DesfechoDaResposta,
  type EnviarResposta,
  type EstadoDoEnvio,
  type OpcoesDoEfeito,
} from "./efeito.ts";
export {
  ArteRecusadaError,
  CLASSE_DA_ARTE,
  MOTIVOS_DA_ARTE_RECUSADA,
  arteDoSto,
  chaveDaArte,
  eFotoDeProduto,
  exigirJpeg,
  type LerArte,
  type MotivoDaArteRecusada,
} from "./arte.ts";
export {
  BOTAO_DO_TEMPLATE_DE_RETOMA,
  VARIAVEL_DOS_AVISOS_DA_META,
  VARIAVEL_DO_TEMPLATE_DE_RETOMA,
  comTenantPorInstrucao,
  envioPeloSaida,
  templateDeRetoma,
  type LigacaoDoEnvio,
  type OpcoesDoEnvio,
} from "./envio.ts";
export {
  CAMINHO_DA_COPIA,
  FORMA_DA_CHAVE,
  MARCA_DA_COPIA,
  MINUTOS_DA_COPIA,
  SQL_COPIA_ENTREGUE,
  SQL_DAR_ENDERECO,
  TEXTO_SEM_COPIA,
  comACopia,
  origemDasPaginas,
  resumoDaChave,
} from "./copia.ts";
export { ESPERAS_DA_MARCA_MS, MarcasPorGravar, type OpcoesDasMarcas } from "./marcas.ts";
export {
  CanalSemCredencialError,
  MOTIVOS_SEM_CREDENCIAL,
  SQL_TOKEN_REF_DO_CANAL,
  clienteDaGraphPorCanal,
  tokenPorCanal,
  type CanalDoEnvio,
  type ClienteDoCanal,
  type CofreDeLeitura,
  type MotivoSemCredencial,
  type OpcoesDaCredencial,
} from "./credencial.ts";
export {
  FINALIDADE_DA_RESPOSTA,
  SEM_DESTINATARIO,
  destinatarioPelaIdentidade,
  escolherDestinatario,
  type LeitorDeEndpoints,
  type OpcoesDoDestinatario,
} from "./destinatario.ts";
export {
  MARCA_DA_MORADA_NO_RESUMO,
  MAXIMO_DA_MORADA_ENVIADA,
  comAMorada,
  moradaNumaLinha,
  moradaPelaIdentidade,
  type LerMoradaDoResumo,
} from "./morada.ts";
export {
  MARCA_DO_NOME,
  MAXIMO_DO_NOME_ENVIADO,
  comONome,
  nomePelaIdentidade,
  type LerNome,
  type OpcoesDoNome,
} from "./nome.ts";
