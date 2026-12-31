/**
 * Depois de trocar a `kek_token_cliente`: passa os *tokens* de WhatsApp guardados no cofre para a chave nova (KAM-619).
 *
 *     node services/gwy/src/passar_tokens.ts [--contar] [--no-servidor KAMBA_SECRET_…,KAMBA_SECRET_…]
 *
 * Corre no `gwy-canais`, porque é o único processo que já tem as três coisas: a chave, o *token* que escreve no projecto
 * dos *tokens* e a ligação do `kamba_batch`. Nenhum outro ganha nada com isto.
 *
 * Escreve no registo `vistas_N`, `passadas_N`, `ilegiveis_N` e `por_passar_N`, como o `passar_chaves.ts` do
 * `onboarding-web`, e a loja de cada *token* que não abre. Nunca um valor nem uma referência. Sai com 0 quando nada ficou
 * por passar nem por abrir, com 3 se ficou alguma coisa, e com 1 se falhou, também **sem dar contagem**: sem acesso ao
 * cofre não há zero que valha. Com `--contar` não escreve nada. Repetir não faz nada a mais.
 *
 * `--no-servidor`: os nomes dos *tokens* que vivem no servidor e que quem chama já conferiu lá (o `trocar`).
 *
 * O cofre aceita 60 escritas por minuto e por credencial no plano mais baixo (CONFIRMADO em
 * docs.doppler.com/docs/platform-limits, 2026-12-31), e esta é também a que liga uma loja nova: escreve-se uma de dois em
 * dois segundos, para nunca lhe tirar a vez. Uma recusa espera um minuto e recomeça: o que já passou não se toca.
 */

import { setTimeout as esperar } from "node:timers/promises";
import { parseArgs } from "node:util";

import { sairQuandoCair } from "@kamba/core-ts";
import { type DependenciasDaRecifra, type ResultadoDosTokens, recifrarTokensGuardados } from "@kamba/core-ts/keyring";
import { instalar } from "@kamba/core-ts/logger";
import {
  CofreInacessivelError,
  EnvSecretProvider,
  REF_DA_ESCRITA_DO_WABA,
  SecretAusenteError,
  type Transporte,
  type TransporteDeEscrita,
  cofreDeEscritaDosTokensDoWaba,
  isAmbiente,
} from "@kamba/core-ts/secrets";
import pg from "pg";

import { VARIAVEL_DA_BASE_DOS_CANAIS } from "./canais_internos.ts";
import { SERVICE } from "./meta.ts";

/** Quantas vezes se recomeça com o cofre a recusar, e quanto se espera (*proposta*). */
const TENTATIVAS = 5;
const ESPERA_MS = 60_000;
/**
 * Depois de cada escrita, e de cada *token* que não está no cofre, que se procura duas vezes: metade do tecto de escritas
 * do plano mais baixo (*proposta*).
 *
 * shortcut: cabem umas 800 lojas, abertas e fechadas, nos 30 minutos que o `trocar` espera; rever perto das 500.
 */
const PAUSA_MS = 2_000;

type Registo = Pick<ReturnType<typeof instalar>, "info" | "warn" | "error">;

/** O que falta para correr, pelo código que sai no registo. */
export class FaltaError extends Error {
  readonly code: string;
  constructor(code: string) {
    super(code);
    this.code = code;
  }
}

export interface PortasDaPassagem {
  readonly env: Readonly<Record<string, string | undefined>>;
  readonly sql: DependenciasDaRecifra["sql"];
  readonly log: Registo;
  readonly soContar: boolean;
  readonly noServidor: readonly string[];
  readonly transporte?: Transporte;
  readonly transporteDeEscrita?: TransporteDeEscrita;
  readonly esperar?: (ms: number) => Promise<unknown>;
}

