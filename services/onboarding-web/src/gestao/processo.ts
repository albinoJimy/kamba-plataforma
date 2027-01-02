/**
 * O que os dois processos da página dos gestores têm igual (KAM-652, KAM-654): a configuração, a base e o arranque.
 *
 * **Nascem desligados**: sem a `KAMBA_GESTAO=1` respondem ao `/healthz` e recusam o resto. **Ligados e sem conseguir abrir,
 * também**, e voltam a tentar. Se saíssem, a instalação da pilha ficava à espera deles e desfazia-se: uma senha trocada aqui
 * parava a loja.
 */

import { readFile } from "node:fs/promises";
import { Server } from "node:http";

import { serve } from "@hono/node-server";
import { vigiarConjunto } from "@kamba/core-ts";
import { type Logger, codigoDaBase } from "@kamba/core-ts/logger";
import type { Hono } from "hono";
import pg from "pg";

import { ListaInvalidaError, type Pessoas, lerPessoas } from "./chaves.ts";

/** De quanto em quanto se tenta outra vez abrir. */
const OUTRA_VEZ_MS = 30_000;

/** O nome do que falta, para o registo. O valor nunca. */
export class ConfiguracaoError extends Error {
  override readonly name = "ConfiguracaoError";
}
export function exigir(env: NodeJS.ProcessEnv, nome: string): string {
  const valor = env[nome]?.trim();
  if (!valor) throw new ConfiguracaoError(nome);
  return valor;
}

/** Quem pode entrar, lido do ficheiro em cada chamada. A primeira vez é já: uma lista que não serve deixa tudo fechado. */
export async function listaDePessoas(env: NodeJS.ProcessEnv, log: Logger): Promise<() => Promise<Pessoas>> {
  const ficheiro = exigir(env, "KAMBA_GESTAO_PESSOAS");
  const pessoas = async (): Promise<Pessoas> => lerPessoas(await readFile(ficheiro, "utf8").catch((erro: NodeJS.ErrnoException) => {
    // Sem ficheiro não há pessoas, e ninguém entra. Outra falha a lê-lo é uma avaria, e diz-se.
    if (erro.code === "ENOENT") return "";
    throw erro;
  }));
  if ((await pessoas()).size === 0) log.warn({ outcome: "gestao_sem_lista_de_pessoas" });
  return pessoas;
}

/** A base, só com o papel certo: com outro, o processo podia mais do que devia, e fica fechado. */
export async function abrirBase(env: NodeJS.ProcessEnv, log: Logger, variavel: string, papel: string, nome: string): Promise<pg.Pool> {
  // shortcut: uma ligação chega para as poucas pessoas da KAMBÁ, rever com a soma do infra/ligacoes.yaml, que está no limite.
  const base = new pg.Pool({
    connectionString: exigir(env, variavel), max: 1, connectionTimeoutMillis: 5_000, statement_timeout: 20_000, lock_timeout: 5_000,
    idle_in_transaction_session_timeout: 10_000, application_name: `onboarding-${nome}`,
  });
  vigiarConjunto(base, "ligacao_perdida", log);
  try {
    if ((await base.query("SELECT current_user::text AS papel")).rows[0]?.papel !== papel) throw new ConfiguracaoError(variavel);
    return base;
  } catch (erro) {
    await base.end();
    throw erro;
  }
}

export interface Aberto {
  readonly app: Hono;
  readonly fechar: () => Promise<void>;
}

const porqueNao = (erro: Error & { code?: string }): string =>
  erro instanceof ConfiguracaoError || erro instanceof ListaInvalidaError ? erro.message : codigoDaBase(erro.code ?? erro.name);

/** Serve o `fechado` até o `montar` conseguir, e acaba com o sinal do sistema. */
export async function correr(o: { readonly log: Logger; readonly porta: number; readonly fechado: Hono; readonly montar: () => Promise<Aberto> }): Promise<void> {
  const env = process.env;
  const ligada = env["KAMBA_GESTAO"]?.trim() === "1";
  if (!ligada) o.log.info({ outcome: "gestao_desligada" });
  let aberto: Aberto = { app: o.fechado, fechar: async () => {} };
  let espera: NodeJS.Timeout | undefined;
  let acabou = false;
  let dito = "";
  const tentar = async (): Promise<void> => {
    try {
      const montado = await o.montar();
      // O sinal para acabar pode ter chegado a meio: a ligação à base não fica aberta.
      if (acabou) await montado.fechar();
      else {
        aberto = montado;
        o.log.info({ outcome: "gestao_ligada" });
      }
    } catch (erro) {
      const porque = porqueNao(erro as Error & { code?: string });
      if (porque !== dito) o.log.error({ outcome: "gestao_nao_arranca", error_code: porque });
      dito = porque;
      if (!acabou) espera = setTimeout(() => void tentar(), OUTRA_VEZ_MS);
    }
  };
  // A primeira tentativa vem antes da sonda: quando o Pod está pronto, já se sabe se abriu.
  if (ligada) await tentar();
  const servidor = serve({ fetch: (pedido, ambiente) => aberto.app.fetch(pedido, ambiente), hostname: env["HOST"]?.trim() || "127.0.0.1", port: Number(env["GESTAO_PORT"]?.trim() || o.porta) }, () =>
    o.log.info({ outcome: "service_started" }));
  // Quem não tem chave também chega aqui: não prende ligações nem manda corpos devagar.
  if (servidor instanceof Server) Object.assign(servidor, { maxConnections: 200, headersTimeout: 5_000, requestTimeout: 10_000 });
  for (const sinal of ["SIGTERM", "SIGINT"] as const) process.once(sinal, () => {
    acabou = true;
    clearTimeout(espera);
    servidor.close(() => void aberto.fechar());
  });
}
