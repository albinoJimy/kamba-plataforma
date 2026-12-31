/**
 * O *token* de cada WABA pelo projecto Doppler dele (KAM-332; decisão do
 * fundador de 2026-12-09, P1 = A, no bloco do KAM-248).
 *
 * O padrão é o do KAM-250 para as chaves virtuais do LiteLLM (ADR-L002 §7): um
 * projecto Doppler só para estes segredos, com dois *service tokens* — o de
 * escrita para quem grava o *token* depois do Embedded Signup, o de leitura para
 * o `onboarding-lote` (a fase `canal` do encerramento) e o
 * `worker-canal-consumidor`. **Criar o projecto e os dois *tokens* é do fundador,
 * fora do repositório**; até lá, um processo sem o *token* de leitura serve a
 * família pelo cofre do ambiente, como antes, e a fase `canal` pára com
 * `sem_segredo` e alerta: nada finge.
 *
 * Duas peças, e nenhuma lê a forma da API: essa é a do `DopplerSecretProvider`
 * e do `DopplerGravador`, com o que falta confirmar no `A_CONFIRMAR` e no
 * `A_CONFIRMAR_ESCRITA` deles.
 *
 * - `CofrePorFamilia`: um `SecretProvider` que serve as famílias do projecto
 *   pelo leitor dele e o resto pelo cofre do processo. A KEK que abre o
 *   criptograma (`kek_token_cliente`) **não** vem do projecto: fica no ambiente,
 *   pelo que quem lê o projecto sem a KEK só vê criptogramas.
 * - `EscritorPeloGravador`: um `SecretWriter` sobre o `DopplerGravador`, que
 *   cunha a referência e grava, e revoga apagando.
 */

import { DopplerSecretProvider, transportePorFetch, type Transporte } from "./doppler.ts";
import { cunharRef, type SecretWriter } from "./escrita.ts";
import { DopplerGravador, transporteDeEscritaPorFetch, type TransporteDeEscrita } from "./gravacao.ts";
import {
  CONFIGURACAO_DO_DOPPLER,
  CofreInacessivelError,
  SecretAusenteError,
  type Ambiente,
  type SecretProvider,
  type SecretRef,
  type SecretRingTuple,
  familiaDaRef,
  validarRef,
} from "./port.ts";

/**
 * As famílias que vivem no projecto dos *tokens* de cada WABA: o *token* e o PIN
 * do número, que o Embedded Signup cunha no mesmo cofre (`onboarding.ts`) e cujo
 * nome depende do canal pela mesma razão.
 */
export const FAMILIAS_DOS_TOKENS_DO_WABA = ["meta_client_token", "meta_pin_2fa"] as const;

/** O nome do projecto, quando o ambiente não o diz: decisão do fundador de 2026-12-10. */
export const PROJECTO_DO_WABA_POR_OMISSAO = "kamba-meta-tokens";

/** A variável que nomeia o projecto. Não é segredo: é configuração. */
export const VARIAVEL_DO_PROJECTO_DO_WABA = "KAMBA_META_TOKENS_PROJECTO";

/** O *service token* de leitura, como referência do cofre do processo. */
export const REF_DA_LEITURA_DO_WABA = "doppler_meta_tokens_leitura";

/** O *service token* de escrita, como referência do cofre do processo. */
export const REF_DA_ESCRITA_DO_WABA = "doppler_meta_tokens_escrita";

/** O que o leitor do projecto tem de ter, além da porta: esquecer a descarga. */
export type LeitorDoProjecto = SecretProvider & { descartarDescarga(): void };

/**
 * Serve as `familias` pelo `projecto` e o resto pelo `base`.
 *
 * Um segredo ausente no projecto lê-se **uma** segunda vez com a descarga
 * esquecida: o *token* de um WABA ligado depois da última descarga não espera o
 * TTL dela. Ausente à segunda, sobe — não se procura no `base`, que serviria um
 * criptograma velho de um canal religado.
 */
