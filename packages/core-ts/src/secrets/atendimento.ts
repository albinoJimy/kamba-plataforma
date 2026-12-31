/**
 * Os três segredos do atendimento de cada loja, pelo projecto Doppler deles (KAM-448).
 *
 * O padrão é o do KAM-332 para o *token* de cada WABA (ADR-L002 §9): o nome de
 * cada segredo leva o `tenant_id`, nenhum compose o consegue declarar, e por
 * isso vivem num projecto só deles e lêem-se pela API. Uma loja nova não pede
 * reinício de ninguém.
 *
 * ```text
 * doppler_atendimento_escrita    onboarding-lote    cria, confere e apaga
 * doppler_atendimento_leitura    worker-canal-hnd   lê os três
 *                                agr                lê o chatwoot_bot_secret
 *                                onboarding-lote    o gate da activação lê por ele
 * ```
 *
 * O projecto à parte, e não o dos *tokens* da Meta, porque quem lê um não precisa
 * do outro. **Criar o projecto e os dois *tokens* é do fundador, fora do
 * repositório** (*proposta*). Até lá os processos leem as três famílias do
 * ambiente, como antes, que é o que serve a loja de ensaio de `staging`.
 */

import { DopplerSecretProvider, transportePorFetch, type Transporte } from "./doppler.ts";
import { EspelhoDoProjecto } from "./espelho.ts";
import {
  DopplerGravador,
  PROJECTO_DAS_CHAVES_POR_OMISSAO,
  VARIAVEL_DO_PROJECTO,
  transporteDeEscritaPorFetch,
  type TransporteDeEscrita,
} from "./gravacao.ts";
import { CONFIGURACAO_DO_DOPPLER, SecretAusenteError, type SecretProvider, type SecretRef } from "./port.ts";
import { CofrePorFamilia } from "./tokens_do_waba.ts";

/** As três famílias, uma instância por loja: `<familia>/<tenant_id>`. */
export const FAMILIAS_DO_ATENDIMENTO = ["chatwoot_bot_token", "chatwoot_user_token", "chatwoot_bot_secret"] as const;
export type FamiliaDoAtendimento = (typeof FAMILIAS_DO_ATENDIMENTO)[number];

/** O nome do projecto, quando o ambiente não o diz. *Proposta*. */
export const PROJECTO_DO_ATENDIMENTO_POR_OMISSAO = "kamba-atendimento";

/** A variável que nomeia o projecto. Não é segredo: é configuração. */
export const VARIAVEL_DO_PROJECTO_DO_ATENDIMENTO = "KAMBA_ATENDIMENTO_PROJECTO";

/** O *service token* de leitura, como referência do cofre do processo. */
export const REF_DA_LEITURA_DO_ATENDIMENTO = "doppler_atendimento_leitura";

/** O *service token* de escrita, como referência do cofre do processo. */
export const REF_DA_ESCRITA_DO_ATENDIMENTO = "doppler_atendimento_escrita";

/** O *service token* de escrita do projecto das chaves virtuais (KAM-250). */
export const REF_DA_ESCRITA_DAS_CHAVES = "doppler_llm_chaves_escrita";

type Env = Readonly<Record<string, string | undefined>>;

function doProjecto(base: SecretProvider, env: Env, tokenServico: string) {
  return {
    ambiente: base.ambiente,
    projecto: env[VARIAVEL_DO_PROJECTO_DO_ATENDIMENTO]?.trim() || PROJECTO_DO_ATENDIMENTO_POR_OMISSAO,
    config: CONFIGURACAO_DO_DOPPLER[base.ambiente],
    tokenServico,
  };
}

async function lerOuNada(ler: () => Promise<string>): Promise<string | null> {
  try {
    return await ler();
  } catch (erro) {
    if (erro instanceof SecretAusenteError) return null;
    throw erro;
  }
}

/**
 * O cofre de quem **lê** os segredos do atendimento: o `base`, com as três
 * famílias servidas pelo projecto se o *token* de leitura estiver no `base`.
 *
 * O projecto em baixo não impede o arranque: as passagens a uma pessoa ficam por
 * abrir e repetem-se, e o processo continua. Ler não vai à rede (`./espelho.ts`);
 * o `renovar` devolvido é o dos ensaios.
 */
export async function cofreDoAtendimento(o: {
  readonly base: SecretProvider;
  readonly env: Env;
  readonly transporte?: Transporte;
  readonly aoMudar?: (codigo: string | null) => void;
  readonly agora?: () => number;
}): Promise<{
  readonly cofre: SecretProvider;
  readonly semProjecto: "sem_token_de_leitura" | null;
  readonly renovar: () => Promise<boolean>;
}> {
  const token = await lerOuNada(() => o.base.get(REF_DA_LEITURA_DO_ATENDIMENTO)); // kamba:secrets-inventory dinamico a constante REF_DA_LEITURA_DO_ATENDIMENTO deste ficheiro e a dona do nome; alcanca doppler_atendimento_leitura
  if (token === null) return { cofre: o.base, semProjecto: "sem_token_de_leitura", renovar: async () => true };
  const opcoes = { ...doProjecto(o.base, o.env, token), transporte: o.transporte ?? transportePorFetch, ttlDescargaMs: Infinity };
  const projecto = new EspelhoDoProjecto({
    abrir: () => new DopplerSecretProvider(opcoes),
    ...(o.aoMudar === undefined ? {} : { aoMudar: o.aoMudar }),
    ...(o.agora === undefined ? {} : { agora: o.agora }),
  });
  await projecto.manter();
  return {
    cofre: new CofrePorFamilia({ base: o.base, projecto, familias: FAMILIAS_DO_ATENDIMENTO, saudeSoDaBase: true }),
    semProjecto: null,
    renovar: () => projecto.renovar(),
  };
}

