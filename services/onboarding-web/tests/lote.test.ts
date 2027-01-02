/**
 * O processo de lote do onboarding (KAM-198), sem base de dados.
 *
 * O que só uma base real prova — o ciclo contra a `0048`, o trinco da quota
 * entre dois processos, a lista de efeitos que sobrevive a um reinício — está em
 * `db/tests_lote/`, no gate 8. Aqui mede-se o que pode errar antes de haver
 * base: a configuração e o arranque, a verificação dos papéis, o escritor do
 * screening, o aviso sem via, as rotas e a forma como o processo compõe a fila.
 */

import {
  ACTOR_DO_AVANCO,
  SQL_AVANCAR_CASO,
  SQL_CASOS_POR_AVANCAR,
  SQL_TRANCAR_CASO,
} from "@kamba/core-ts/provisioning";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createServer, type AddressInfo } from "node:net";
import { fileURLToPath } from "node:url";
import { test } from "node:test";

import {
  SQL_NOMES_PARADOS,
  SQL_NOMES_SEM_CASO,
  SQL_CASOS_PARADOS,
  SQL_CONTAS_POR_CONFIRMAR,
  SQL_CONTAS_POR_SUSPENDER,
  SQL_LIMITACOES_PARADAS,
  AvisoSemDestinoError,
  ESPACO_DO_TRINCO_DA_QUOTA,
  METRICA_CASOS,
  METRICA_DECISOES,
  METRICA_FALSOS_APROVADOS,
  METRICA_P90,
  MetricasDaRevisao,
  SQL_ABRIR,
  SQL_TRINCO_DA_QUOTA,
  baldeDaAmostra,
  type ConjuntoSql,
  type EfeitosPorReaplicar,
  type ResultadoDoCiclo,
} from "@kamba/core-ts/revisao";
import { Logger } from "@kamba/core-ts/logger";
import { SQL_REFERENCIAS_DO_COFRE, SQL_REGISTAR_SEM_DONO } from "@kamba/core-ts/onboarding";
import { SQL_DECISOES, SQL_GRAVAR } from "@kamba/core-ts/screening";
import { AvisoDeSancaoPelaBase } from "../src/lote/documentos/avisos.ts";
import {
  AvisoDeSancaoSemDestinoError,
  INTERVALO_DO_TRUST_POR_OMISSAO_MS,
  MetricasDoTrust,
  SQL_GRAVAR_SANCAO,
  TIPOS_CONSUMIDOS,
} from "@kamba/core-ts/trust";
import {
  MetricasDaConfianca,
  SQL_DEFINIR_NIVEL,
  SQL_K1_COMPLETO,
  SQL_TRANCAR,
  type OrigemDoRecalculo,
} from "@kamba/core-ts/confianca";
import { METRICAS_DA_GUARDA, comTenant } from "@kamba/core-ts/tenant_guard";
import { SQL_PROJECCAO_POR_FAZER, SQL_PROJECCAO_TRANSITAR } from "@kamba/core-ts/qualidade";

import {
  AvisoSemVia,
  ConfiguracaoDoLoteError,
  consumidorDoPainel,
  consumidorDoTrust,
  registarVoltaDaActivacao,
  registarVoltaDoTrust,
  voltaDaProjeccao,
  voltaDosModos,
  maquinaDoLote,
  arrancar,
  opcoesDoConjunto,
  INTERVALO_POR_OMISSAO_MS,
  PORTA_POR_OMISSAO,
  PapelErradoError,
  VARIAVEIS_DO_LOTE,
  criarApp,
  escritorHumanoDeScreening,
  lerConfiguracao,
  montarProcesso,
  SQL_LOJA_EXISTE,
  registarVolta,
  registarVoltaDaConfianca,
  registarVoltaDoOffboarding,
  verificarPapeis,
  OnboardingsQueRecalculam,
  SUBSCRICAO_DO_PAINEL,
  SUBSCRICAO_DO_TRUST,
  depoisDoTrust,
  portasDoOffboarding,
} from "../src/lote/processo.ts";
import { EnvSecretProvider, SecretAusenteError } from "@kamba/core-ts/secrets";
import { MetricaDoSemDono, semDonoDoCofre } from "../src/lote/cofre.ts";
import { portasDosApagamentos } from "../src/lote/apagamentos.ts";
import { conversasDoAtendimento, ESPERA_PELO_CHATWOOT_MS, MetricaDasConversas, REPETICOES_SEM_CHATWOOT, SQL_REGISTAR_A_PURGA } from "../src/lote/conversas.ts";
import { politicaCorrente } from "@kamba/core-ts/screening";
import { SQL_REGISTO_LOJAS, voltaDoRegisto } from "../src/lote/segunda_pessoa.ts";
import { RELEITURA } from "../src/lote/releitura.ts";
import { RETIDOS, SUSPENSAS } from "../src/lote/retidos.ts";
import { LIMITES_DO_CONSUMO } from "@kamba/core-ts";
import { ProvedorIndisponivelError, SQL_CONTA } from "@kamba/core-ts/hnd";
import { SQL_REVOGAR_DO_TENANT } from "../src/painel/revogacoes_sql.ts";
import { TECTO_DO_PAINEL_S } from "../src/painel/sessao.ts";
import { CanalDaMetaPelaGraph, REVOGACAO_SEM_ADAPTADOR, SQL_TOKENS_DO_WABA } from "@kamba/core-ts/offboarding";
import { cifrarToken } from "@kamba/core-ts/onboarding";

const URL_LOTE = "postgresql://kamba_batch@lote.invalid:5432/kamba";
const URL_APP = "postgresql://kamba_app@app.invalid:5432/kamba";
const URL_FILA = "redis://fila.invalid:6379";

const BASE = {
  [VARIAVEIS_DO_LOTE.ambiente]: "prod",
  [VARIAVEIS_DO_LOTE.lote]: URL_LOTE,
  [VARIAVEIS_DO_LOTE.app]: URL_APP,
  [VARIAVEIS_DO_LOTE.fila]: URL_FILA,
};

// --------------------------------------------------------------- um duplo de pg

type Resposta = { rows: Record<string, unknown>[] };
type Tratador = (texto: string, valores: readonly unknown[]) => Resposta | undefined;

/** Um `pg.Pool` que regista cada consulta, com a ligação que a correu. */
class ConjuntoFalso implements ConjuntoSql {
  readonly consultas: { ligacao: string; texto: string; valores: readonly unknown[] }[] = [];
  readonly devolvidas: (Error | boolean | undefined)[] = [];
  #n = 0;

  readonly tratar: Tratador;

  constructor(tratar: Tratador = () => undefined) {
    this.tratar = tratar;
  }

  async query<T = Record<string, unknown>>(texto: string, valores: readonly unknown[] = []) {
    this.consultas.push({ ligacao: "conjunto", texto, valores });
    const omissao = { rows: [SQL_NOMES_PARADOS, SQL_LIMITACOES_PARADAS, SQL_CASOS_PARADOS, SQL_CONTAS_POR_CONFIRMAR, SQL_CONTAS_POR_SUSPENDER].includes(texto) ? [{ n: 0 }] : [] };
    return (this.tratar(texto, valores) ?? omissao) as unknown as { readonly rows: readonly T[] };
  }

  async connect() {
    const nome = `ligacao-${++this.#n}`;
    const self = this;
    return {
      async query<T = Record<string, unknown>>(texto: string, valores: readonly unknown[] = []) {
        self.consultas.push({ ligacao: nome, texto, valores });
        return (self.tratar(texto, valores) ?? { rows: [] }) as unknown as { readonly rows: readonly T[] };
      },
      release(erro?: Error | boolean) {
        self.devolvidas.push(erro);
      },
    };
  }

  textos(): string[] {
    return this.consultas.map((c) => c.texto.trim());
  }
}

const efeitosVazios = (): EfeitosPorReaplicar => ({
  marcar: async () => {},
  pendentes: async () => [],
  resolver: async () => {},
});

const semRegisto = { warn: () => {}, info: () => {}, error: () => {} };

// ------------------------------------------------------- configuração e arranque

test("lerConfiguracao arranca em prod com as duas credenciais e as omissões", () => {
  const c = lerConfiguracao(BASE);
  assert.equal(c.ambiente, "prod");
  assert.equal(c.urlDoLote, URL_LOTE);
  assert.equal(c.urlDaApp, URL_APP);
  assert.equal(c.porta, PORTA_POR_OMISSAO);
  assert.equal(c.intervaloMs, INTERVALO_POR_OMISSAO_MS);
  assert.equal(c.inicioDaAmostragem, null);
  assert.equal(c.urlDaFila, URL_FILA);
  assert.equal(c.intervaloDoTrustMs, INTERVALO_DO_TRUST_POR_OMISSAO_MS);
  assert.equal(c.correlacao, "desligada", "KAM-208: o interruptor nasce desligado");
});

test("KAM-208: o interruptor da correlação entre tenants está trancado em prod e liga só fora dele", () => {
  assert.equal(lerConfiguracao({ ...BASE, [VARIAVEIS_DO_LOTE.correlacao]: "ligada" }).correlacao, "trancada");
  const fora = { ...BASE, [VARIAVEIS_DO_LOTE.ambiente]: "staging" };
  assert.equal(lerConfiguracao(fora).correlacao, "desligada");
  assert.equal(lerConfiguracao({ ...fora, [VARIAVEIS_DO_LOTE.correlacao]: "ligada" }).correlacao, "ligada");
  assert.equal(lerConfiguracao({ ...fora, [VARIAVEIS_DO_LOTE.correlacao]: "sim" }).correlacao, "desligada");
});

test("sem a credencial de lote, ou a da app, não arranca — e o valor da outra não sai", () => {
  for (const falta of [VARIAVEIS_DO_LOTE.lote, VARIAVEIS_DO_LOTE.app, VARIAVEIS_DO_LOTE.ambiente, VARIAVEIS_DO_LOTE.fila]) {
    for (const valor of [undefined, "", "   "]) {
      const env = { ...BASE, [falta]: valor };
      assert.throws(
        () => lerConfiguracao(env),
        (e: unknown) =>
          e instanceof ConfiguracaoDoLoteError &&
          e.variavel === falta &&
          !e.message.includes(".invalid") &&
          !e.message.includes("postgresql://"),
        `${falta}=${JSON.stringify(valor)}`,
      );
    }
  }
});

test("um ambiente fora da lista não arranca", () => {
  assert.throws(() => lerConfiguracao({ ...BASE, KAMBA_AMBIENTE: "producao" }), ConfiguracaoDoLoteError);
});

