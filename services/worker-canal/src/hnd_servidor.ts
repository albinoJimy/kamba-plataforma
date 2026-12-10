/**
 * O processo do anfitrião do HND (KAM-333): serve o `criarAppDoHnd` do KAM-329.
 *
 * O `hnd.ts` tem as três rotas; aqui monta-se o que elas precisam e que não
 * existia em processo nenhum — o `Handoff` com o cliente do Chatwoot, os
 * *tokens* do cofre, a fila do espelho, a retoma no AGR e a máquina de modos.
 *
 * - **Sem o *token* da Platform API.** O `docs/tecnica/08` §3.6 põe-no só no
 *   provisionamento: a conta do tenant cria-se antes (`python -m k3s_staging
 *   atendimento`), e o `ensureAccount` daqui só a lê. Um tenant sem conta
 *   levanta pelo nome, e a passagem falha em vez de criar contas.
 * - **Uma ligação por pedido** (critério 9): um *pool*, e cada pedido monta o
 *   seu `Handoff` e a sua máquina sobre a ligação que tirou. Uma ligação só
 *   punha os pedidos em fila atrás de uma chamada ao Chatwoot.
 * - **O tecto de cada chamada ao Chatwoot cabe no do AGR** (critério 9): o
 *   `abrirConversa` faz três chamadas, e três vezes `ESPERA_POR_CHAMADA_MS`
 *   tem de ficar abaixo do `TIMEOUT_DO_HND_S` do AGR (10 s,
 *   `services/agr/src/kamba_agr/handoff/servico.py`). Com o tecto de omissão
 *   do cliente (10 s cada) o AGR degradava enquanto o anfitrião punha a
 *   conversa em `humano`.
 */

import { serve } from "@hono/node-server";
import { healthz, vigiarConjunto } from "@kamba/core-ts";
import {
  ClienteDoChatwoot,
  type ClienteSql,
  Handoff,
  MetricasDoHnd,
  SemPrivilegioError,
  clienteDaRetoma,
  criarFilaDoEspelho,
} from "@kamba/core-ts/hnd";
import { type Logger, instalar } from "@kamba/core-ts/logger";
import { METRICAS_DOS_MODOS, MaquinaDeModos, passagemPelaMaquina } from "@kamba/core-ts/modos";
import { EnvSecretProvider, Secrets, isAmbiente } from "@kamba/core-ts/secrets";
import { comTenant } from "@kamba/core-ts/tenant_guard";
import pg from "pg";

import { Hono } from "hono";

import { criarAppDoHnd, type MontagemDoHnd } from "./hnd.ts";
import { SERVICE, VERSION } from "./meta.ts";

export const PORTA_POR_OMISSAO = 3026;

/** O tecto de cada chamada ao Chatwoot. Três chamadas: 7,5 s, abaixo dos 10 s do AGR. */
export const ESPERA_POR_CHAMADA_MS = 2_500;

/** Ligações do *pool*. *Proposta*: duas réplicas de 192 MiB, e a base tem tecto por papel. */
export const LIGACOES = 8;

/** O tecto de espera por uma ligação livre do *pool*. *Proposta*. */
export const ESPERA_POR_LIGACAO_MS = 2_000;

const SEGREDO_DA_API = "agr_internal_token";

/** As métricas do HND deste processo: uma instância, como as dos modos. */
export const METRICAS_DO_HND = new MetricasDoHnd();

/** A sonda e as métricas, sem argumentos (o condutor do gate 6 levanta-a assim). */
export function criarApp(): Hono {
  const app = new Hono();
  app.get("/healthz", (c) => c.json(healthz(SERVICE, VERSION)));
  app.get("/metrics", (c) =>
    c.text(`${METRICAS_DO_HND.exposicao()}${METRICAS_DOS_MODOS.exposicao()}`, 200, {
      "content-type": "text/plain; version=0.0.4; charset=utf-8",
    }),
  );
  return app;
}

