/**
 * As dependências reais do `POST /internal/channels` (KAM-443).
 *
 * O `canais.ts` diz o que a rota responde; este ficheiro diz com que é que ela corre
 * no processo a sério: a transacção como `kamba_batch`, a Graph, e o cofre que guarda
 * o *token* de cada WABA. Só o `canais_servidor.ts` o importa: o `server.ts` recebe a
 * Internet e não pode ter nada disto no processo (KAM-515).
 *
 * ## O arranque diz o que falta
 *
 * Regista um de quatro desfechos, e só dois servem a rota. Nos outros dois o processo
 * sai com 1:
 *
 *     canais_internos_montados          tudo o que é preciso
 *     canais_internos_sem_meta          a rota responde, e uma ligação nova dá 503
 *     canais_internos_desligados        sem credencial e sem base
 *     canais_internos_mal_configurados  só uma das duas, ou a URL não serve
 *
 * O `error_code` diz o que falta, por uma etiqueta fixa. Nenhum valor sai no registo.
 *
 * ## O papel
 *
 * O tecto de dez clientes por sete dias é da nossa app perante a Meta, e conta-se
 * sobre todos os tenants: só o `kamba_batch` o vê (`docs/onboarding-canal.md` §2.7).
 * Um `kamba_app` aqui contava zero e o tecto deixava de existir em silêncio, pelo que
 * cada transacção confere o `current_user` antes de correr.
 */

import { vigiarConjunto } from "@kamba/core-ts";
import type { Logger } from "@kamba/core-ts/logger";
import {
  type Buscar,
  type ClienteSql,
  type Cofre,
  type Graph,
  GraphHttp,
  Onboarding,
  REF_DA_KEK,
  type VoltaDoRegisto,
  apagarPinsDeEncerradas,
  kekParaCifrar,
  registarNumeros,
  versaoDaGraph,
} from "@kamba/core-ts/onboarding";
import { ANFITRIAO_DA_GRAPH } from "@kamba/core-ts/outbound";
import {
  SecretAusenteError,
  type SecretProvider,
  type Transporte,
  type TransporteDeEscrita,
  REF_DA_ESCRITA_DO_WABA,
  cofreDeEscritaDosTokensDoWaba,
} from "@kamba/core-ts/secrets";
import pg from "pg";

import { type DependenciasDosCanais, SemMetaError } from "./canais.ts";
import { REF_DA_CREDENCIAL_DOS_CANAIS } from "./segredos.ts";

/** A ligação à base desta rota, como `kamba_batch` (*proposta*). */
export const VARIAVEL_DA_BASE_DOS_CANAIS = "KAMBA_GWY_CANAIS_DB_URL";

/** O `app_id` da nossa app da Meta. Não é segredo: o navegador do dono também o recebe. */
export const VARIAVEL_DO_APP_ID = "KAMBA_META_APP_ID";

/** O papel com que a rota escreve. */
export const PAPEL_DOS_CANAIS = "kamba_batch";

/** Quantas ligações esta rota abre, no máximo, por réplica. Entra na conta do `infra/ligacoes.yaml`. */
const LIGACOES_DOS_CANAIS = 2;

/** Quanto se espera por uma resposta da Meta (*proposta*): com uma transacção aberta, não há espera sem fim. */
export const TECTO_DA_GRAPH_MS = 10_000;

/**
 * A vertical com que o canal nasce.
 *
 * shortcut: todos os canais nascem `vendedor`, revê-se quando a vertical de Serviços
 * for ligada: nenhuma fonte diz hoje a vertical de uma loja antes de o canal existir.
 */
const VERTICAL = "vendedor";

/** O interruptor da ligação de números, o mesmo do `onboarding-web` (KAM-592). Só `ligada` o liga. */
export const VARIAVEL_DE_LIGAR_NUMERO = "KAMBA_LIGAR_NUMERO";

export function ligarNumeroLigado(env: Readonly<Record<string, string | undefined>>): boolean {
  return env[VARIAVEL_DE_LIGAR_NUMERO]?.trim() === "ligada";
}

export type DesfechoDosCanais =
  | "canais_internos_montados"
  | "canais_internos_sem_meta"
  | "canais_internos_desligados"
  | "canais_internos_mal_configurados";

/** O que o arranque recebe. */
export interface CanaisInternos {
  readonly desfecho: DesfechoDosCanais;
  /** `undefined` quando a rota não se serve. */
  readonly canais: DependenciasDosCanais | undefined;
  /** Regista na Meta os números novos que esperam, e apaga o PIN das lojas encerradas (KAM-548). `undefined` sem com que falar com ela. */
  readonly registar: (() => Promise<VoltaDoRegisto>) | undefined;
  /** Fecha as ligações à base. */
  fechar(): Promise<void>;
}