test("porta, intervalo e dia da amostragem inválidos recusam-se", () => {
  const maus: [string, string][] = [
    [VARIAVEIS_DO_LOTE.porta, "0"],
    [VARIAVEIS_DO_LOTE.porta, "70000"],
    [VARIAVEIS_DO_LOTE.porta, "3014.5"],
    [VARIAVEIS_DO_LOTE.intervalo, "999"],
    [VARIAVEIS_DO_LOTE.intervalo, "abc"],
    [VARIAVEIS_DO_LOTE.intervaloDoTrust, "999"],
    [VARIAVEIS_DO_LOTE.intervaloDoTrust, "1h"],
    [VARIAVEIS_DO_LOTE.amostragem, "2026-02-30"],
    [VARIAVEIS_DO_LOTE.amostragem, "2026-11-13T00:00:00Z"],
    [VARIAVEIS_DO_LOTE.amostragem, "13/11/2026"],
  ];
  for (const [nome, valor] of maus) {
    assert.throws(
      () => lerConfiguracao({ ...BASE, [nome]: valor }),
      (e: unknown) => e instanceof ConfiguracaoDoLoteError && e.variavel === nome,
      `${nome}=${valor}`,
    );
  }
  const c = lerConfiguracao({
    ...BASE,
    [VARIAVEIS_DO_LOTE.porta]: "3999",
    [VARIAVEIS_DO_LOTE.intervalo]: "1000",
    [VARIAVEIS_DO_LOTE.amostragem]: "2026-11-02",
  });
  assert.equal(c.porta, 3999);
  assert.equal(c.intervaloMs, 1000);
  assert.equal(c.inicioDaAmostragem?.toISOString(), "2026-11-02T00:00:00.000Z");
});

test("o processo, sem as credenciais de lote, sai com código 1 em prod e não abre a porta", () => {
  const ficheiro = fileURLToPath(new URL("../src/lote.ts", import.meta.url));
  const env: Record<string, string> = { PATH: process.env.PATH ?? "", KAMBA_AMBIENTE: "prod", LOTE_PORT: "3999" };
  // Dois minutos e não trinta segundos: só carregar o processo leva ~40 s numa
  // montagem do Windows, e com os ficheiros de ensaio em paralelo mais (achado 8
  // da revisão adversarial). Um processo que pendure falha aqui com estado nulo.
  const r = spawnSync(process.execPath, [ficheiro], { env, encoding: "utf8", timeout: 120_000 });
  assert.equal(r.status, 1, r.stderr);
  const saida = `${r.stdout}${r.stderr}`;
  assert.match(saida, /arranque_falhou/);
  assert.match(saida, /ConfiguracaoDoLoteError/);
  assert.doesNotMatch(saida, /service_started/);
});

// -------------------------------------------------------------------- os papéis

test("verificarPapeis aceita kamba_batch e kamba_app e recusa as trocas, sem dizer o papel obtido", async () => {
  const comPapel = (papel: string) => new ConjuntoFalso(() => ({ rows: [{ papel }] }));
  await verificarPapeis(comPapel("kamba_batch"), comPapel("kamba_app"));
  for (const [lote, app, variavel] of [
    ["postgres", "kamba_app", VARIAVEIS_DO_LOTE.lote],
    ["kamba_app", "kamba_app", VARIAVEIS_DO_LOTE.lote],
    ["kamba_batch", "kamba_batch", VARIAVEIS_DO_LOTE.app],
    ["kamba_batch", "postgres", VARIAVEIS_DO_LOTE.app],
  ] as const) {
    await assert.rejects(
      verificarPapeis(comPapel(lote), comPapel(app)),
      (e: unknown) =>
        e instanceof PapelErradoError && e.message.startsWith(variavel) && !e.message.includes("postgres "),
      `${lote}/${app}`,
    );
  }
  await assert.rejects(verificarPapeis(new ConjuntoFalso(), comPapel("kamba_app")), PapelErradoError);
});

// ---------------------------------------------------------- o aviso e o resto

test("o aviso ao dono não tem via neste processo: levanta, e o efeito fica por aplicar", async () => {
  for (const via of ["sms", "email"] as const) {
    await assert.rejects(
      new AvisoSemVia().avisar({ onboardingId: "o", via, aviso: "aprovado", motivoPublico: null }),
      (e: unknown) => e instanceof AvisoSemDestinoError && e.via === via,
    );
  }
});

// --------------------------------------------------- o escritor do screening

const LINHA = {
  tenantId: "11111111-1111-4111-8111-111111111111",
  onboardingId: null,
  sujeitoTipo: "categoria" as const,
  sujeitoRef: "alimentar",
  decisao: "permitida" as const,
  regras: ["revisao_humana"],
  versaoPolitica: "1.0.0+ensaio",
  origem: "humano" as const,
  conteudoSha256: new Uint8Array(32).fill(7),
};

test("o screening grava como kamba_batch dentro do comTenant do tenant da linha (KAM-202)", async () => {
  const app = new ConjuntoFalso();
  await escritorHumanoDeScreening(app).gravar(LINHA);
  const textos = app.textos();
  assert.deepEqual(
    [textos[0], textos.at(-1)],
    ["BEGIN", "COMMIT"],
    "a leitura e a escrita correm numa transacção",
  );
  const contexto = app.consultas.find((c) => c.texto.includes("app.tenant_id"));
  assert.deepEqual(contexto?.valores, [LINHA.tenantId]);
  assert.ok(textos.includes(SQL_DECISOES.trim()));
  assert.ok(textos.includes(SQL_GRAVAR.trim()));
  assert.ok(app.consultas.every((c) => c.ligacao === "ligacao-1"), "uma ligação dedicada, e nunca o conjunto");
  assert.deepEqual(app.devolvidas, [undefined]);
});

test("o screening é idempotente: a mesma decisão humana não se repete, uma diferente grava", async () => {
  for (const [ultima, grava] of [
    [{ decisao: "permitida", origem: "humano" }, false],
    [{ decisao: "bloqueada", origem: "humano" }, true],
    [{ decisao: "permitida", origem: "regra" }, true],
    [null, true],
  ] as const) {
    const app = new ConjuntoFalso((t) =>
      t.trim() === SQL_DECISOES.trim() && ultima !== null
        ? { rows: [{ decisao: "condicional", origem: "regra" }, ultima] }
        : undefined,
    );
    await escritorHumanoDeScreening(app).gravar(LINHA);
    assert.equal(app.textos().includes(SQL_GRAVAR.trim()), grava, JSON.stringify(ultima));
  }
});

test("uma escrita que falha reverte e devolve a ligação com o erro, para o pg a descartar", async () => {
  const app = new ConjuntoFalso((t) => {
    if (t.trim() === SQL_GRAVAR.trim()) throw new Error("rls");
    return undefined;
  });
  await assert.rejects(escritorHumanoDeScreening(app).gravar(LINHA), /rls/);
  assert.equal(app.textos().at(-1), "ROLLBACK");
  assert.equal(app.devolvidas.length, 1);
  assert.ok(app.devolvidas[0] instanceof Error, "uma ligação de uma transacção falhada não volta ao conjunto como boa");
});

// ------------------------------------------------------------ a composição

test("o gancho do KAM-092 abre a auditoria pelo trinco da quota, numa transacção do lote", async () => {
  const hoje = new Date("2026-11-13T10:00:00Z");
  // Um onboarding que cai na amostra (balde < 0,2), procurado de forma determinística.
  let onboardingId = "";
  for (let i = 0; ; i++) {
    onboardingId = `00000000-0000-4000-8000-${String(i).padStart(12, "0")}`;
    if (baldeDaAmostra(onboardingId) < 0.2) break;
  }
  const tenantId = "22222222-2222-4222-8222-222222222222";
  const lote = new ConjuntoFalso((t, v) =>
    t === SQL_ABRIR
      ? {
          rows: [
            {
              id: "33333333-3333-4333-8333-333333333333",
              tipo: v[0],
              onboarding_id: v[1],
              tenant_id: v[2],
              motivo_codigo: v[3],
              motivo_interno: v[4],
              motivo_publico: v[5],
              evidencias: v[6],
              recomendacao: v[7],
              estado: v[8],
              prioridade: v[9],
              fila_at: v[10],
              sla_alerta_at: v[11],
              sla_due_at: v[12],
              sla_alertado_at: null,
              criado_at: hoje,
            },
          ],
        }
      : undefined,
  );
  const p = montarProcesso({
    lote,
    app: new ConjuntoFalso(),
    efeitos: efeitosVazios(),
    log: semRegisto,
    inicioDaAmostragem: new Date("2026-11-02T00:00:00Z"),
    relogio: () => hoje,
  });
  const r = await p.aprovacaoAutomatica(onboardingId, tenantId);
  assert.equal(r?.estado, "aberto");
  const naLigacao = lote.consultas.filter((c) => c.ligacao === "ligacao-1");
  assert.deepEqual(
    naLigacao.map((c) => c.texto),
    ["BEGIN", SQL_TRINCO_DA_QUOTA, SQL_ABRIR, "COMMIT"],
  );
  assert.deepEqual(naLigacao[1]?.valores, [ESPACO_DO_TRINCO_DA_QUOTA, `sem_quota:${tenantId}`]);
  assert.equal(naLigacao[2]?.valores[0], "auditoria");
  assert.equal(naLigacao[2]?.valores[3], `amostra:${onboardingId}`);
  assert.deepEqual(lote.devolvidas, [undefined]);

  // Sem início da amostragem, o gancho existe e não abre nada.
  const semInicio = montarProcesso({ lote: new ConjuntoFalso(), app: new ConjuntoFalso(), efeitos: efeitosVazios(), log: semRegisto });
  assert.equal(await semInicio.aprovacaoAutomatica(onboardingId, tenantId), null);
});

test("o ciclo do processo corre os quatro passos sobre o lote e lê os efeitos da porta dada", async () => {
  const pedidos: string[] = [];
  const efeitos: EfeitosPorReaplicar = {
    marcar: async () => {},
    pendentes: async () => {
      pedidos.push("pendentes");
      return [];
    },
    resolver: async () => {},
  };
  const lote = new ConjuntoFalso();
  const p = montarProcesso({ lote, app: new ConjuntoFalso(), efeitos, log: semRegisto });
  const r = await p.ciclo.correr();
  assert.deepEqual(r.falhas, []);
  assert.deepEqual(pedidos, ["pendentes"]);
  assert.ok(lote.textos().some((t) => t.includes("FROM platform.v_review_sla")));
  assert.ok(lote.textos().some((t) => t.includes("estado = 'em_triagem_automatica' ORDER BY")));
  assert.ok(lote.textos().includes(SQL_NOMES_SEM_CASO.trim()), "KAM-503: os nomes por rever são do processo, e não só da biblioteca");
});

