/**
 * O processo da página dos gestores (KAM-652): `node services/onboarding-web/src/gestao.ts`.
 *
 * Mais um processo da imagem do `onboarding-web`, noutra porta. **Nunca se põe na entrada pública**: só a rede privada o
 * alcança (KAM-653). **Nasce desligado**: sem a `KAMBA_GESTAO=1` responde ao `/healthz` e recusa o resto. Ligá-lo em
 * produção é decisão do fundador.
 *
 * **Ligado e sem conseguir montar a página, também responde ao `/healthz` e recusa o resto**, e volta a tentar. Se saísse, a
 * instalação da pilha ficava à espera dele e desfazia-se: uma senha trocada aqui parava a loja.
 */

import { readFile } from "node:fs/promises";
import { Server } from "node:http";

import { serve } from "@hono/node-server";
import { vigiarConjunto } from "@kamba/core-ts";
import { codigoDaBase, instalar } from "@kamba/core-ts/logger";
import type { Hono } from "hono";
import pg from "pg";

import { criarGestao } from "./gestao/app.ts";
import { ListaInvalidaError, type Pessoas, lerPessoas } from "./gestao/chaves.ts";
import { Entrada, registoNaBase, sitioDe } from "./gestao/entrada.ts";
import { leiturasDaBase } from "./gestao/leituras.ts";
import { SERVICE } from "./meta.ts";

const PAPEL = "kamba_gestao";
const PORTA = 3019;
/** De quanto em quanto se tenta outra vez montar a página. */
const OUTRA_VEZ_MS = 30_000;
const log = instalar(SERVICE);

/** O nome do que falta, para o registo. O valor nunca. */
class ConfiguracaoError extends Error {
  override readonly name = "ConfiguracaoError";
}
function exigir(env: NodeJS.ProcessEnv, nome: string): string {
  const valor = env[nome]?.trim();
  if (!valor) throw new ConfiguracaoError(nome);
  return valor;
}

/** Abre a base e monta a página. Com a lista inválida ou o papel errado, levanta: a página fica desligada. */
async function montar(env: NodeJS.ProcessEnv): Promise<{ readonly app: Hono; readonly fechar: () => Promise<void> }> {
  const ficheiro = exigir(env, "KAMBA_GESTAO_PESSOAS");
  const pessoas = async (): Promise<Pessoas> => lerPessoas(await readFile(ficheiro, "utf8").catch((erro: NodeJS.ErrnoException) => {
    // Sem ficheiro não há pessoas, e ninguém entra. Outra falha a lê-lo é uma avaria, e diz-se.
    if (erro.code === "ENOENT") return "";
    throw erro;
  }));
  if ((await pessoas()).size === 0) log.warn({ outcome: "gestao_sem_lista_de_pessoas" });
  const sitio = sitioDe(exigir(env, "KAMBA_GESTAO_ENDERECO"));
  // shortcut: uma ligação chega para as poucas pessoas da KAMBÁ, rever com a soma do infra/ligacoes.yaml, que está no limite.
  const base = new pg.Pool({
    connectionString: exigir(env, "KAMBA_GESTAO_DB_URL"), max: 1, connectionTimeoutMillis: 5_000, statement_timeout: 20_000, lock_timeout: 5_000,
    idle_in_transaction_session_timeout: 10_000, application_name: "onboarding-gestao",
  });
  vigiarConjunto(base, "ligacao_perdida", log);
  try {
    const papel = (await base.query("SELECT current_user::text AS papel")).rows[0]?.papel;
    if (papel !== PAPEL) throw new ConfiguracaoError("KAMBA_GESTAO_DB_URL");
  } catch (erro) {
    await base.end();
    throw erro;
  }
  const entrada = new Entrada({
    sitio, pessoas, escrever: registoNaBase(base),
    recusou: (porque) => log.warn({ outcome: "gestao_entrada_recusada", error_code: porque }),
  });
  const falhou = (nome: string): void => log.error({ outcome: "gestao_falhou", error_code: nome });
  log.info({ outcome: "gestao_ligada" });
  return { app: criarGestao({ ler: leiturasDaBase(base), entrada, falhou }), fechar: () => base.end() };
}

async function principal(): Promise<void> {
  const env = process.env;
  const ligada = env["KAMBA_GESTAO"]?.trim() === "1";
  if (!ligada) log.info({ outcome: "gestao_desligada" });
  let pagina = { app: criarGestao({ ler: async () => [] }), fechar: async () => {} };
  let espera: NodeJS.Timeout | undefined;
  let acabou = false;
  let dito = "";
  const tentar = async (): Promise<void> => {
    try {
      const montada = await montar(env);
      // O sinal para acabar pode ter chegado a meio: a ligação à base não fica aberta.
      if (acabou) await montada.fechar();
      else pagina = montada;
    } catch (erro) {
      const porque = porqueNao(erro as Error & { code?: string });
      if (porque !== dito) log.error({ outcome: "gestao_nao_arranca", error_code: porque });
      dito = porque;
      if (!acabou) espera = setTimeout(() => void tentar(), OUTRA_VEZ_MS);
    }
  };
  // A primeira tentativa vem antes da sonda: quando o Pod está pronto, já se sabe se a página abriu.
  if (ligada) await tentar();
  const servidor = serve({ fetch: (pedido, ambiente) => pagina.app.fetch(pedido, ambiente), hostname: env["HOST"]?.trim() || "127.0.0.1", port: Number(env["GESTAO_PORT"]?.trim() || PORTA) }, () =>
    log.info({ outcome: "service_started" }));
  // Quem não tem chave também chega aqui: não prende ligações nem manda corpos devagar.
  if (servidor instanceof Server) Object.assign(servidor, { maxConnections: 200, headersTimeout: 5_000, requestTimeout: 10_000 });
  for (const sinal of ["SIGTERM", "SIGINT"] as const) process.once(sinal, () => {
    acabou = true;
    clearTimeout(espera);
    servidor.close(() => void pagina.fechar());
  });
}

const porqueNao = (erro: Error & { code?: string }): string =>
  erro instanceof ConfiguracaoError || erro instanceof ListaInvalidaError ? erro.message : codigoDaBase(erro.code ?? erro.name);

if (import.meta.main) await principal();
