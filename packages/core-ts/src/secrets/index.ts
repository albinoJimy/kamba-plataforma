/**
 * `@kamba/core-ts/secrets` — a porta de segredos (KAM-010).
 *
 * ```ts
 * import { EnvSecretProvider, Secrets } from "@kamba/core-ts/secrets";
 *
 * const secrets = await Secrets.arrancar({
 *   servico: "gwy",
 *   provider: new EnvSecretProvider({ ambiente: "dev" }),
 *   obrigatorios: ["meta_app_secret", "meta_verify_token"],
 * });
 *
 * const [actual, anterior] = await secrets.getRing("meta_app_secret");
 * ```
 *
 * Trocar de implementação é trocar a linha do `provider` — é esse o conteúdo
 * verificável de «trocar de implementação é só configuração», e a suite
 * `tests/secrets.contrato.test.ts` corre a mesma bateria sobre as três.
 */

export {
  AMBIENTES,
  AmbienteErradoError,
  CofreInacessivelError,
  SecretAusenteError,
  SecretRefInvalidaError,
  anel,
  familiaDaRef,
  isAmbiente,
  validarRef,
} from "./port.ts";
export type {
  Ambiente,
  SecretProvider,
  SecretRef,
  SecretRing,
  SecretRingTuple,
} from "./port.ts";

export {
  EnvSecretProvider,
  PREFIXO,
  SUFIXO_ANTERIOR,
  VERSOES,
  nomeDaVariavel,
} from "./env.ts";
export type { EnvSecretProviderOpcoes, ProcessEnv } from "./env.ts";

export {
  KidRepetidoNoCofreError,
  OCTETOS_DA_CHAVE_VERSIONADA,
  ROTULOS_POSICIONAIS,
  chaveDoValor,
  kidDoValor,
  kidsDasVersoes,
  rotuloPosicional,
  separarKid,
} from "./kid.ts";

export { OpenBaoFakeProvider } from "./openbao-fake.ts";
export type { OpenBaoFakeOpcoes } from "./openbao-fake.ts";

export {
  FamiliaInvalidaError,
  OCTETOS_DO_SUFIXO,
  SemEscritaError,
  cunharRef,
  validarFamilia,
} from "./escrita.ts";
export type { SecretWriter } from "./escrita.ts";

export {
  A_CONFIRMAR,
  DopplerSecretProvider,
  interpretarDescargaPlana,
  transportePorFetch,
} from "./doppler.ts";
export type {
  DopplerOpcoes,
  Interpretar,
  PedidoHttp,
  RespostaHttp,
  Transporte,
} from "./doppler.ts";

export {
  A_CONFIRMAR_ESCRITA,
  DopplerGravador,
  FAMILIAS_DAS_CHAVES_DO_LLM,
  FamiliaNaoGravavelError,
  PROJECTO_DAS_CHAVES_POR_OMISSAO,
  VARIAVEL_DO_PROJECTO,
  corpoDoPedido,
  transporteDeEscritaPorFetch,
} from "./gravacao.ts";
export type {
  DopplerGravadorOpcoes,
  GravadorDeSegredo,
  PedidoHttpDeEscrita,
  TransporteDeEscrita,
} from "./gravacao.ts";

export {
  CofrePorFamilia,
  EscritorPeloGravador,
  FAMILIAS_DOS_TOKENS_DO_WABA,
  PROJECTO_DO_WABA_POR_OMISSAO,
  REF_DA_ESCRITA_DO_WABA,
  REF_DA_LEITURA_DO_WABA,
  VARIAVEL_DO_PROJECTO_DO_WABA,
  cofreDeEscritaDosTokensDoWaba,
  cofreDosTokensDoWaba,
  leitorDoProjectoDoWaba,
} from "./tokens_do_waba.ts";
export type { LeitorDoProjecto, OpcoesDoProjectoDoWaba } from "./tokens_do_waba.ts";

export {
  FAMILIAS_DO_ATENDIMENTO,
  PROJECTO_DO_ATENDIMENTO_POR_OMISSAO,
  REF_DA_ESCRITA_DAS_CHAVES,
  REF_DA_ESCRITA_DO_ATENDIMENTO,
  REF_DA_LEITURA_DO_ATENDIMENTO,
  VARIAVEL_DO_PROJECTO_DO_ATENDIMENTO,
  cofreDeConferenciaDoAtendimento,
  cofreDeEscritaDasChavesDoLlm,
  cofreDeEscritaDoAtendimento,
  cofreDoAtendimento,
} from "./atendimento.ts";
export type { CofreDaLigacao, CofreDeUmProjecto, FamiliaDoAtendimento } from "./atendimento.ts";

export { ArranqueAbortadoError, Secrets, TTL_ULTIMO_VALOR_MS } from "./arranque.ts";
export type { SecretsOpcoes } from "./arranque.ts";