/** A ligação não é do papel que a rota exige. A mensagem não leva a URL. */
export class PapelDosCanaisError extends Error {
  override readonly name = "PapelDosCanaisError";

  constructor() {
    super(`a ligacao de ${VARIAVEL_DA_BASE_DOS_CANAIS} tem de ser do ${PAPEL_DOS_CANAIS}`);
  }
}

/** O que se injecta nos ensaios. No processo, nada disto se passa. */
export interface PortasDeEnsaio {
  readonly buscar?: Buscar;
  readonly transporte?: Transporte;
  readonly transporteDeEscrita?: TransporteDeEscrita;
}

/** A Graph de um processo sem a configuração da Meta: recusa antes de o `code` sair. */
const GRAPH_SEM_META: Graph = {
  trocarCode: () => Promise.reject(new SemMetaError()),
  subscrever: () => Promise.reject(new SemMetaError()),
  lerSubscricoes: () => Promise.reject(new SemMetaError()),
  anularSubscricao: () => Promise.reject(new SemMetaError()),
  registarNumero: () => Promise.reject(new SemMetaError()),
};

/** O cofre correspondente. Nunca chega a ser chamado: a troca vem antes. */
const COFRE_SEM_META: Cofre = {
  get: () => Promise.reject(new SemMetaError()),
  getRing: () => Promise.reject(new SemMetaError()),
  versions: () => Promise.reject(new SemMetaError()),
  cunhar: () => Promise.reject(new SemMetaError()),
  revogar: () => Promise.reject(new SemMetaError()),
};

/** Lê um segredo, ou `null` se não existir. Outro erro sobe. */
async function lerOuNada(ler: () => Promise<string>): Promise<string | null> {
  try {
    return await ler();
  } catch (erro) {
    if (erro instanceof SecretAusenteError) return null;
    throw erro;
  }
}

/**
 * A KEK cifra? Confere-se no arranque e não na primeira loja: o `Onboarding` só a lê
 * depois de trocar o `code`, e uma KEK sem `kid` estável perdia-o.
 */
async function kekServe(provider: SecretProvider): Promise<boolean> {
  try {
    const [kid] = await provider.versions(REF_DA_KEK); // kamba:secrets-inventory dinamico a constante REF_DA_KEK e a dona do nome; alcanca kek_token_cliente
    const valor = await provider.get(REF_DA_KEK); // kamba:secrets-inventory dinamico a constante REF_DA_KEK e a dona do nome; alcanca kek_token_cliente
    if (kid === undefined) return false;
    kekParaCifrar(kid, valor);
    return true;
  } catch {
    return false;
  }
}

/** A Graph e o cofre reais, ou a etiqueta do que falta. */
async function ladoDaMeta(
  env: Readonly<Record<string, string | undefined>>,
  provider: SecretProvider,
  appSecret: string,
  portas: PortasDeEnsaio,
): Promise<{ readonly graph: Graph; readonly cofre: Cofre } | { readonly falta: string }> {
  const appId = (env[VARIAVEL_DO_APP_ID] ?? "").trim();
  if (appId === "") return { falta: "sem_app_id" };
  const escrita = await lerOuNada(() => provider.get(REF_DA_ESCRITA_DO_WABA)); // kamba:secrets-inventory dinamico a constante REF_DA_ESCRITA_DO_WABA e a dona do nome; alcanca doppler_meta_tokens_escrita
  if (escrita === null) return { falta: "sem_token_de_escrita" };
  if (!(await kekServe(provider))) return { falta: "sem_kek" };
  const buscar: Buscar =
    portas.buscar ?? ((url, o) => fetch(url, { ...o, signal: AbortSignal.timeout(TECTO_DA_GRAPH_MS) }));
  return {
    graph: new GraphHttp({ base: ANFITRIAO_DA_GRAPH, versao: versaoDaGraph(env), appId, appSecret, buscar }),
    cofre: cofreDeEscritaDosTokensDoWaba({
      base: provider,
      env,
      tokenDeEscrita: escrita,
      ...(portas.transporte === undefined ? {} : { transporte: portas.transporte }),
      ...(portas.transporteDeEscrita === undefined ? {} : { transporteDeEscrita: portas.transporteDeEscrita }),
    }),
  };
}

/** Uma ligação emprestada do conjunto. */
interface LigacaoEmprestada extends ClienteSql {
  release(erro?: Error): void;
}

/**
 * A transacção de cada pedido: `BEGIN`, o papel conferido, o corpo, `COMMIT`; e
 * `ROLLBACK` se algo levantar. Uma ligação que nem o `ROLLBACK` aceita não volta ao
 * conjunto.
 */
