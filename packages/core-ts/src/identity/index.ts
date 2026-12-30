/**
 * `@kamba/core-ts/identity` — identidade de contacto em duas camadas (KAM-008).
 *
 * ```ts
 * import { EnvKeyProvider, Identidade } from "@kamba/core-ts/identity";
 *
 * const identidade = await Identidade.arrancar({
 *   chaves: new EnvKeyProvider({ ambiente: "dev" }),
 * });
 * const { contactId } = await identidade.resolveContact(cliente, {
 *   tenantId, bsuid: mensagem.from_user_id, telefone: mensagem.from,
 * });
 * ```
 *
 * `cliente` é uma ligação de `kamba_identity`. O que sai daqui para o resto da
 * plataforma é o `contact_id` — e mais nada. Ver `docs/identidade.md`.
 */

export {
  AmbienteDeIdentidadeError,
  ChavesDeIdentidadeEmFaltaError,
  ChaveDesconhecidaError,
  ChaveMalFormadaError,
  EmbrulhoInvalidoError,
  EnvKeyProvider,
  EpocaInvalidaError,
  OCTETOS_DE_CHAVE,
  REF_CHAVE_DE_EPOCA,
  REF_CHAVE_DE_PESQUISA,
  REF_KEK,
  SecretsKeyProvider,
  VARIAVEL_DE_AMBIENTE,
  epocaDe,
  epocaValida,
  exigirAmbienteDoKeyProvider,
  exigirChavesNoArranque,
  gerarChaveVersionada,
  kidValido,
} from "./chaves.ts";
export type {
  ChaveDoArranque,
  DekEmbrulhada,
  EnvKeyProviderOpcoes,
  KeyProvider,
  SecretsKeyProviderOpcoes,
} from "./chaves.ts";

export {
  CifraInvalidaError,
  IdentificadorInvalidoError,
  OCTETOS_DE_HMAC,
  OCTETOS_DE_SUJEITO_REF,
  TIPOS,
  cifrar,
  contextoDaCifra,
  contextoDoEmbrulho,
  decifrar,
  hmacDePesquisa,
  normalizarBsuid,
  normalizarTelefone,
  normalizarUuid,
  novaDek,
  sujeitoRefDe,
} from "./cripto.ts";
export type { CampoCifrado, Tipo } from "./cripto.ts";

export {
  CONTADORES_DE_IDENTIDADE,
  ClienteInvalidoError,
  ContactoApagadoError,
  FichaInesperadaError,
  TelefoneDeOutroContactoError,
  ContactoDesconhecidoError,
  DekDestruidaError,
  FINALIDADES,
  Identidade,
  IdentidadeInconsistenteError,
  KidInvalidoError,
  KidNaoActualError,
  KidReutilizadoError,
  LOTE_DE_ROTACAO,
  METRICA_APAGAR,
  METRICA_LER,
  METRICA_REPETICOES,
  METRICA_RESOLVER,
  METRICA_RODAR,
  PedidoSemIdentificadorError,
  RetencaoInvalidaError,
  RotacaoEmCursoError,
  SemChaveActualError,
  TENTATIVAS,
} from "./contactos.ts";
export type {
  Abridor,
  ClienteDeIdentidade,
  ContactoResolvido,
  ContextoDeFusao,
  Desfecho,
  EndpointsDoContacto,
  EventoContactMerged,
  Finalidade,
  GanchoDeFusao,
  Linha,
  OpcoesDaLeitura,
  OpcoesDeIdentidade,
  OpcoesDeRotacao,
  PedidoDeResolucao,
  ResultadoDaRotacao,
  ResultadoDoReembrulho,
  ResultadoDeIniciarRotacao,
  ResultadoDoApagamento,
  ResultadoSql,
  Selado,
  Selador,
} from "./contactos.ts";

export {
  DIAS_DA_MORADA_USADA,
  HORAS_DA_MORADA_POR_USAR,
  MAXIMO_DA_REFERENCIA,
  iniciarMorada,
  juntarAMorada,
  juntarPin,
  lerMorada,
  lerMoradaPorUsar,
  lerMoradas,
  pinValido,
} from "./moradas.ts";
export type { EstadoDaMorada, MoradaEmClaro, Pin, TextoDaMorada } from "./moradas.ts";

export {
  ChaveDeCorrelacaoEmFaltaError,
  CorrelacaoDoCofre,
  DIAS_DE_RETENCAO_DO_PSEUDONIMO,
  DOMINIO_DA_CORRELACAO,
  REF_CHAVE_DE_CORRELACAO,
  VALOR_LIGADA,
  VARIAVEL_DA_CORRELACAO,
  correlacaoDoAmbiente,
  correlacaoDoAmbienteDoProcesso,
  estadoDaCorrelacao,
  exigirChaveDeCorrelacao,
  pseudonimoSemTenant,
} from "./correlacao.ts";
export type { ChaveDeCorrelacao, EstadoDaCorrelacao, FonteDaCorrelacao } from "./correlacao.ts";

export * as CONSULTAS from "./consultas.ts";