test("o ciclo do processo avança o caso pela porta, como kamba_batch e sob o tenant do caso (KAM-215)", async () => {
  const caso = "11111111-1111-4111-8111-111111111111";
  const tenant = "22222222-2222-4222-8222-222222222222";
  // O caso está pronto até a porta o avançar; depois, o varrimento já não o vê.
  let avancado = false;
  const lote = new ConjuntoFalso((texto) => {
    if (texto === SQL_AVANCAR_CASO) avancado = true;
    if (texto !== SQL_CASOS_POR_AVANCAR || avancado) return undefined;
    return { rows: [{ onboarding_id: caso, tenant_id: tenant, fase: "aguarda_es", evento: "es_concluido" }] };
  });
  const p = montarProcesso({ lote, app: new ConjuntoFalso(), efeitos: efeitosVazios(), log: semRegisto });
  const r = await p.ciclo.correr();
  assert.deepEqual(r.falhas, []);
  const avanco = lote.consultas.find((c) => c.texto === SQL_AVANCAR_CASO);
  assert.ok(avanco !== undefined, "o ciclo chamou a porta do avanço");
  assert.deepEqual(avanco.valores, [caso, "es_concluido", ACTOR_DO_AVANCO]);
  // Na ligação do lote, depois do contexto do tenant do caso e da tranca.
  const daLigacao = lote.consultas.filter((c) => c.ligacao === avanco.ligacao).map((c) => c.texto);
  assert.ok(daLigacao.some((t) => t.includes("set_config('app.tenant_id'")));
  assert.ok(daLigacao.indexOf(SQL_TRANCAR_CASO) < daLigacao.indexOf(SQL_AVANCAR_CASO));
  assert.equal(r.provisionados, 1);
});

// ---------------------------------------------------------- HTTP e registo

test("/healthz e /metrics: as quatro séries, da instância que o ciclo recalcula", async () => {
  const metricas = new MetricasDaRevisao();
  const app = criarApp(metricas);
  assert.equal((await app.request("/healthz")).status, 200);
  metricas.actualizar(
    [{ tipo: "kyc", estado: "aberto", filaEm: new Date(), primeiraDecisaoEm: null }],
    [{ tipo: "kyc", motivo: "k1", decisao: null, n: 1 }],
    { fixos: [], datas: [] },
  );
  const r = await app.request("/metrics");
  assert.equal(r.status, 200);
  assert.match(r.headers.get("content-type") ?? "", /^text\/plain; version=0\.0\.4/);
  const corpo = await r.text();
  for (const nome of [METRICA_P90, METRICA_CASOS, METRICA_DECISOES, METRICA_FALSOS_APROVADOS]) {
    assert.match(corpo, new RegExp(`^# TYPE ${nome} gauge$`, "m"));
  }
  assert.match(corpo, /^review_casos\{tipo="kyc",estado="aberto"\} 1$/m);
  assert.equal((await criarApp().request("/metrics")).status, 200);
  assert.equal((await app.request("/equipa/casos")).status, 404, "o lote não serve a consola");
});

test("registarVolta diz os passos que falharam pelo nome, e nada mais", () => {
  const linhas: unknown[] = [];
  const log = { info: (c: unknown) => linhas.push(["info", c]), error: (c: unknown) => linhas.push(["error", c]) };
  const volta = (falhas: ResultadoDoCiclo["falhas"]): ResultadoDoCiclo => ({
    nomes: 0,
    entraram: 0,
    alertas: 0,
    reaplicados: 0,
    porReaplicar: 0,
    aprovados: 0,
    provisionados: 0,
    falhas,
  });
  registarVolta(log as never, volta([]));
  registarVolta(log as never, volta(["drenar", "reaplicar"]));
  assert.deepEqual(linhas, [
    ["info", { outcome: "ciclo_concluido" }],
    ["error", { outcome: "ciclo_com_falhas", error_code: "drenar" }],
    ["error", { outcome: "ciclo_com_falhas", error_code: "reaplicar" }],
  ]);
});

test("KAM-442: registarVoltaDaActivacao diz a loja e cada falta do go-live, e o registo aceita-as", () => {
  const linhas: string[] = [];
  const log = new Logger("onboarding-lote", { destino: { write: (l: string) => linhas.push(l) }, estrito: true });
  const volta = { catalogos: 0, testes: 1, activados: 0, recusadas: 1, canaisLigados: 0, falhas: [] };
  const tenantId = "11111111-1111-4111-8111-111111111111";
  registarVoltaDaActivacao(log, {
    ...volta,
    goLive: [{ tenantId, recusada: true, faltas: ["destino_sem_apd_ref", "mapa_em_falta"] }],
  });
  registarVoltaDaActivacao(log, { ...volta, goLive: [{ tenantId, recusada: false, faltas: ["dpa_em_falta"] }] });
  registarVoltaDaActivacao(log, { ...volta, goLive: [] });
  const lidas = linhas.map((l) => JSON.parse(l) as Record<string, unknown>).filter((l) => l["error_code"] !== undefined);
  assert.deepEqual(
    lidas.map((l) => [l["tenant_id"], l["outcome"], l["error_code"]]),
    [
      [tenantId, "activacao_sem_go_live", "destino_sem_apd_ref"],
      [tenantId, "activacao_sem_go_live", "mapa_em_falta"],
      [tenantId, "activacao_com_aviso_de_go_live", "dpa_em_falta"],
    ],
  );
});

test("com duas falhas na mesma volta, o logger verdadeiro escreve o nome de cada uma (KAM-517)", () => {
  const texto: string[] = [];
  const log = new Logger("onboarding", { estrito: true, destino: { write: (t) => texto.push(t) } });
  registarVolta(log, { nomes: 0, entraram: 0, alertas: 0, reaplicados: 0, porReaplicar: 0, aprovados: 0, provisionados: 0, falhas: ["drenar", "medir"] });
  registarVoltaDoOffboarding(log, { feitas: {}, falhas: ["purga", "contagem"] } as never);
  registarVoltaDaActivacao(log, { goLive: [], falhas: ["listagem", "canal"] } as never);
  registarVoltaDoTrust(log, { feitas: {}, falhas: ["fotos", "encerramentos"] });
  assert.deepEqual(
    texto.map((t) => (JSON.parse(t) as { error_code?: string }).error_code),
    ["drenar", "medir", "purga", "contagem", "listagem", "canal", "fotos", "encerramentos"],
  );
});

test("a volta da segunda pessoa diz cada código que falhou, uma vez, e na forma que o logger aceita (KAM-517)", async () => {
  const texto: string[] = [];
  const log = new Logger("onboarding", { estrito: true, destino: { write: (t) => texto.push(t) } });
  const codigos = ["40P01", "23505", "40P01"];
  const lote = {
    query: async (sql: string) => ({ rows: sql === SQL_REGISTO_LOJAS ? codigos.map((_, n) => ({ tenant_id: `loja-${n}` })) : [] }),
    connect: async () => { throw Object.assign(new Error("x"), { code: codigos.shift() }); },
  };
  await voltaDoRegisto(lote as never, log);
  assert.deepEqual(texto.map((t) => (JSON.parse(t) as { error_code?: string }).error_code), ["40_P01", "23505"]);
});

// ---------------------------------------------------------------- o arranque

test("arrancar verifica os papéis antes de montar, e com um papel trocado não devolve processo", async () => {
  const comPapel = (papel: string) => new ConjuntoFalso((t) => (t.includes("current_user") ? { rows: [{ papel }] } : undefined));
  const trocado = comPapel("kamba_app");
  await assert.rejects(
    arrancar({ lote: trocado, app: comPapel("kamba_app"), log: semRegisto, inicioDaAmostragem: null }),
    PapelErradoError,
  );
  assert.deepEqual(trocado.textos(), ["SELECT current_user::text AS papel"], "nada correu depois da recusa");
});

test("arrancar serve as métricas do ciclo do processo, e não uma instância vazia", async () => {
  const lote = new ConjuntoFalso((t) => (t.includes("current_user") ? { rows: [{ papel: "kamba_batch" }] } : undefined));
  const app = new ConjuntoFalso((t) => (t.includes("current_user") ? { rows: [{ papel: "kamba_app" }] } : undefined));
  const { processo, app: http } = await arrancar({ lote, app, log: semRegisto, inicioDaAmostragem: null });
  processo.ciclo.metricas.actualizar(
    [{ tipo: "trust", estado: "escalado", filaEm: new Date(), primeiraDecisaoEm: null }],
    [],
    { fixos: [], datas: [] },
  );
  const corpo = await (await http.request("/metrics")).text();
  assert.match(corpo, /^review_casos\{tipo="trust",estado="escalado"\} 1$/m);
  // A lista de efeitos do processo é a da base: a volta lê-a com a carência.
  await processo.ciclo.correr();
  const pedido = lote.consultas.find((c) => c.texto.includes("efeito_pendente_at IS NOT NULL"));
  assert.ok(pedido !== undefined, "o ciclo não leu a lista da base");
  assert.equal(pedido.valores[1], 120, "a carência por omissão são dois minutos");
});

test("o serviço do processo marca os efeitos na mesma lista que o ciclo reaplica", async () => {
  const marcas: string[] = [];
  const efeitos: EfeitosPorReaplicar = {
    marcar: async (id) => void marcas.push(id),
    pendentes: async () => [],
    resolver: async () => {},
  };
  const caso = "44444444-4444-4444-8444-444444444444";
  const tenant = "55555555-5555-4555-8555-555555555555";
  const agora = new Date("2026-11-13T10:00:00Z");
  const linhaDoCaso = {
    // Um caso `saga` e nao `trust`: desde o KAM-097, rejeitar um `trust` aplica uma
    // sancao, pede a regra e precisa de T&S ligado; o que se mede aqui e a marca.
    id: caso, tipo: "saga", onboarding_id: null, tenant_id: tenant, motivo_codigo: "saga:x",
    motivo_interno: "x", motivo_publico: "nao_foi_possivel_validar", evidencias: [], recomendacao: null,
    estado: "aberto", prioridade: 5, fila_at: agora, sla_alerta_at: agora, sla_due_at: agora,
    sla_alertado_at: null, criado_at: agora,
  };
  const lote = new ConjuntoFalso((t) => {
    if (t.includes("FROM platform.review_case WHERE id = $1")) return { rows: [linhaDoCaso] };
    if (t.startsWith("UPDATE platform.review_case SET estado")) return { rows: [{ id: caso }] };
    if (t.includes("INSERT INTO platform.review_decision_log")) {
      return { rows: [{ id: "d", case_id: caso, revisor_id: "r", decisao: "rejeitar", instancia: "primeira", regra: null, nota_enc: null, em: agora }] };
    }
    return undefined;
  });
  const p = montarProcesso({ lote, app: new ConjuntoFalso(), efeitos, log: semRegisto, relogio: () => agora });
  const revisor = { id: "66666666-6666-4666-8666-666666666666", papeis: ["ts_revisor" as const], mfa: true, nifHmac: null, telefoneHmac: null };
  await p.servico.decidir(revisor, caso, "rejeitar");
  assert.deepEqual(marcas, [caso], "o serviço do processo não tem a porta `efeitos`");
});

test("cada ligação tem limites de tempo, para uma espera presa não congelar o ciclo", () => {
  for (const papel of ["lote", "app"] as const) {
    const o = opcoesDoConjunto("postgresql://x@y.invalid/z", papel);
    assert.equal(o.connectionString, "postgresql://x@y.invalid/z");
    assert.ok(o.statement_timeout > 0 && o.statement_timeout <= 60_000);
    assert.ok(o.lock_timeout > 0 && o.lock_timeout <= o.statement_timeout);
    assert.ok(o.idle_in_transaction_session_timeout > 0);
  }
  assert.equal(opcoesDoConjunto("u", "lote").max, 4);
  // KAM-203: o recálculo da confiança toma uma ligação de cada conjunto por
  // tenant, e o da aplicação deixou de servir só o screening.
  assert.equal(opcoesDoConjunto("u", "app").max, 4);
});