export function transaccaoDosCanais(
  ligar: () => Promise<LigacaoEmprestada>,
  servico: (sql: ClienteSql) => Onboarding,
): DependenciasDosCanais["comTransaccao"] {
  return async (corpo) => {
    const ligacao = await ligar();
    let estragada: Error | undefined;
    try {
      await ligacao.query("BEGIN");
      const { rows } = await ligacao.query<{ papel: string }>("SELECT current_user::text AS papel");
      if (rows[0]?.papel !== PAPEL_DOS_CANAIS) throw new PapelDosCanaisError();
      const resultado = await corpo(servico(ligacao));
      await ligacao.query("COMMIT");
      return resultado;
    } catch (erro) {
      try {
        await ligacao.query("ROLLBACK");
      } catch (falha) {
        estragada = falha instanceof Error ? falha : new Error("rollback falhou");
      }
      throw erro;
    } finally {
      ligacao.release(estragada);
    }
  };
}

/** O que o arranque dá. */
export interface OpcoesDosCanais {
  readonly env: Readonly<Record<string, string | undefined>>;
  readonly provider: SecretProvider;
  /** O App Secret já lido pelo arranque. */
  readonly appSecret: string;
  readonly log: Logger;
  readonly portas?: PortasDeEnsaio;
}

/** Sem rota: quem arranca sai. */
function fora(desfecho: DesfechoDosCanais): CanaisInternos {
  return { desfecho, canais: undefined, registar: undefined, fechar: async () => {} };
}

/**
 * Monta as dependências reais da rota, ou diz no registo porque não as há. Não levanta:
 * um cofre que falha aqui, ou uma `META_GRAPH_VERSION` sem forma, sai pela mesma etiqueta.
 */
export async function montarCanaisInternos(o: OpcoesDosCanais): Promise<CanaisInternos> {
  try {
    return await montar(o);
  } catch (erro) {
    o.log.excepcao(erro, "canais_internos_mal_configurados");
    return fora("canais_internos_mal_configurados");
  }
}

async function montar(o: OpcoesDosCanais): Promise<CanaisInternos> {
  const { env, provider, log } = o;

  const url = (env[VARIAVEL_DA_BASE_DOS_CANAIS] ?? "").trim();
  const credencial = await lerOuNada(() => provider.get(REF_DA_CREDENCIAL_DOS_CANAIS)); // kamba:secrets-inventory dinamico a constante REF_DA_CREDENCIAL_DOS_CANAIS do segredos.ts e a dona do nome; alcanca gwy_canais_token
  if (url === "" && credencial === null) {
    log.info({ outcome: "canais_internos_desligados" });
    return fora("canais_internos_desligados");
  }
  const falta = credencial === null ? "sem_credencial" : url === "" ? "sem_base" : URL.canParse(url) ? null : "url_invalida";
  if (credencial === null || falta !== null) {
    log.error({ outcome: "canais_internos_mal_configurados", error_code: falta ?? "sem_credencial" });
    return fora("canais_internos_mal_configurados");
  }

  const meta = await ladoDaMeta(env, provider, o.appSecret, o.portas ?? {});
  const { graph, cofre } = "falta" in meta ? { graph: GRAPH_SEM_META, cofre: COFRE_SEM_META } : meta;

  const pool = new pg.Pool({
    connectionString: url,
    max: LIGACOES_DOS_CANAIS,
    connectionTimeoutMillis: 10_000,
    // Dois pedidos do mesmo número: o segundo espera pela transacção do primeiro, que fala com a Meta e com o
    // cofre lá dentro, e só depois sabe se responde 200 ou 409. Cinco chamadas de 10 s no caminho sem falha.
    lock_timeout: 55_000,
    statement_timeout: 60_000,
    query_timeout: 65_000,
    // Entre duas instruções cabem a troca com a Meta e a escrita no cofre, cada uma com o seu tecto de 10 s.
    idle_in_transaction_session_timeout: 60_000,
    application_name: "gwy:canais",
  });
  vigiarConjunto(pool, "canais_ligacao_caiu", log);

  const desfecho: DesfechoDosCanais = "falta" in meta ? "canais_internos_sem_meta" : "canais_internos_montados";
  if ("falta" in meta) log.warn({ outcome: desfecho, error_code: meta.falta });
  else log.info({ outcome: desfecho });

  return {
    desfecho,
    canais: {
      credencial,
      comTransaccao: transaccaoDosCanais(
        () => pool.connect() as unknown as Promise<LigacaoEmprestada>,
        (sql) => new Onboarding({ sql, graph, cofre, vertical: VERTICAL, log }),
      ),
    },
    // O conjunto dá uma ligação por instrução: nenhuma fica presa enquanto se fala com a Meta.
    registar: "falta" in meta ? undefined : async () => {
      const o = { sql: pool as unknown as ClienteSql, graph, cofre, log };
      const volta = await registarNumeros(o);
      await apagarPinsDeEncerradas(o);
      return volta;
    },
    fechar: () => pool.end(),
  };
}