export async function passarTokens(o: PortasDaPassagem): Promise<ResultadoDosTokens> {
  const ambiente = o.env["KAMBA_AMBIENTE"];
  if (!isAmbiente(ambiente)) throw new FaltaError("sem_ambiente");
  const base = new EnvSecretProvider({ ambiente, env: { ...o.env } });
  let tokenDeEscrita: string;
  try {
    tokenDeEscrita = await base.get(REF_DA_ESCRITA_DO_WABA); // kamba:secrets-inventory dinamico a constante REF_DA_ESCRITA_DO_WABA e a dona do nome; alcanca doppler_meta_tokens_escrita
  } catch (erro) {
    if (erro instanceof SecretAusenteError) throw new FaltaError("sem_token_de_escrita");
    throw erro;
  }
  const pausar = o.esperar ?? esperar;
  const doProjecto = cofreDeEscritaDosTokensDoWaba({
    base,
    env: o.env,
    tokenDeEscrita,
    ...(o.transporte === undefined ? {} : { transporte: o.transporte }),
    ...(o.transporteDeEscrita === undefined ? {} : { transporteDeEscrita: o.transporteDeEscrita }),
  });
  const cofre: DependenciasDaRecifra["cofre"] = {
    ...doProjecto,
    get: async (ref) => {
      try {
        return await doProjecto.get(ref); // kamba:secrets-inventory dinamico a referencia que a passagem leu da base; alcanca meta_client_token
      } catch (erro) {
        if (erro instanceof SecretAusenteError) await pausar(PAUSA_MS);
        throw erro;
      }
    },
    regravar: async (ref, valor) => {
      await doProjecto.regravar(ref, valor);
      await pausar(PAUSA_MS);
    },
  };
  // Uma passagem cortada já escreveu alguns: o que conta é a última, que os vê todos.
  for (let vez = 1; ; vez += 1) {
    try {
      return await recifrarTokensGuardados({ cofre, sql: o.sql, soContar: o.soContar, noServidor: new Set(o.noServidor) });
    } catch (erro) {
      if (!(erro instanceof CofreInacessivelError) || vez === TENTATIVAS) throw erro;
      o.log.warn({ outcome: "cofre_a_recusar_espera" });
      await pausar(ESPERA_MS);
    }
  }
}

/** As contagens, e o código de saída: 0 só quando a chave antiga já não abre nada que faça falta. */
export function dizer(log: Registo, r: ResultadoDosTokens): number {
  for (const loja of new Set(r.lojasIlegiveis)) log.error({ outcome: "token_ilegivel", error_code: "token_ilegivel", tenant_id: loja });
  for (const [nome, n] of [["vistas", r.vistas], ["passadas", r.passadas], ["ilegiveis", r.ilegiveis], ["por_passar", r.porPassar]] as const) {
    log.info({ outcome: `${nome}_${n}`, tool: "kek_token_cliente" });
  }
  return r.porPassar === 0 && r.ilegiveis === 0 ? 0 : 3;
}

async function principal(log: Registo): Promise<void> {
  const { values } = parseArgs({
    options: { contar: { type: "boolean", default: false }, "no-servidor": { type: "string", default: "" } },
  });
  const url = process.env[VARIAVEL_DA_BASE_DOS_CANAIS]?.trim();
  if (!url) throw new FaltaError("sem_ligacao");
  const sql = new pg.Client({
    connectionString: url,
    connectionTimeoutMillis: 10_000,
    statement_timeout: 30_000,
    lock_timeout: 10_000,
    application_name: "passar-tokens",
  });
  sairQuandoCair(sql, "ligacao_perdida", log as never);
  await sql.connect();
  try {
    const noServidor = values["no-servidor"].split(",").filter((n) => n !== "");
    process.exitCode = dizer(log, await passarTokens({ env: process.env, sql: sql as never, log, soContar: values.contar, noServidor }));
  } finally {
    await sql.end();
  }
}

if (import.meta.main) {
  const log = instalar(SERVICE);
  principal(log).catch((erro: unknown) => {
    log.error({ outcome: "passar_tokens_falhou", error_code: erro instanceof FaltaError ? erro.code : erro instanceof Error ? erro.name : "desconhecido" });
    process.exitCode = 1;
  });
}