function exigir(nome: string): string {
  const valor = process.env[nome]?.trim();
  if (!valor) throw new Error(`a variavel de ambiente ${nome} nao esta definida (ou esta vazia)`);
  return valor;
}

/** O que cada pedido monta sobre a sua ligação. */
export interface Portas {
  readonly cofre: Pick<Secrets, "get">;
  readonly chatwoot: string;
  readonly agr: string;
  /** O `/hnd/callback/<tenant>` deste processo, como o Chatwoot o chama. */
  readonly saida: (tenantId: string) => string;
  readonly fila: ReturnType<typeof criarFilaDoEspelho>;
  readonly metricas: MetricasDoHnd;
  readonly log?: Logger;
}

/** O `Handoff`, a máquina e a passagem de um tenant, sobre uma ligação. */
export function montar(ligacao: pg.ClientBase, tenantId: string, p: Portas) {
  const segredoDoBot = (t: string) => p.cofre.get(`chatwoot_bot_secret/${t}`); // kamba:secrets-inventory dinamico chatwoot_bot_secret, uma instancia por conta, pedida pelo tenant_id (a forma do REF_SEGREDO_DO_BOT do AGR)
  const bd: ClienteSql = {
    // Cada instrução na sua transacção com o contexto: o `openHandoff` escreve a
    // linha antes de chamar o Chatwoot e não pode ficar presa a um `ROLLBACK`
    // (a nota do `passagemPelaMaquina`).
    query: async <T,>(texto: string, valores?: readonly unknown[]) =>
      comTenant(ligacao, tenantId, async () => {
        const r = await ligacao.query(texto, valores === undefined ? [] : [...valores]);
        return { rows: r.rows as readonly T[] };
      }),
  };
  const handoff = new Handoff({
    bd,
    provedor: new ClienteDoChatwoot({
      base: p.chatwoot,
      esperaMaximaMs: ESPERA_POR_CHAMADA_MS,
      urlDeSaida: p.saida(tenantId),
      tokenDoBot: () => p.cofre.get(`chatwoot_bot_token/${tenantId}`), // kamba:secrets-inventory dinamico chatwoot_bot_token, uma instancia por conta, pelo tenant_id do pedido
      tokenDoUtilizador: () => p.cofre.get(`chatwoot_user_token/${tenantId}`), // kamba:secrets-inventory dinamico chatwoot_user_token, uma instancia por conta, pelo tenant_id do pedido
    }),
    provisionador: {
      criarConta: () => {
        throw new SemPrivilegioError(
          "criarConta",
          "o token da Platform API vive so no provisionamento (08 §3.6); a conta cria-se com " +
            "`python -m k3s_staging atendimento`",
        );
      },
    },
    fila: p.fila,
    refDoTokenDoBot: (t) => `chatwoot_bot_token/${t}`,
    refDoTokenDoUtilizador: (t) => `chatwoot_user_token/${t}`,
    guardarSegredo: () => {
      throw new SemPrivilegioError("guardarSegredo", "este processo so le o cofre");
    },
    segredoDoBot,
    retomar: clienteDaRetoma({ agr: p.agr, credencial: () => p.cofre.get(SEGREDO_DA_API), segredoDoBot }), // kamba:secrets-inventory dinamico a constante SEGREDO_DA_API deste ficheiro e a dona do nome; alcanca agr_internal_token
    metricas: p.metricas,
    ...(p.log === undefined ? {} : { log: p.log }),
  });
  const maquina = new MaquinaDeModos({
    comTenant: (t, trabalho) => comTenant(ligacao, t, () => trabalho(ligacao)),
    metricas: METRICAS_DOS_MODOS,
    ...(p.log === undefined ? {} : { log: p.log }),
  });
  return { passagem: passagemPelaMaquina({ bd: ligacao, handoff, maquina }), maquina };
}