/** O cofre de quem liga, confere e retira uma loja. Só as famílias do projecto dele. */
export interface CofreDaLigacao {
  /** Os valores que existem, por referência, de **uma** leitura nova. Levanta com o cofre em baixo. */
  ler(refs: readonly SecretRef[]): Promise<ReadonlyMap<SecretRef, string>>;
  gravar(ref: SecretRef, valor: string): Promise<void>;
  /** Idempotente: o que já não existe conta como apagado. */
  apagar(ref: SecretRef): Promise<void>;
}

/** O de escrita também diz que nomes o projecto tem (KAM-537), sem os valores: é por eles que se procura o que ficou sem loja. */
export interface CofreDeUmProjecto extends CofreDaLigacao {
  nomes(): Promise<readonly string[]>;
}

/** Os que existem, por referência, sempre de uma descarga nova: outro processo pode ter gravado ou apagado. */
function sempreDeNovo(leitor: DopplerSecretProvider): CofreDaLigacao["ler"] {
  return async (refs) => {
    leitor.descartarDescarga();
    const lidos = new Map<SecretRef, string>();
    for (const ref of refs) {
      const valor = await lerOuNada(() => leitor.get(ref)); // kamba:secrets-inventory dinamico a porta a delegar no leitor do projecto; alcanca chatwoot_bot_token, chatwoot_user_token, chatwoot_bot_secret e litellm_virtual_key
      if (valor !== null) lidos.set(ref, valor);
    }
    return lidos;
  };
}

/**
 * O cofre do gate da activação, ou `null` sem o *token* de **leitura**. Lê por ele, e
 * não pelo de escrita: é o que o `worker-canal-hnd` e o `agr` usam, e com o de escrita
 * uma loja abria com os segredos gravados e ninguém capaz de os ler.
 */
export async function cofreDeConferenciaDoAtendimento(o: {
  readonly base: SecretProvider;
  readonly env: Env;
  readonly transporte?: Transporte;
}): Promise<Pick<CofreDaLigacao, "ler"> | null> {
  const token = await lerOuNada(() => o.base.get(REF_DA_LEITURA_DO_ATENDIMENTO)); // kamba:secrets-inventory dinamico a constante REF_DA_LEITURA_DO_ATENDIMENTO deste ficheiro e a dona do nome; alcanca doppler_atendimento_leitura
  if (token === null) return null;
  const leitor = new DopplerSecretProvider({ ...doProjecto(o.base, o.env, token), transporte: o.transporte ?? transportePorFetch });
  return { ler: sempreDeNovo(leitor) };
}

/**
 * O cofre da ligação, ou `null` sem o *token* de escrita. Um só *token*: o de
 * escrita também lê, e é a leitura de volta que confirma o que se gravou.
 */
export async function cofreDeEscritaDoAtendimento(o: OpcoesDoCofreDeEscrita): Promise<CofreDeUmProjecto | null> {
  const token = await lerOuNada(() => o.base.get(REF_DA_ESCRITA_DO_ATENDIMENTO)); // kamba:secrets-inventory dinamico a constante REF_DA_ESCRITA_DO_ATENDIMENTO deste ficheiro e a dona do nome; alcanca doppler_atendimento_escrita
  return token === null ? null : cofreDeEscrita(doProjecto(o.base, o.env, token), FAMILIAS_DO_ATENDIMENTO, o);
}

/**
 * O cofre das chaves virtuais do LiteLLM (KAM-250), para a criação de lojas (KAM-530):
 * ler, gravar e apagar no projecto delas. `null` sem o *token* de escrita.
 */
export async function cofreDeEscritaDasChavesDoLlm(o: OpcoesDoCofreDeEscrita): Promise<CofreDeUmProjecto | null> {
  const token = await lerOuNada(() => o.base.get(REF_DA_ESCRITA_DAS_CHAVES)); // kamba:secrets-inventory dinamico a constante REF_DA_ESCRITA_DAS_CHAVES deste ficheiro e a dona do nome; alcanca doppler_llm_chaves_escrita
  if (token === null) return null;
  const projecto = o.env[VARIAVEL_DO_PROJECTO]?.trim() || PROJECTO_DAS_CHAVES_POR_OMISSAO;
  return cofreDeEscrita({ ...doProjecto(o.base, o.env, token), projecto }, ["litellm_virtual_key"], o);
}

interface OpcoesDoCofreDeEscrita {
  readonly base: SecretProvider;
  readonly env: Env;
  readonly transporte?: Transporte;
  readonly transporteDeEscrita?: TransporteDeEscrita;
}

function cofreDeEscrita(
  comum: ReturnType<typeof doProjecto>,
  familias: readonly string[],
  o: Pick<OpcoesDoCofreDeEscrita, "transporte" | "transporteDeEscrita">,
): CofreDeUmProjecto {
  const leitor = new DopplerSecretProvider({ ...comum, transporte: o.transporte ?? transportePorFetch });
  const gravador = new DopplerGravador({ ...comum, transporte: o.transporteDeEscrita ?? transporteDeEscritaPorFetch, familias });
  return {
    ler: sempreDeNovo(leitor),
    nomes: () => leitor.nomes(),
    gravar: (ref, valor) => gravador.gravar(ref, valor),
    apagar: (ref) => gravador.apagar(ref),
  };
}