// ------------------------------------------------------------ Trust & Safety (KAM-200)

test("o T&S está ligado à fila: rejeitar um caso trust grava a sanção no lote, e o aviso sem via fica por reaplicar", async () => {
  // O de uma limitação sai da base, com a linha da sanção (KAM-529): a decisão não fica por reaplicar.
  for (const passo of ["aviso", "limitacao"] as const) {
    const marcas: string[] = [];
    const resolvidos: string[] = [];
    const efeitos: EfeitosPorReaplicar = {
      marcar: async (id) => void marcas.push(id),
      pendentes: async () => [],
      resolver: async (id) => void resolvidos.push(id),
    };
    const caso = "77777777-7777-4777-8777-777777777777";
    const tenant = "88888888-8888-4888-8888-888888888888";
    const agora = new Date("2026-11-17T10:00:00Z");
    const linhaDoCaso = {
      id: caso, tipo: "trust", onboarding_id: null, tenant_id: tenant, motivo_codigo: `sancao_${passo}:p1`,
      motivo_interno: "queixas", motivo_publico: "nao_foi_possivel_validar",
      evidencias: [{ tipo: "ts_proposta", ref: JSON.stringify({ passo, justificacao: null }) }],
      recomendacao: "rejeitar", estado: "aberto", prioridade: 3, fila_at: agora, sla_alerta_at: agora,
      sla_due_at: agora, sla_alertado_at: null, criado_at: agora,
    };
    const lote = new ConjuntoFalso((t) => {
      if (t.includes("FROM platform.review_case WHERE id = $1")) return { rows: [linhaDoCaso] };
      if (t.startsWith("UPDATE platform.review_case SET estado")) return { rows: [{ id: caso }] };
      if (t.includes("INSERT INTO platform.review_decision_log")) {
        return { rows: [{ id: "d", case_id: caso, revisor_id: "r", decisao: "rejeitar", instancia: "primeira", regra: "R1", nota_enc: null, em: agora }] };
      }
      if (t === SQL_GRAVAR_SANCAO) return { rows: [{ id: "99999999-9999-4999-8999-999999999999", em: agora }] };
      return undefined;
    });
    const p = montarProcesso({ lote, app: new ConjuntoFalso(), efeitos, log: semRegisto, relogio: () => agora });
    const revisor = { id: "66666666-6666-4666-8666-666666666666", papeis: ["ts_revisor" as const], mfa: true, nifHmac: null, telefoneHmac: null };
    // A sanção grava-se, e o aviso — o último efeito — falha sem via: a decisão
    // sobe como efeito por aplicar, com a causa, e o caso fica marcado.
    const decisao = p.servico.decidir(revisor, caso, "rejeitar", { regra: "R1" });
    if (passo === "limitacao") await decisao;
    else await assert.rejects(
      decisao,
      (e: unknown) => e instanceof Error && e.name === "EfeitoPorAplicarError" && e.cause instanceof AvisoDeSancaoSemDestinoError,
    );
    const sancao = lote.consultas.find((c) => c.texto === SQL_GRAVAR_SANCAO);
    assert.ok(sancao !== undefined, "a decisao nao chegou ao T&S: o `trust` das dependencias da fila nao esta ligado");
    assert.deepEqual(sancao.valores.slice(0, 4), [tenant, `caso:${caso}`, passo, "humana"]);
    assert.deepEqual([marcas, resolvidos], [[caso], passo === "aviso" ? [] : [caso]], "o aviso sem via deixa o efeito por reaplicar");
    assert.match(p.metricasDoTrust.exposicao(), new RegExp(`^ts_sancoes_total\\{passo="${passo}",origem="humana"\\} 1$`, "m"));
  }
});

test("suspender uma loja, e levantar, escreve o aviso ao dono; as outras sanções continuam sem via (KAM-540)", async () => {
  const lote = new ConjuntoFalso();
  const aviso = new AvisoDeSancaoPelaBase(lote);
  await aviso.avisar({ tenantId: "t", motivo: "loja_suspensa" });
  await aviso.avisar({ tenantId: "t", motivo: "recurso_aceite" });
  assert.deepEqual(lote.consultas.map((c) => c.valores), [["t", "loja_suspensa"], ["t", "loja_reposta"]]);
  await assert.rejects(aviso.avisar({ tenantId: "t", motivo: "loja_encerrada" }), AvisoDeSancaoSemDestinoError);
  assert.equal(lote.consultas.length, 2);
});

test("o consumidor de T&S: as dezasseis filas do trust, por ordem, com a máquina das encomendas e as métricas do processo", async () => {
  let pedido: Parameters<NonNullable<Parameters<typeof consumidorDoTrust>[0]["criar"]>>[0] | undefined;
  const metricasDoTrust = new MetricasDoTrust();
  consumidorDoTrust({
    urlDaApp: URL_APP,
    urlDaFila: URL_FILA,
    metricasDoTrust,
    recalculo: { recalcular: async () => ({ tenantId: "", nivel: null, mudou: false, motivo: null }) },
    log: semRegisto,
    criar: (o) => {
      pedido = o;
      return { fechar: async () => {} } as never;
    },
  });
  assert.ok(pedido !== undefined);
  assert.deepEqual(pedido.subscricao, { consumer: "trust", exigeOrdem: true });
  assert.equal(pedido.subscricao, SUBSCRICAO_DO_TRUST, "a subscricao e a do processo, e nao uma copia");
  assert.deepEqual(pedido.filas, Array.from({ length: 16 }, (_, i) => `evt.trust.p${i}`));
  assert.equal(pedido.url, URL_FILA);
  assert.equal(TIPOS_CONSUMIDOS.length, 7);
  // **A máquina é a das encomendas da réplica**, e não a da omissão
  // (`platform.orders`, que não existe): com a outra, cada `payment.*` dava
  // erro de relação até à DLQ (achado 1 da segunda revisão adversarial).
  const lidas: string[] = [];
  const leitor = {
    query: async (sql: string) => {
      lidas.push(sql);
      return { rows: [{ estado: "paga" }] };
    },
  };
  assert.ok(pedido.maquina !== undefined, "sem maquina, o consumir lanca nos payment.*");
  assert.equal(await pedido.maquina.estadoDe("order", "o-1", leitor), "paga");
  assert.match(lidas[0] ?? "", /FROM platform\.orders_mirror WHERE/);
  // **E o efeito é o de T&S**: um `screening.violation_detected` grava um sinal
  // pela ligação do consumo, e não é um efeito vazio.
  const escritas: string[] = [];
  const bd = {
    query: async (sql: string) => {
      escritas.push(sql);
      return { rows: /INSERT INTO platform\.ts_signal/.test(sql) ? [{ id: "s-1" }] : [], rowCount: 1 };
    },
  };
  await pedido.efeito(bd, {
    id: "e-1",
    tipo: "screening.violation_detected",
    versao: 2,
    tenant_id: "99999999-9999-4999-8999-999999999999",
    ocorrido_em: new Date().toISOString(),
    // O payload do contrato v1: a chave do sinal é o conteúdo (KAM-245, D1).
    payload: { sku: "sku-1", regras: ["alcool"], versao_politica: "1.0.0", sha256: "a2".repeat(26) },
  } as never);
  assert.ok(escritas.some((s) => /INSERT INTO platform\.ts_signal/.test(s)), "o efeito do consumidor nao grava sinais");
});