/** A montagem do `criarAppDoHnd`: cada chamada tira uma ligação do *pool* e devolve-a. */
export function montagem(pool: { connect(): Promise<Pick<pg.PoolClient, "release"> & pg.ClientBase> }, p: Portas): MontagemDoHnd {
  async function com<T>(tenantId: string, f: (m: ReturnType<typeof montar>) => Promise<T>): Promise<T> {
    const ligacao = await pool.connect();
    try {
      const r = await f(montar(ligacao, tenantId, p));
      ligacao.release();
      return r;
    } catch (erro) {
      // Uma ligação que falhou pode ter ficado a meio de uma transacção: destrói-se.
      ligacao.release(erro instanceof Error ? erro : true);
      throw erro;
    }
  }
  return {
    credencial: () => p.cofre.get(SEGREDO_DA_API), // kamba:secrets-inventory dinamico a constante SEGREDO_DA_API deste ficheiro e a dona do nome; alcanca agr_internal_token
    passagem: {
      abrir: (pedido) => com(pedido.tenantId, (m) => m.passagem.abrir(pedido)),
      receber: (tenantId, segredo, corpo) => com(tenantId, (m) => m.passagem.receber(tenantId, segredo, corpo)),
    },
    maquina: { disparar: (alvo, gatilho) => com(alvo.tenantId, (m) => m.maquina.disparar(alvo, gatilho)) },
    ...(p.log === undefined ? {} : { log: p.log }),
  };
}

async function principal(): Promise<void> {
  const log = instalar(SERVICE);
  const ambiente = process.env.KAMBA_ENV?.trim() ?? "dev";
  if (!isAmbiente(ambiente)) throw new Error("KAMBA_ENV fora de dev/staging/prod");
  const cofre = await Secrets.arrancar({
    servico: SERVICE,
    provider: new EnvSecretProvider({ ambiente }),
    obrigatorios: [SEGREDO_DA_API],
  });
  // O `application_name` e o `produtor` do `conversation.mode_changed` (KAM-282):
  // sem ele o publicador bloqueia o evento. O tecto de espera por uma ligacao livre
  // cabe no do AGR com as tres chamadas ao Chatwoot (7,5 s + 2 s < 10 s).
  const pool = new pg.Pool({
    connectionString: exigir("KAMBA_HND_DB_URL"),
    application_name: "worker-canal:hnd",
    max: LIGACOES,
    connectionTimeoutMillis: ESPERA_POR_LIGACAO_MS,
  });
  vigiarConjunto(pool, "ligacao_da_base_caiu", log);
  const fila = criarFilaDoEspelho(exigir("KAMBA_QUEUE_URL"));
  const callback = exigir("KAMBA_HND_CALLBACK_URL").replace(/\/+$/, "");
  const app = criarAppDoHnd(
    montagem(pool, {
      cofre,
      chatwoot: exigir("KAMBA_CHATWOOT_URL"),
      agr: exigir("KAMBA_AGR_URL").replace(/\/+$/, ""),
      saida: (t) => `${callback}/hnd/callback/${t}`,
      fila,
      metricas: METRICAS_DO_HND,
      log,
    }),
  );
  app.route("/", criarApp());

  const bruto = process.env.HND_PORT?.trim();
  const porta = bruto ? Number(bruto) : PORTA_POR_OMISSAO;
  if (!Number.isInteger(porta) || porta <= 0 || porta > 65_535) throw new Error("HND_PORT invalida");
  const servidor = serve({ fetch: app.fetch, hostname: process.env.HOST?.trim() || "127.0.0.1", port: porta });
  log.info({ outcome: "service_started" });

  const paragem = new AbortController();
  for (const sinal of ["SIGTERM", "SIGINT"] as const) process.on(sinal, () => paragem.abort());
  await new Promise<void>((pronto) => paragem.signal.addEventListener("abort", () => pronto(), { once: true }));
  servidor.close();
  await fila.fechar().catch(() => {});
  await pool.end().catch(() => {});
}

if (import.meta.main) {
  await principal();
}