export class CofrePorFamilia implements SecretProvider {
  readonly nome: string;
  readonly ambiente: Ambiente;
  readonly #base: SecretProvider;
  readonly #projecto: LeitorDoProjecto;
  readonly #familias: ReadonlySet<string>;
  readonly #saudeSoDaBase: boolean;

  constructor(o: {
    readonly base: SecretProvider;
    readonly projecto: LeitorDoProjecto;
    readonly familias: readonly string[];
    /** `true`: o projecto em baixo não impede o arranque; só falham as famílias dele (KAM-448). */
    readonly saudeSoDaBase?: boolean;
  }) {
    if (o.base.ambiente !== o.projecto.ambiente) {
      throw new Error(`os dois cofres são de ambientes diferentes: ${o.base.ambiente} e ${o.projecto.ambiente}`);
    }
    if (o.familias.length === 0) throw new Error("um cofre por família sem famílias é o cofre base");
    this.nome = `${o.base.nome}+${o.projecto.nome}`;
    this.ambiente = o.base.ambiente;
    this.#base = o.base;
    this.#projecto = o.projecto;
    this.#familias = new Set(o.familias);
    this.#saudeSoDaBase = o.saudeSoDaBase === true;
  }

  async health(): Promise<void> {
    await this.#base.health();
    if (this.#saudeSoDaBase) return;
    await this.#projecto.health();
  }

  get(ref: SecretRef): Promise<string> {
    return this.#ler(ref, (c) => c.get(ref));
  }

  getRing(ref: SecretRef): Promise<SecretRingTuple> {
    return this.#ler(ref, (c) => c.getRing(ref));
  }

  versions(ref: SecretRef): Promise<readonly string[]> {
    return this.#ler(ref, (c) => c.versions(ref));
  }

  async #ler<T>(ref: SecretRef, ler: (c: SecretProvider) => Promise<T>): Promise<T> {
    if (!this.#familias.has(familiaDaRef(validarRef(ref)))) return ler(this.#base);
    try {
      return await ler(this.#projecto);
    } catch (erro) {
      if (!(erro instanceof SecretAusenteError)) throw erro;
      this.#projecto.descartarDescarga();
      return ler(this.#projecto);
    }
  }
}

/** O `SecretWriter` sobre um `DopplerGravador`: só as famílias dele. */
export class EscritorPeloGravador implements SecretWriter {
  readonly nome: string;
  readonly #gravador: Pick<DopplerGravador, "nome" | "gravar" | "apagar">;

  constructor(gravador: Pick<DopplerGravador, "nome" | "gravar" | "apagar">) {
    this.nome = gravador.nome;
    this.#gravador = gravador;
  }

  async cunhar(familia: string, valor: string): Promise<SecretRef> {
    const ref = cunharRef(familia);
    await this.#gravador.gravar(ref, valor);
    return ref;
  }

  revogar(ref: SecretRef): Promise<void> {
    return this.#gravador.apagar(ref);
  }
}

/**
 * O cofre de um processo que lê o *token* de cada WABA: o `base`, com a família
 * servida pelo projecto se o *token* de leitura estiver no `base`.
 *
 * Sem o *token* de leitura, devolve o `base` como está, e `semProjecto` diz
 * porquê (uma etiqueta fixa, para o registo): é o estado de hoje, em que a fase
 * `canal` pára com `sem_segredo`. Nenhum valor nem nome de projecto sai daqui.
 */
export async function cofreDosTokensDoWaba(
  o: OpcoesDoProjectoDoWaba,
): Promise<{ readonly cofre: SecretProvider; readonly semProjecto: "sem_token_de_leitura" | null }> {
  const leitor = await leitorDoProjectoDoWaba(o);
  if (leitor === null) return { cofre: o.base, semProjecto: "sem_token_de_leitura" };
  return { cofre: new CofrePorFamilia({ base: o.base, projecto: leitor, familias: FAMILIAS_DOS_TOKENS_DO_WABA }), semProjecto: null };
}

export interface OpcoesDoProjectoDoWaba {
  readonly base: SecretProvider;
  readonly env: Readonly<Record<string, string | undefined>>;
  readonly transporte?: Transporte;
}

/** O leitor do projecto dos *tokens*, ou `null` sem o *token* de leitura no `base`. */
export async function leitorDoProjectoDoWaba(o: OpcoesDoProjectoDoWaba): Promise<DopplerSecretProvider | null> {
  let token: string;
  try {
    token = await o.base.get(REF_DA_LEITURA_DO_WABA); // kamba:secrets-inventory dinamico a constante REF_DA_LEITURA_DO_WABA deste ficheiro e a dona do nome; alcanca doppler_meta_tokens_leitura
  } catch (erro) {
    if (erro instanceof SecretAusenteError) return null;
    throw erro;
  }
  const projecto = o.env[VARIAVEL_DO_PROJECTO_DO_WABA]?.trim() || PROJECTO_DO_WABA_POR_OMISSAO;
  return new DopplerSecretProvider({
    ambiente: o.base.ambiente,
    projecto,
    // O *slug* do Doppler (`stg`, `prd`), e não o nome do ambiente: o projecto
    // `kamba-meta-tokens` foi criado com ele.
    config: CONFIGURACAO_DO_DOPPLER[o.base.ambiente],
    tokenServico: token,
    transporte: o.transporte ?? transportePorFetch,
  });
}

/**
 * O cofre de quem **grava** o *token* de cada WABA: o GWY, na rota do Embedded Signup
 * (KAM-443). As duas famílias lêem-se e escrevem-se no projecto; o resto, com a KEK,
 * lê-se do `base`.
 *
 * Um só *service token*: o de escrita também lê, e a leitura de volta é a que a
 * compensação e a religação fazem.
 *
 * O `regravar` põe outro valor numa referência que já existe: é a passagem para a chave
 * nova (KAM-619), que muda a cifra e não o *token*.
 */
export function cofreDeEscritaDosTokensDoWaba(o: {
  readonly base: SecretProvider;
  readonly env: Readonly<Record<string, string | undefined>>;
  readonly tokenDeEscrita: string;
  readonly transporte?: Transporte;
  readonly transporteDeEscrita?: TransporteDeEscrita;
}): SecretProvider & SecretWriter & { regravar(ref: SecretRef, valor: string): Promise<void> } {
  const comum = {
    ambiente: o.base.ambiente,
    projecto: o.env[VARIAVEL_DO_PROJECTO_DO_WABA]?.trim() || PROJECTO_DO_WABA_POR_OMISSAO,
    config: CONFIGURACAO_DO_DOPPLER[o.base.ambiente],
    tokenServico: o.tokenDeEscrita,
  };
  const projecto = new DopplerSecretProvider({ ...comum, transporte: o.transporte ?? transportePorFetch });
  const leitura = new CofrePorFamilia({ base: o.base, projecto, familias: FAMILIAS_DOS_TOKENS_DO_WABA });
  const gravador = new DopplerGravador({
    ...comum,
    transporte: o.transporteDeEscrita ?? transporteDeEscritaPorFetch,
    familias: FAMILIAS_DOS_TOKENS_DO_WABA,
  });
  const escrita = new EscritorPeloGravador(gravador);
  return {
    nome: leitura.nome,
    ambiente: leitura.ambiente,
    health: () => leitura.health(),
    get: (ref) => leitura.get(ref),
    getRing: (ref) => leitura.getRing(ref),
    versions: (ref) => leitura.versions(ref),
    cunhar: (familia, valor) => escrita.cunhar(familia, valor),
    revogar: (ref) => escrita.revogar(ref),
    // Lê-se de volta do cofre, e não da descarga guardada: quem chama pára no primeiro que não ficou como se mandou.
    regravar: async (ref, valor) => {
      await gravador.gravar(ref, valor);
      projecto.descartarDescarga();
      if ((await leitura.get(ref)) !== valor) throw new CofreInacessivelError(gravador.nome, "o que se gravou não é o que se lê"); // kamba:secrets-inventory dinamico a referencia que a passagem leu da base; alcanca meta_client_token
    },
  };
}