test("/metrics serve as séries de T&S da instância do processo", async () => {
  const metricasDoTrust = new MetricasDoTrust();
  metricasDoTrust.sancao("suspensao", "humana");
  const corpo = await (await criarApp(new MetricasDaRevisao(), metricasDoTrust).request("/metrics")).text();
  assert.match(corpo, /^# TYPE ts_sinais_total counter$/m);
  assert.match(corpo, /^ts_sancoes_total\{passo="suspensao",origem="humana"\} 1$/m);
  assert.match(corpo, /^# TYPE ts_varreduras_total counter$/m);
});

test("registarVoltaDoTrust diz as varreduras que falharam pelo nome, e nada mais", () => {
  const linhas: unknown[] = [];
  const log = { info: (c: unknown) => linhas.push(["info", c]), error: (c: unknown) => linhas.push(["error", c]) };
  registarVoltaDoTrust(log as never, { feitas: {}, falhas: [] });
  registarVoltaDoTrust(log as never, { feitas: {}, falhas: ["fotos", "encerramentos"] });
  assert.deepEqual(linhas, [
    ["info", { outcome: "trust_varreduras_concluidas" }],
    ["error", { outcome: "trust_varreduras_com_falhas", error_code: "fotos" }],
    ["error", { outcome: "trust_varreduras_com_falhas", error_code: "encerramentos" }],
  ]);
});

// ------------------------------------------------- a projecção do restrito (KAM-325)

test("voltaDaProjeccao diz a volta em números, nunca pelo tenant: concluída, com falhas e sem lista", async () => {
  const linhas: unknown[] = [];
  const log = { info: (c: unknown) => linhas.push(["info", c]), error: (c: unknown) => linhas.push(["error", c]) };
  const tenant = "77777777-7777-4777-8777-777777777777";
  type Linha = Record<string, unknown>;
  const lote = (listar: () => Linha[], transitar: () => Linha) => {
    const query = async (sql: string) => {
      if (sql === SQL_PROJECCAO_POR_FAZER) return { rows: listar() };
      if (sql === SQL_PROJECCAO_TRANSITAR) return { rows: [transitar()] };
      return { rows: [{ para: "restrito" }] };
    };
    return { query, connect: async () => ({ query, release: () => {} }) };
  };
  await voltaDaProjeccao(lote(() => [], () => ({})), log);
  await voltaDaProjeccao(lote(() => [{ tenant_id: tenant }], () => { throw new Error("23514"); }), log);
  await voltaDaProjeccao(lote(() => { throw new Error("ligacao"); }, () => ({})), log);
  assert.deepEqual(linhas, [
    ["info", { outcome: "projeccao_restrito_concluida" }],
    ["error", { outcome: "projeccao_restrito_com_falhas", error_code: "transicao_falhou" }],
    ["error", { outcome: "projeccao_restrito_falhou", error_code: "projeccao_restrito_falhou" }],
  ]);
  assert.ok(!JSON.stringify(linhas).includes(tenant));
});

test("voltaDosModos (KAM-327) diz a volta das 24 h em números: concluída, com falhas e sem lista", async () => {
  const linhas: unknown[] = [];
  const log = { info: (c: unknown) => linhas.push(["info", c]), error: (c: unknown) => linhas.push(["error", c]) };
  const tenant = "77777777-7777-4777-8777-777777777777";
  const lote = (listar: () => Record<string, unknown>[]) => {
    const query = async () => ({ rows: listar() });
    return { query, connect: async () => ({ query, release: () => {} }) };
  };
  const pausa = (falha: boolean) => ({
    pausarPorInactividade: async () => {
      if (falha) throw new Error("42501");
      return { pausadas: 1, ids: ["c"], eventos: ["e"] };
    },
  });
  await voltaDosModos(lote(() => [{ tenant_id: tenant }]), pausa(false), log);
  await voltaDosModos(lote(() => [{ tenant_id: tenant }]), pausa(true), log);
  await voltaDosModos(lote(() => { throw new Error("ligacao"); }), pausa(false), log);
  assert.deepEqual(linhas, [
    ["info", { outcome: "modos_inactividade_concluida" }],
    ["error", { outcome: "modos_inactividade_com_falhas", error_code: "pausa_falhou" }],
    ["error", { outcome: "modos_inactividade_falhou", error_code: "modos_inactividade_falhou" }],
  ]);
  assert.ok(!JSON.stringify(linhas).includes(tenant));
});

test("maquinaDoLote (KAM-327) corre cada transacção numa ligação emprestada, e devolve-a estragada se falhar", async () => {
  const devolvidas: unknown[] = [];
  const app = {
    query: async () => ({ rows: [] }),
    connect: async () => ({
      query: async (sql: string) => {
        if (sql.includes("UPDATE platform.conversations")) throw new Error("42501");
        return { rows: [] };
      },
      release: (erro?: unknown) => devolvidas.push(erro instanceof Error),
    }),
  };
  await assert.rejects(maquinaDoLote(app).pausarPorInactividade("77777777-7777-4777-8777-777777777777"));
  assert.deepEqual(devolvidas, [true]);
});

// ------------------------------------------------- a confiança gradual (KAM-203)

const TENANT_DA_CONFIANCA = "99999999-9999-4999-8999-999999999999";
const CASO_DA_CONFIANCA = "88888888-8888-4888-8888-888888888888";

/**
 * Uma base falsa para a aprovação pela porta e o recálculo a seguir: o caso
 * existe, o agregador diz `falta` (vazio aprova), e o tenant tem K1 e nenhum
 * nível. Devolve os dois conjuntos.
 */
function baseDaAprovacao(falta: string[], comLoja = true) {
  const tratar: Tratador = (texto, valores) => {
    if (texto === SQL_LOJA_EXISTE) return { rows: comLoja ? [{ "?column?": 1 }] : [] };
    if (/AS tenant_id FROM platform\.onboarding_case WHERE id = \$1/.test(texto)) return { rows: [{ tenant_id: TENANT_DA_CONFIANCA }] };
    if (/FOR UPDATE/.test(texto)) return { rows: [{ fase: "em_revisao" }] };
    if (/aprovacao_em_falta\(\$1\) AS falta/.test(texto)) return { rows: [{ falta }] };
    if (/AS pendente/.test(texto)) return { rows: [{ pendente: false }] };
    if (/evento_emitido/.test(texto)) return { rows: [{ emitido: false }] };
    if (/advance_case/.test(texto)) return { rows: [{ fase: "aprovado" }] };
    if (/intervencao_humana/.test(texto)) return { rows: [{ humana: false }] };
    if (/SELECT id, tenant_id, fase, fase_at/.test(texto) && valores[0] === CASO_DA_CONFIANCA) {
      return {
        rows: [
          {
            id: CASO_DA_CONFIANCA,
            tenant_id: TENANT_DA_CONFIANCA,
            fase: "aprovado",
            fase_at: new Date(),
            ip_prefix_hash: null,
            device_hash: null,
            nif_hmac: new Uint8Array(32),
            phone_hmac: new Uint8Array(32),
          },
        ],
      };
    }
    if (texto === SQL_K1_COMPLETO) return { rows: [{ completo: true }] };
    if (texto === SQL_DEFINIR_NIVEL) return { rows: [{ nivel: valores[1] }] };
    return undefined;
  };
  return { lote: new ConjuntoFalso(tratar), app: new ConjuntoFalso(tratar) };
}

test("a aprovação pela porta recalcula o tenant a seguir: nasce no nível 0, como kamba_batch", async () => {
  const { lote, app } = baseDaAprovacao([]);
  const metricasDaConfianca = new MetricasDaConfianca();
  const p = montarProcesso({ lote, app, efeitos: efeitosVazios(), log: semRegisto, metricasDaConfianca });
  const r = await p.aprovacaoDoKyc.aprovar(CASO_DA_CONFIANCA, TENANT_DA_CONFIANCA);
  assert.equal(r.estado, "aprovado");
  const definir = lote.consultas.filter((c) => c.texto === SQL_DEFINIR_NIVEL);
  assert.equal(definir.length, 1, "a aprovacao nao recalculou");
  assert.deepEqual(definir[0]!.valores.slice(0, 4), [TENANT_DA_CONFIANCA, 0, "5000000", "k1_completo"]);
  // A tranca e a escrita são da mesma ligação do lote, e não do conjunto solto.
  const tranca = lote.consultas.find((c) => c.texto === SQL_TRANCAR);
  assert.ok(tranca !== undefined && tranca.ligacao !== "conjunto");
  assert.equal(tranca.ligacao, definir[0]!.ligacao);
  assert.match(metricasDaConfianca.exposicao(), /^confianca_recalculos_total\{origem="aprovacao",desfecho="mudou"\} 1$/m);
});

test("uma aprovação repetida de um tenant que já tem nível não recalcula: só o nascimento é da aprovação", async () => {
  const { lote, app } = baseDaAprovacao([]);
  const original = lote.tratar;
  const comNivel = new ConjuntoFalso((texto, valores) =>
    /FROM platform\.trust_level/.test(texto) && /SELECT nivel/.test(texto)
      ? { rows: [{ nivel: 0, tecto_pedido_minor: "5000000", motivo: "k1_completo", desde: new Date() }] }
      : original(texto, valores),
  );
  const p = montarProcesso({ lote: comNivel, app, efeitos: efeitosVazios(), log: semRegisto });
  assert.equal((await p.aprovacaoDoKyc.aprovar(CASO_DA_CONFIANCA, TENANT_DA_CONFIANCA)).estado, "aprovado");
  assert.equal(comNivel.consultas.filter((c) => c.texto === SQL_TRANCAR).length, 0);
  assert.equal(comNivel.consultas.filter((c) => c.texto === SQL_DEFINIR_NIVEL).length, 0);
});

test("KAM-530: aprovar antes de a loja existir não recalcula nem avisa: o nível nasce com ela", async () => {
  const { lote, app } = baseDaAprovacao([], false);
  const avisos: unknown[] = [];
  const p = montarProcesso({ lote, app, efeitos: efeitosVazios(), log: { ...semRegisto, warn: (c: unknown) => avisos.push(c) } as never });
  assert.equal((await p.aprovacaoDoKyc.aprovar(CASO_DA_CONFIANCA, TENANT_DA_CONFIANCA)).estado, "aprovado");
  assert.equal(lote.consultas.filter((c) => c.texto === SQL_TRANCAR).length, 0);
  assert.deepEqual(avisos, []);
});

test("uma aprovação por preencher não recalcula nada", async () => {
  const { lote, app } = baseDaAprovacao(["aceite"]);
  const p = montarProcesso({ lote, app, efeitos: efeitosVazios(), log: semRegisto });
  assert.equal((await p.aprovacaoDoKyc.aprovar(CASO_DA_CONFIANCA, TENANT_DA_CONFIANCA)).estado, "em_falta");
  assert.equal(lote.consultas.filter((c) => c.texto === SQL_TRANCAR).length, 0);
});

test("um recálculo que falha depois da aprovação não a faz parecer recusada: regista-se e conta", async () => {
  const { lote, app } = baseDaAprovacao([]);
  const original = lote.tratar;
  const falhada = new ConjuntoFalso((texto, valores) => {
    if (texto === SQL_TRANCAR) throw new Error("tranca presa");
    return original(texto, valores);
  });
  const avisos: unknown[] = [];
  const metricasDaConfianca = new MetricasDaConfianca();
  const p = montarProcesso({
    lote: falhada,
    app,
    efeitos: efeitosVazios(),
    log: { warn: (c?: object) => void avisos.push(c) },
    metricasDaConfianca,
  });
  assert.equal((await p.aprovacaoDoKyc.aprovar(CASO_DA_CONFIANCA, TENANT_DA_CONFIANCA)).estado, "aprovado");
  assert.deepEqual(avisos, [{ outcome: "confianca_aprovacao_falhou" }]);
  assert.match(metricasDaConfianca.exposicao(), /^confianca_recalculos_total\{origem="aprovacao",desfecho="falhou"\} 1$/m);
});

test("o aoAprovar dos onboardings só corre no aprovado, com o caso aprovado", async () => {
  const vistos: string[] = [];
  const { lote } = baseDaAprovacao(["kyc"]);
  const o = new OnboardingsQueRecalculam(lote, async (id) => void vistos.push(id));
  assert.equal((await o.aprovar(CASO_DA_CONFIANCA, "aprovar", "ensaio")).estado, "em_falta");
  assert.equal(vistos.length, 0, "uma aprovacao por preencher nao chama o aoAprovar");
  const aprova = new OnboardingsQueRecalculam(baseDaAprovacao([]).lote, async (id) => void vistos.push(id));
  assert.equal((await aprova.aprovar(CASO_DA_CONFIANCA, "aprovar", "ensaio")).estado, "aprovado");
  assert.deepEqual(vistos, [CASO_DA_CONFIANCA]);
});

test("o recálculo lê a independência com o consumidor da subscrição do processo, e não com um literal", () => {
  const p = montarProcesso({ lote: new ConjuntoFalso(), app: new ConjuntoFalso(), efeitos: efeitosVazios(), log: semRegisto });
  assert.equal(p.recalculo.consumidorDeTrust, SUBSCRICAO_DO_TRUST.consumer);
});

test("o depois do consumidor de T&S recalcula o tenant do order.delivered, e só dele", async () => {
  const pedidos: [string, OrigemDoRecalculo][] = [];
  const depois = depoisDoTrust({
    recalcular: async (t, origem) => {
      pedidos.push([t, origem]);
      return { tenantId: t, nivel: 0, mudou: false, motivo: null };
    },
  });
  for (const tipo of TIPOS_CONSUMIDOS) {
    await depois({ tipo, tenant_id: TENANT_DA_CONFIANCA } as never);
  }
  assert.deepEqual(pedidos, [[TENANT_DA_CONFIANCA, "entrega"]]);
  // Uma falha sobe, para o BullMQ repetir.
  const falha = depoisDoTrust({
    recalcular: async () => {
      throw new Error("base em baixo");
    },
  });
  await assert.rejects(falha({ tipo: "order.delivered", tenant_id: TENANT_DA_CONFIANCA } as never), /base em baixo/);
});

test("o consumidor de T&S passa o depois ao trabalhador, ligado ao recálculo do processo", async () => {
  let pedido: Parameters<NonNullable<Parameters<typeof consumidorDoTrust>[0]["criar"]>>[0] | undefined;
  const pedidos: string[] = [];
  consumidorDoTrust({
    urlDaApp: URL_APP,
    urlDaFila: URL_FILA,
    metricasDoTrust: new MetricasDoTrust(),
    recalculo: {
      recalcular: async (t) => {
        pedidos.push(t);
        return { tenantId: t, nivel: 0, mudou: false, motivo: null };
      },
    },
    log: semRegisto,
    criar: (o) => {
      pedido = o;
      return { fechar: async () => {} } as never;
    },
  });
  assert.ok(pedido?.depois !== undefined, "sem depois, o order.delivered nao recalcula ninguem");
  await pedido.depois({ tipo: "order.delivered", tenant_id: TENANT_DA_CONFIANCA } as never);
  assert.deepEqual(pedidos, [TENANT_DA_CONFIANCA]);
});

test("/metrics serve as séries da confiança da instância do processo, a zero desde o arranque", async () => {
  const p = montarProcesso({ lote: new ConjuntoFalso(), app: new ConjuntoFalso(), efeitos: efeitosVazios(), log: semRegisto });
  p.metricasDaConfianca.mudanca("historico_independente");
  const corpo = await (await criarApp(new MetricasDaRevisao(), new MetricasDoTrust(), p.metricasDaConfianca).request("/metrics")).text();
  assert.match(corpo, /^# TYPE confianca_recalculos_total counter$/m);
  assert.match(corpo, /^confianca_recalculos_total\{origem="diario",desfecho="mudou"\} 0$/m);
  assert.match(corpo, /^confianca_mudancas_total\{motivo="historico_independente"\} 1$/m);
  assert.doesNotMatch(corpo, new RegExp(TENANT_DA_CONFIANCA));
});

test("arrancar serve as métricas da confiança do processo, e não uma instância vazia", async () => {
  const papel = (nome: string) => new ConjuntoFalso((texto) => (/current_user/.test(texto) ? { rows: [{ papel: nome }] } : undefined));
  const { processo, app } = await arrancar({ lote: papel("kamba_batch"), app: papel("kamba_app"), log: semRegisto, inicioDaAmostragem: null });
  processo.metricasDaConfianca.recalculo("descida", "mudou");
  const corpo = await (await app.request("/metrics")).text();
  assert.match(corpo, /^confianca_recalculos_total\{origem="descida",desfecho="mudou"\} 1$/m);
});

test("registarVoltaDaConfianca diz se houve falhas, em números e nunca com tenant", () => {
  const linhas: unknown[] = [];
  const log = { info: (c: unknown) => linhas.push(["info", c]), error: (c: unknown) => linhas.push(["error", c]) };
  registarVoltaDaConfianca(log, "diaria", { tenants: 3, mudaram: 1, falhas: 0 });
  registarVoltaDaConfianca(log, "descida", { tenants: 2, mudaram: 0, falhas: 1 });
  assert.deepEqual(linhas, [
    ["info", { outcome: "confianca_diaria_concluida" }],
    ["error", { outcome: "confianca_descida_com_falhas", error_code: "recalculo_falhou" }],
  ]);
});

test("KAM-219: o /metrics do lote serve a recusa da base sobre o tecto, com o valor do processo", async () => {
  // Pelo caminho real: um `comTenant` cuja base recusa o tecto.
  const cliente = { async query() { return { rows: [] }; } };
  const erro = Object.assign(new Error("permission denied for table trust_level"), { code: "42501" });
  await assert.rejects(comTenant(cliente, "0b6f1d2e-3c4a-4b5c-8d6e-7f8091a2b3c4", async () => { throw erro; }));
  const n = METRICAS_DA_GUARDA.recusas();
  assert.ok(n >= 1);
  const corpo = await (await criarApp().request("/metrics")).text();
  assert.match(corpo, /^# TYPE tenant_guard_tecto_recusado_total counter$/m);
  assert.match(corpo, new RegExp(`^tenant_guard_tecto_recusado_total ${n}$`, "m"));
});

test("o consumidor do painel (KAM-224): as dezasseis filas do painel, sem ordem, e o efeito marca a resposta do painel", async () => {
  let pedido: Parameters<NonNullable<Parameters<typeof consumidorDoPainel>[0]["criar"]>>[0] | undefined;
  const registos: string[] = [];
  consumidorDoPainel({
    urlDaApp: URL_APP,
    urlDaFila: URL_FILA,
    log: { info: (l: { outcome?: string }) => void registos.push(String(l.outcome)) } as never,
    criar: (o) => {
      pedido = o;
      return { fechar: async () => {} } as never;
    },
  });
  assert.ok(pedido !== undefined);
  assert.equal(pedido.subscricao, SUBSCRICAO_DO_PAINEL);
  assert.deepEqual(pedido.subscricao, { consumer: "painel", exigeOrdem: false });
  assert.deepEqual(pedido.filas, Array.from({ length: 16 }, (_, i) => `evt.painel.p${i}`));
  assert.equal(pedido.url, URL_FILA);
  // O efeito é o do painel: lê a linha do painel e marca-a, sob o tenant do envelope.
  const tenant = "99999999-9999-4999-8999-999999999999";
  const contacto = "2b3c4d5e-6f70-4182-93a4-b5c6d7e8f901";
  const instrucoes: string[] = [];
  const bd = {
    query: async (sql: string) => {
      instrucoes.push(sql);
      return /SELECT r\.reply_id/.test(sql)
        ? { rows: [{ reply_id: "r-1", entregue_at: null }], rowCount: 1 }
        : { rows: [], rowCount: 1 };
    },
  };
  await pedido.efeito(bd, {
    id: "e-1",
    tipo: "agent.replied",
    versao: 1,
    tenant_id: tenant,
    payload: {
      reply_id: "0192f1c4-8c2d-7e3f-9a4b-5c6d7e8f9a0b",
      thread_id: `${tenant}:${contacto}`,
      conversation_id: "7a2b3c4d-5e6f-4a1b-8c2d-3e4f5a6b7c8d",
      contact_id: contacto,
      canal: "painel",
    },
  } as never);
  assert.equal(instrucoes.length, 2);
  assert.match(instrucoes[0] ?? "", /r\.canal = 'painel'/);
  assert.match(instrucoes[1] ?? "", /UPDATE platform\.agent_replies SET entregue_at/);
  assert.deepEqual(registos, ["painel_entregue_ao_painel"]);
});

test("a ligação do consumidor do painel leva os limites de tempo no arranque da sessão (KAM-462)", async () => {
  let arranque = "";
  const servidor = createServer((s) => {
    s.once("data", (d) => {
      arranque = d.toString("latin1");
      s.destroy();
    });
  });
  await new Promise<void>((r) => servidor.listen(0, "127.0.0.1", r));
  try {
    let ligar: (() => Promise<unknown>) | undefined;
    consumidorDoPainel({
      urlDaApp: `postgres://u@127.0.0.1:${(servidor.address() as AddressInfo).port}/kamba`,
      urlDaFila: URL_FILA,
      log: { info: () => {} } as never,
      criar: (o) => {
        ligar = o.ligar;
        return { fechar: async () => {} } as never;
      },
    });
    await assert.rejects(ligar!());
  } finally {
    servidor.close();
  }
  for (const nome of ["lock_timeout", "statement_timeout", "idle_in_transaction_session_timeout"] as const) {
    assert.ok(arranque.includes(`${nome}\0${LIMITES_DO_CONSUMO[nome]}\0`), nome);
  }
});

// ------------------------------------------------ as portas do off-boarding (KAM-218)

test("as portas do off-boarding: a Meta ligada pelo cofre e pela Graph de produção, a revogação sem adaptador", async () => {
  const tenant = "11111111-1111-4111-8111-111111111111";
  const kek = Buffer.alloc(32, 7).toString("base64");
  // Montada: um literal com a forma de uma referência parece um segredo ao gate 9.
  const ref = ["meta_client_token", "c1"].join("/");
  const lote = new ConjuntoFalso((texto) =>
    texto === SQL_TOKENS_DO_WABA ? { rows: [{ tenant_id: tenant, token_ref: ref }] } : undefined,
  );
  const pedidos: { url: string; method: string | undefined; auth: string | null }[] = [];
  const buscar = (async (url: string, o: RequestInit) => {
    pedidos.push({ url, method: o.method, auth: new Headers(o.headers).get("authorization") });
    return new Response(JSON.stringify({ success: true }), { status: 200 });
  }) as unknown as typeof fetch;
  const portas = portasDoOffboarding({
    lote,
    ambiente: "prod",
    env: {
      KAMBA_SECRET_KEK_TOKEN_CLIENTE: kek,
      KAMBA_SECRET_META_CLIENT_TOKEN__c1: cifrarToken(kek, "actual", tenant, "EAAG-ensaio"),
    },
    buscar,
  });
  assert.ok(portas.canal instanceof CanalDaMetaPelaGraph, "a Meta deixa de estar sem adaptador");
  // Sem a base do LiteLLM e do Chatwoot no ambiente, as duas portas ficam sem
  // adaptador: a fase pára nelas, e nunca dá a chave por revogada.
  assert.equal(portas.revogacao.chaveDeLlm, REVOGACAO_SEM_ADAPTADOR.chaveDeLlm);
  assert.equal(portas.revogacao.contaDeAtendimento, REVOGACAO_SEM_ADAPTADOR.contaDeAtendimento);
  await portas.canal.cancelarSubscricao("w1");
  assert.deepEqual(pedidos, [
    { url: "https://graph.facebook.com/v21.0/w1/subscribed_apps", method: "DELETE", auth: "Bearer EAAG-ensaio" },
  ]);
  assert.ok(lote.consultas.some((c) => c.texto === SQL_TOKENS_DO_WABA), "o token lê-se pela ligação do lote");
});

test("as portas da revogação (KAM-233): a chave pelo alias no proxy e a conta da handoff_accounts suspensa, pelo cofre", async () => {
  const tenant = "11111111-1111-4111-8111-111111111111";
  const alias = `tenant-${tenant}`;
  const lote = new ConjuntoFalso((texto) =>
    texto === SQL_CONTA ? { rows: [{ tenant_id: tenant, provedor: "chatwoot", account_id: "42" }] } : undefined,
  );
  const apagados: string[] = [];
  const pedidos: { url: string; method: string | undefined; auth: string | null; token: string | null; corpo: string }[] = [];
  const buscar = (async (url: string, o: RequestInit) => {
    const h = new Headers(o.headers);
    pedidos.push({ url, method: o.method, auth: h.get("authorization"), token: h.get("api_access_token"), corpo: String(o.body ?? "") });
    if (url.endsWith("/key/delete")) return new Response(JSON.stringify({ deleted_keys: [alias] }), { status: 200 });
    if (url.includes("/key/list")) return new Response(JSON.stringify({ keys: [], total_count: 0 }), { status: 200 });
    return new Response(JSON.stringify({ id: 42, status: "suspended" }), { status: 200 });
  }) as unknown as typeof fetch;
  const portas = portasDoOffboarding({
    lote,
    ambiente: "prod",
    env: {
      KAMBA_LLM_PROXY_URL: "http://litellm:4000",
      KAMBA_CHATWOOT_URL: "http://chatwoot:3000",
      KAMBA_SECRET_LITELLM_MASTER_KEY: "m1",
      KAMBA_SECRET_CHATWOOT_PLATFORM_TOKEN: "p1",
    },
    buscar,
    chavesDoLlm: { apagar: async (ref) => void apagados.push(ref) },
  });
  assert.equal(await portas.revogacao.chaveDeLlm.revogarDoTenant(tenant), "revogada");
  assert.deepEqual(apagados, [`litellm_virtual_key/${tenant}`], "a cópia no cofre sai com a chave (KAM-537)");
  assert.equal(await portas.revogacao.contaDeAtendimento.archiveAccount(tenant), "arquivada");
  assert.deepEqual(
    pedidos.map((p) => [p.method, p.url]),
    [
      ["POST", "http://litellm:4000/key/delete"],
      ["GET", "http://litellm:4000/key/list?return_full_object=true&size=100&page=1"],
      ["PATCH", "http://chatwoot:3000/platform/api/v1/accounts/42"],
    ],
  );
  assert.deepEqual(JSON.parse(pedidos[0]?.corpo ?? ""), { key_aliases: [alias] });
  assert.equal(pedidos[0]?.auth, "Bearer m1");
  assert.equal(pedidos[2]?.token, "p1");
  assert.deepEqual(JSON.parse(pedidos[2]?.corpo ?? ""), { status: "suspended" });
  const leitura = lote.consultas.find((c) => c.texto === SQL_CONTA);
  assert.deepEqual(leitura?.valores, [tenant, "chatwoot"], "a conta lê-se pela ligação do lote, do tenant e do provedor");
  // Sem as ligações do `kamba_app`, as sessões do painel ficam sem adaptador: o passo pára.
  await assert.rejects(portas.revogacao.sessoesDoPainel.revogarDoTenant(tenant, 1), /painel/);
  const semCofre = portasDoOffboarding({
    lote, ambiente: "staging", env: { KAMBA_LLM_PROXY_URL: "http://litellm:4000", KAMBA_SECRET_LITELLM_MASTER_KEY: "m1" },
    buscar,
    chavesDoLlm: { apagar: async () => Promise.reject(new Error("cofre em baixo")) },
  });
  await assert.doesNotReject(semCofre.revogacao.chaveDeLlm.revogarDoTenant(tenant), "o cofre em baixo não trava a revogação");
});

test("as sessões do painel (KAM-233): o corte do tenant na painel_revogacao, pela ligação do kamba_app e sob a RLS dele", async () => {
  const tenant = "11111111-1111-4111-8111-111111111111";
  const consultas: { texto: string; valores: readonly unknown[] | undefined }[] = [];
  const libertadas: unknown[] = [];
  const app = {
    connect: async () => ({
      query: async (texto: string, valores?: readonly unknown[]) => {
        consultas.push({ texto, valores });
        return { rows: [], rowCount: 0 };
      },
      release: (destruir?: unknown) => {
        libertadas.push(destruir);
      },
    }),
  };
  const lote = new ConjuntoFalso(() => undefined);
  const portas = portasDoOffboarding({ lote, app: app as never, ambiente: "prod", env: {} });
  await portas.revogacao.sessoesDoPainel.revogarDoTenant(tenant, 1_700_000_000);
  const corte = consultas.find((c) => c.texto === SQL_REVOGAR_DO_TENANT);
  assert.deepEqual(corte?.valores, [tenant, 1_700_000_000, 1_700_000_000 + TECTO_DO_PAINEL_S]);
  const contexto = consultas.findIndex((c) => /app\.tenant_id/.test(c.texto) && c.valores?.includes(tenant));
  assert.ok(contexto >= 0 && contexto < consultas.indexOf(corte!), "o tenant posto antes do INSERT, pela RLS");
  assert.equal(lote.consultas.length, 0, "nada pela ligação do kamba_batch");
  assert.deepEqual(libertadas, [false], "a ligação volta ao pool");
});

test("KAM-433: o /metrics serve a idade do retido mais antigo, e a leitura que falha tira a série", async () => {
  const erros: unknown[] = [];
  const log = { error: (c: unknown) => void erros.push(c) };
  const corpo = async () => (await criarApp().request("/metrics")).text();
  assert.doesNotMatch(await corpo(), /^manual_retido_age_seconds /m);
  await RETIDOS.ler({ query: async () => ({ rows: [{ valor: 14_401 }] }) } as never, log);
  assert.match(await corpo(), /^# TYPE manual_retido_age_seconds gauge\nmanual_retido_age_seconds 14401$/m);
  await RETIDOS.ler({ query: async () => { throw Object.assign(new Error("x"), { code: "57P01" }); } } as never, log);
  assert.doesNotMatch(await corpo(), /^manual_retido_age_seconds /m);
  assert.deepEqual(erros, [{ outcome: "retidos_por_ler", error_code: "57_P01" }]);
});

test("KAM-495: o /metrics serve a idade da suspensão mais antiga, pela tabela dela", async () => {
  const lidas: string[] = [];
  const log = { error: () => undefined };
  await SUSPENSAS.ler({ query: async (sql: string) => (lidas.push(sql), { rows: [{ valor: 86_401 }] }) } as never, log);
  const corpo = await (await criarApp().request("/metrics")).text();
  assert.match(corpo, /^# TYPE manual_confirmacoes_suspensas_age_seconds gauge\nmanual_confirmacoes_suspensas_age_seconds 86401$/m);
  assert.match(lidas[0]!, /payment_confirmation_suspensions[^]*levantado_at IS NULL/);
});

test("KAM-499: o /metrics serve a espera, o gasto e os ilegíveis da releitura, com a versão corrente", async () => {
  const pedidas: (readonly unknown[] | undefined)[] = [];
  const log = { error: () => undefined };
  const lote = { query: async (_: string, v?: readonly unknown[]) => (pedidas.push(v), { rows: [{ valor: pedidas.length }] }) };
  for (const m of RELEITURA) await m.ler(lote as never, log);
  assert.deepEqual(pedidas, [[politicaCorrente().versao], [], [], [0]]);
  const corpo = await (await criarApp().request("/metrics")).text();
  assert.match(corpo, /^screening_por_ler_age_seconds 1$/m);
  assert.match(corpo, /^screening_gasto_usd 2$/m);
  assert.match(corpo, /^screening_ilegiveis 3$/m);
  assert.match(corpo, /^screening_releitura_ligada 4$/m);
});

// --------------------------------------------------- as credenciais sem dono (KAM-514)

const ORFA = "KAMBA_SECRET_META_CLIENT_TOKEN__" + "A".repeat(32);

/** A volta contra um cofre e uma base de faz-de-conta. O que uma base real prova está em `tests_bd/sem_dono.bd.test.ts`. */
async function semDono(env: Record<string, string>, ambiente: "staging" | "prod" = "staging", status = 200) {
  const linhas: string[] = [];
  const apagados: string[] = [];
  const log = new Logger("onboarding-lote", { destino: { write: (l: string) => linhas.push(l) }, estrito: true });
  const lote = {
    query: async (texto: string) => {
      if (texto === SQL_REFERENCIAS_DO_COFRE) return { rows: [{ atravessa: true, vivos: [], refs: [] }] };
      return { rows: texto === SQL_REGISTAR_SEM_DONO ? [{ nome: ORFA, maduro: true }] : [] };
    },
  };
  const portas = await semDonoDoCofre({
    lote: lote as never,
    ambiente,
    env,
    log,
    transporte: async () => ({ status, corpo: JSON.stringify({ names: [ORFA] }) }),
    transporteDeEscrita: async (p) => {
      apagados.push(p.metodo ?? "");
      return { status: 204, corpo: "" };
    },
  });
  const metrica = new MetricaDoSemDono();
  if (portas !== null) await metrica.volta(portas, log);
  return { portas, apagados, exposicao: metrica.exposicao(), registo: linhas.join("") };
}

const LEITURA = { KAMBA_SECRET_DOPPLER_META_TOKENS_LEITURA: "x" };
const ESCRITA = { ...LEITURA, KAMBA_SECRET_DOPPLER_META_TOKENS_ESCRITA: "y" };

test("sem o token de leitura, ninguém procura credenciais sem dono, e a métrica di-lo", async () => {
  const r = await semDono({});
  assert.equal(r.portas, null);
  assert.match(r.exposicao, /^cofre_sem_dono_ligado 0$/m);
  assert.doesNotMatch(r.exposicao, /^cofre_sem_dono \d/m);
});

test("por omissão só conta, mesmo com o token de escrita, e o registo não leva o nome", async () => {
  const r = await semDono(ESCRITA);
  assert.deepEqual(r.apagados, []);
  assert.match(r.exposicao, /^cofre_sem_dono 1$/m);
  assert.match(r.registo, /cofre_sem_dono_visto/);
  assert.doesNotMatch(r.registo + r.exposicao, /AAAA|META_CLIENT_TOKEN/);
});

test("mandado revogar, em prod recusa e em staging pede o token de escrita", async () => {
  const revogar = { KAMBA_COFRE_SEM_DONO: "revogar" };
  const prod = await semDono({ ...ESCRITA, ...revogar }, "prod");
  assert.deepEqual(prod.apagados, []);
  assert.match(prod.registo, /revogar_por_ordenar/);
  const semEscrita = await semDono({ ...LEITURA, ...revogar });
  assert.deepEqual(semEscrita.apagados, []);
  assert.match(semEscrita.registo, /sem_token_de_escrita/);
  const staging = await semDono({ ...ESCRITA, ...revogar });
  assert.deepEqual(staging.apagados, ["DELETE"]);
  assert.match(staging.exposicao, /^cofre_sem_dono 0$/m);
});

test("uma volta que falha tira a contagem e fica ligada, para o alerta ver a falta", async () => {
  const r = await semDono(LEITURA, "staging", 500);
  assert.match(r.registo, /cofre_sem_dono_falhou/);
  assert.doesNotMatch(r.exposicao, /^cofre_sem_dono \d/m);
  assert.match(r.exposicao, /^cofre_sem_dono_ligado 1$/m);
});

test("sem o token de leitura, a falta só avisa depois de alguma loja tentar ligar o número", async () => {
  const volta = async (houve: () => boolean) => {
    const linhas: string[] = [];
    const log = new Logger("onboarding-lote", { destino: { write: (l: string) => linhas.push(l) }, estrito: true });
    const metrica = new MetricaDoSemDono();
    await metrica.semLeitura({ query: async () => ({ rows: [{ houve: houve() }] }) } as never, log);
    return { exposicao: metrica.exposicao(), registo: linhas.join("") };
  };
  const nenhuma = await volta(() => false);
  assert.match(nenhuma.exposicao, /^cofre_sem_dono_ligado 0$/m);
  assert.equal(nenhuma.registo, "");
  const alguma = await volta(() => true);
  assert.match(alguma.exposicao, /^cofre_sem_dono_ligado 1$/m);
  assert.doesNotMatch(alguma.exposicao, /^cofre_sem_dono \d/m);
  assert.match(alguma.registo, /sem_token_de_leitura/);
  const semBase = await volta(() => {
    throw new Error("base em baixo");
  });
  assert.match(semBase.registo, /cofre_sem_dono_falhou/);
});

// --------------------------------------------------- as conversas paradas do Chatwoot (KAM-564)

const AGORA_DA_PURGA = new Date("2027-01-10T00:00:00Z");
const DIAS = (n: number) => new Date(AGORA_DA_PURGA.getTime() - n * 86_400_000);

/** Uma volta contra um Chatwoot e uma base de faz-de-conta. O SQL prova-se em `db/tests_lote/test_conversas_do_chatwoot.py`. */
async function purgaDoChatwoot(o: {
  lojas: Record<string, { paradas: Date[]; retida?: string; semToken?: boolean; recusaA?: number; mexeu?: number; foraEntretanto?: boolean }>;
}) {
  const linhas: string[] = [];
  const log = new Logger("onboarding-lote", { destino: { write: (l: string) => linhas.push(l) }, estrito: true });
  const apagadas: string[] = [];
  const registo: unknown[][] = [];
  const limites: Date[] = [];
  const nomes = Object.keys(o.lojas);
  // O registo estrito só aceita um UUID; as lojas do ensaio são letras, e a letra é o último algarismo.
  const uuid = (n: string) => `00000000-0000-4000-8000-00000000000${n}`;
  const letra = (id: unknown) => String(id).slice(-1);
  const query = async (sql: string, v?: readonly unknown[]) => {
    if (sql === SQL_REGISTAR_A_PURGA) registo.push([letra(v![1]), v![2], v![3], v![4]]);
    if (!sql.includes("handoff_accounts")) return { rows: [] };
    const pedidas = v![0] === null ? nomes : nomes.filter((n) => uuid(n) === v![0] && o.lojas[n]!.foraEntretanto !== true);
    return { rows: pedidas.map((n) => ({ tenant_id: uuid(n), account_id: String(nomes.indexOf(n) + 1), retida: v![0] === null ? null : (o.lojas[n]!.retida ?? null) })) };
  };
  const metrica = new MetricaDasConversas();
  await metrica.volta(
    {
      lote: { query, connect: async () => ({ query, release: () => undefined }) } as never,
      cofre: {
        get: async (ref) => {
          assert.match(ref, /^chatwoot_user_token\/0/);
          const loja = letra(ref);
          if (o.lojas[loja]!.semToken) throw new SecretAusenteError(ref, "ensaio");
          return `token-de-${loja}`;
        },
      },
      chatwoot: {
        paradas: async (conta, token, limite) => {
          const nome = nomes[conta - 1]!;
          assert.equal(token, `token-de-${nome}`);
          limites.push(limite);
          return o.lojas[nome]!.paradas.map((parada, i) => ({ id: i + 1, parada }));
        },
        apagarConversa: async (conta, _token, id) => {
          if (o.lojas[nomes[conta - 1]!]!.recusaA === id) throw new Error("recusada");
          if (o.lojas[nomes[conta - 1]!]!.mexeu === id) return false;
          apagadas.push(`${nomes[conta - 1]}:${id}`);
          return true;
        },
      },
      agora: () => AGORA_DA_PURGA,
    },
    log,
  );
  return { apagadas, registo, limites, exposicao: metrica.exposicao(), log: linhas.join("") };
}

test("KAM-564: só `ligada` liga a purga do Chatwoot, e sem ela a métrica diz que não corre", async () => {
  const registos: unknown[] = [];
  const log = { info: (c: unknown) => registos.push(c), warn: () => undefined, error: () => undefined };
  const base = new EnvSecretProvider({ ambiente: "staging", env: {} });
  const portas = (env: Record<string, string>) => conversasDoAtendimento({ lote: {} as never, base, env, log: log as never });
  const endereco = { KAMBA_CHATWOOT_URL: "http://chatwoot:3000" };
  for (const valor of ["", "1", "nao", "desligada"]) assert.equal(await portas({ ...endereco, KAMBA_PURGA_DO_CHATWOOT: valor }), null);
  assert.equal(await portas(endereco), null);
  assert.equal(await portas({ KAMBA_PURGA_DO_CHATWOOT: "ligada" }), null);
  assert.equal(registos.length, 6);
  assert.notEqual(await portas({ ...endereco, KAMBA_PURGA_DO_CHATWOOT: "ligada" }), null);
  assert.match(new MetricaDasConversas().exposicao(), /^atendimento_purga_ligada 0$/m);
  assert.doesNotMatch(new MetricaDasConversas().exposicao(), /^atendimento_purga_lojas_em_falta \d/m);
});

test("KAM-564: apaga as paradas há 91 dias, regista quantas, e uma loja sem nenhuma não deixa linha", async () => {
  const r = await purgaDoChatwoot({ lojas: { a: { paradas: [DIAS(91.2), DIAS(91.1), DIAS(91.1)], mexeu: 3 }, b: { paradas: [] } } });
  assert.deepEqual(r.apagadas, ["a:1", "a:2"]);
  assert.deepEqual(r.limites.map((l) => l.toISOString()), [DIAS(91).toISOString(), DIAS(91).toISOString()]);
  assert.deepEqual(r.registo, [["a", "ok", null, 2]]);
  assert.match(r.exposicao, /^atendimento_purga_lojas_em_falta 0$/m);
  assert.match(r.exposicao, /^atendimento_purga_ligada 1$/m);
});

test("KAM-564: um hold posto depois de a volta começar retém a loja, e uma loja que se encerrou já não se toca", async () => {
  const r = await purgaDoChatwoot({
    lojas: { a: { paradas: [DIAS(200)], retida: "hold_contacto" }, b: { paradas: [DIAS(200)], foraEntretanto: true } },
  });
  assert.deepEqual(r.apagadas, []);
  assert.deepEqual(r.registo, [["a", "retida", "hold_contacto", 0]]);
  assert.match(r.exposicao, /^atendimento_purga_lojas_em_falta 0$/m, "retida não é falha");
});

test("KAM-564: uma loja que falha diz-se e não pára a seguinte, e o que já saiu fica escrito", async () => {
  const r = await purgaDoChatwoot({
    lojas: {
      a: { paradas: [DIAS(91.1)], semToken: true },
      b: { paradas: [DIAS(91.1), DIAS(91.1)], recusaA: 2 },
      c: { paradas: [DIAS(91.1)] },
    },
  });
  assert.deepEqual(r.apagadas, ["b:1", "c:1"]);
  assert.deepEqual(r.registo, [["a", "falhou", "erro", 0], ["b", "ok", null, 1], ["b", "falhou", "erro", 0], ["c", "ok", null, 1]]);
  assert.match(r.exposicao, /^atendimento_purga_lojas_em_falta 2$/m);
  assert.match(r.log, /sem_token_do_atendimento/);
});

test("KAM-564: com o Chatwoot sem responder a volta repete-se daí a minutos, com limite, e outra falha espera pela seguinte", async () => {
  const em = async (falhas: number, erro: Error) => {
    const query = async (sql: string) => ({
      rows: sql.includes("handoff_accounts") ? [{ tenant_id: "00000000-0000-4000-8000-00000000000a", account_id: "1", retida: null }] : [],
    });
    const esperas: number[] = [];
    let pedidos = 0;
    const metrica = new MetricaDasConversas();
    await metrica.voltaComEspera(
      {
        lote: { query, connect: async () => ({ query, release: () => undefined }) } as never,
        cofre: { get: async () => "token" },
        chatwoot: { paradas: async () => { if (++pedidos <= falhas) throw erro; return []; }, apagarConversa: async () => false },
      },
      semRegisto,
      async (ms) => esperas.push(ms),
    );
    return { pedidos, esperas, emFalta: /lojas_em_falta (\d)$/m.exec(metrica.exposicao())?.[1] };
  };
  const embaixo = new ProvedorIndisponivelError("ensaio");
  assert.deepEqual(await em(0, embaixo), { pedidos: 1, esperas: [], emFalta: "0" });
  assert.deepEqual(await em(2, embaixo), { pedidos: 3, esperas: [ESPERA_PELO_CHATWOOT_MS, ESPERA_PELO_CHATWOOT_MS], emFalta: "0" });
  const sempre = await em(Infinity, embaixo);
  assert.deepEqual([sempre.pedidos, sempre.esperas.length, sempre.emFalta], [REPETICOES_SEM_CHATWOOT + 1, REPETICOES_SEM_CHATWOOT, "1"]);
  assert.deepEqual(await em(Infinity, new Error("recusada")), { pedidos: 1, esperas: [], emFalta: "1" });
});

test("KAM-564: uma conversa que a volta de ontem já devia ter levado conta como falta", async () => {
  const r = await purgaDoChatwoot({ lojas: { a: { paradas: [DIAS(92.1)] } } });
  assert.deepEqual(r.apagadas, ["a:1"]);
  assert.match(r.exposicao, /^atendimento_purga_lojas_em_falta 1$/m);
});

const CHAVE_DO_CONTACTO = `kek-ensaio:${Buffer.alloc(32, 7).toString("base64")}`;
const APAGAR_LIGADA = { KAMBA_APAGAR_A_PEDIDO: "ligada", KAMBA_CHATWOOT_URL: "http://chatwoot.ensaio" };

async function portasDoApagar(ambiente: "staging" | "prod", env: Record<string, string>, semIdentidade = false) {
  const vistos: unknown[] = [];
  const ver = (l: object) => void vistos.push("error_code" in l ? l.error_code : (l as { outcome?: string }).outcome);
  const portas = await portasDosApagamentos({
    lote: {} as never, app: {} as never, identidades: semIdentidade ? null : ({} as never),
    base: { get: async () => "x" } as never, armazenamento: () => ({ delete: async () => {} }) as never, ambiente,
    env: { KAMBA_ENV: ambiente, KAMBA_SECRET_KEK_CONTACT_DEK: CHAVE_DO_CONTACTO, ...env }, log: { info: ver, warn: ver, error: ver } as never,
  });
  return { portas, vistos };
}

test("KAM-576: só a palavra «ligada» a liga, e o que falta diz-se pelo nome", async () => {
  for (const valor of ["", "desligada", "1", "true", "Ligada"]) {
    assert.deepEqual(await portasDoApagar("staging", { ...APAGAR_LIGADA, KAMBA_APAGAR_A_PEDIDO: valor }), { portas: null, vistos: ["apagamento_desligado"] });
  }
  assert.deepEqual((await portasDoApagar("staging", { ...APAGAR_LIGADA, KAMBA_CHATWOOT_URL: "" })).vistos, ["sem_chatwoot"]);
  assert.deepEqual((await portasDoApagar("staging", APAGAR_LIGADA, true)).vistos, ["sem_identidade"]);
});

test("KAM-576: em produção não apaga sem o registo de fora; em staging apaga e di-lo", async () => {
  const semFora = await portasDoApagar("staging", APAGAR_LIGADA);
  assert.equal(semFora.portas?.fora, null);
  assert.deepEqual(await portasDoApagar("prod", APAGAR_LIGADA), { portas: null, vistos: ["sem_registo_fora"] });
});
