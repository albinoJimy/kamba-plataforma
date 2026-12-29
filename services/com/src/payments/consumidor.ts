/**
 * O processo do consumidor de `payment.*` do COM (KAM-055).
 *
 * É o segundo processo do `services/com`, ao lado do `server.ts`, e a razão de
 * ser um processo e não um módulo do servidor é a do `publicador.ts` e do
 * `consumidor.ts` do `worker-canal`: escala com réplicas, não com concorrência
 * por fila. Entra pelo *script* `pagamentos` do `package.json`, como o
 * `consumidor` daquele serviço.
 *
 * ## Este ficheiro é **só** o ponto de entrada, e isso é desenho
 *
 * As decisões vivem no `./arranque.ts` e o efeito no `./efeito.ts`. Aqui há
 * ligações, um `Worker` do BullMQ e um servidor HTTP — casca sobre coisas que só
 * se exercitam com PostgreSQL e Redis reais, e que não produzem cobertura V8.
 * É a mesma fronteira que o `ci/thresholds.yaml` desenha para o
 * `eventos/trabalhador_bullmq.ts`, para o `chr/fila.ts` e para o
 * `agr/trabalhador.ts`, e este ficheiro entra nos `excluidos` por essa razão —
 * com **o que pode errar em silêncio** no `arranque.ts`, que fica medido.
 *
 * ## O que faz, por esta ordem
 *
 * 1. **Verifica o arranque** (critério 4): a invariante global das subscrições
 *    de `payment.*` e a subscrição **deste** consumidor. Ver `./arranque.ts`.
 * 2. Levanta um *trabalhador* por partição da sua subscrição (16 filas, §6.5).
 * 3. Serve `/healthz` e `/metrics` na sua porta.
 *
 * ## Duas ligações, com dois papéis
 *
 * O consumo é `kamba_app`, sob RLS, e é a ligação que a transacção do efeito
 * usa. A leitura de `evt_subscricoes` é de **operação**: `kamba_app` não tem
 * `SELECT` nessa tabela (`db/tests/test_privilegios.py` dá-o só ao
 * `kamba_batch`), pelo que a verificação de arranque corre na ligação de
 * operação — a mesma escolha, e a mesma razão, do `worker-canal`.
 *
 * **E o que este processo não faz é reconciliar.** O reconciliador e o *gauge*
 * da DLQ são um por plataforma e já correm no `worker-canal`, com o seu *lock*
 * consultivo; um segundo a disputar o mesmo *lock* não acrescentava reposição
 * nenhuma e punha duas réplicas a ler a DLQ de todos os tenants.
 */

import { serve } from "@hono/node-server";
import { LIMITES_DO_CONSUMO } from "@kamba/core-ts";
import { MaquinaNaBase, filasDe, METRICAS, porLer, reporDeQuemLiga } from "@kamba/core-ts/eventos";
import { FilasBullmq } from "@kamba/core-ts/eventos/filas_bullmq";
import { criarTrabalhadores } from "@kamba/core-ts/eventos/trabalhador_bullmq";
import { instalar } from "@kamba/core-ts/logger";
import { Client } from "pg";

import { SERVICE } from "../meta.ts";
import { TIPOS_DO_CONSUMIDOR_DE_PAGAMENTOS } from "../orders/contrato.ts";
import {
  TABELA_DO_ESTADO,
  VARIAVEL_DA_BASE_POR_MODO,
  VARIAVEL_DA_FILA,
  VARIAVEL_DA_OPERACAO,
  VARIAVEL_DO_CONSUMER,
  VariavelEmFaltaError,
  consome,
  criarApp,
  exigir,
  exigirOrdemNosPagamentos,
  exigirSubscricaoActiva,
  exigirSubscricaoComOrdem,
  modo,
  porta,
} from "./arranque.ts";
import { efeitoDePagamento } from "./efeito.ts";
import { preparacaoLigada } from "../preparacao/index.ts";
import { saidaLigada } from "../saida/index.ts";
import { LAG } from "./metricas.ts";
import { TIPOS_DOS_REEMBOLSOS, efeitoDeReembolso } from "./reembolsos.ts";

const log = instalar(SERVICE);

async function contarPorLer(): Promise<number> {
  const bd = new Client({ connectionString: exigir(VARIAVEL_DA_OPERACAO), ...LIMITES_DO_CONSUMO, application_name: "com:reembolsos-operacao" });
  try {
    await bd.connect();
    return await porLer(bd, exigir(VARIAVEL_DO_CONSUMER));
  } finally {
    await bd.end().catch(() => {});
  }
}

async function principal(): Promise<void> {
  // KAM-197: o mesmo processo é o consumidor do PAY no modo `reembolsos`, com
  // a ligação do `kamba_pay`. A escolha e as guardas vivem no `./arranque.ts`.
  const qual = modo();
  const pagamentos = qual === "pagamentos";
  if (!consome(qual)) {
    // Não consome nem abre a fila. Conta de hora a hora o que espera por ele, e a base em baixo não o pára.
    log.info({ outcome: "reembolsos_desligados" });
    let esperam: number | null = null;
    const contar = async (): Promise<void> => {
      esperam = await contarPorLer().catch(() => (log.error({ outcome: "reembolsos_por_contar" }), null));
    };
    void contar();
    setInterval(() => void contar(), 60 * 60 * 1000).unref();
    const servidor = serve({ fetch: criarApp(() => esperam).fetch, port: porta() });
    log.info({ outcome: "service_started" });
    for (const sinal of ["SIGTERM", "SIGINT"] as const) process.once(sinal, () => servidor.close());
    return;
  }
  const consumer = exigir(VARIAVEL_DO_CONSUMER);
  const urlDaBase = exigir(VARIAVEL_DA_BASE_POR_MODO[qual]);
  const urlDaOperacao = exigir(VARIAVEL_DA_OPERACAO);
  const urlDaFila = exigir(VARIAVEL_DA_FILA);

  const operacao = new Client({ connectionString: urlDaOperacao, application_name: `com:${qual}-operacao` });
  await operacao.connect();
  try {
    await exigirOrdemNosPagamentos(operacao);
    if (pagamentos) {
      await exigirSubscricaoComOrdem(operacao, consumer, TIPOS_DO_CONSUMIDOR_DE_PAGAMENTOS);
    } else {
      await exigirSubscricaoActiva(operacao, consumer, TIPOS_DOS_REEMBOLSOS);
      // KAM-592: o que chegou com o interruptor desligado, também passadas as 24 h ou com a fila perdida.
      const filas = new FilasBullmq({ url: urlDaFila });
      try {
        const { repostos } = await reporDeQuemLiga({ bd: operacao, filas, consumer });
        if (repostos > 0) log.info({ outcome: "reembolsos_por_ler_repostos" });
      } finally {
        await filas.fechar();
      }
    }
  } finally {
    await operacao.end().catch(() => {});
  }

  const consumo = criarTrabalhadores({
    // Uma ligação por entrega, de um conjunto pequeno: ver o `conjuntoDoConsumo`.
    ligar: async () => {
      // O `application_name` é o `produtor` do que o efeito emite (KAM-282).
      const cliente = new Client({
        connectionString: urlDaBase,
        ...LIMITES_DO_CONSUMO,
        application_name: `com:${qual}`,
      });
      await cliente.connect();
      return cliente;
    },
    subscricao: { consumer, exigeOrdem: pagamentos },
    filas: filasDe(consumer),
    efeito: pagamentos
      ? efeitoDePagamento({
          consumer,
          observarLag: (segundos) => LAG.observar(segundos),
          preparar: preparacaoLigada(process.env),
          preparacaoFalhou: () => log.error({ outcome: "preparacao_por_comecar" }),
          acompanharEntrega: saidaLigada(process.env),
          acompanhamentoFalhou: () => log.error({ outcome: "entrega_por_acompanhar" }),
        })
      : efeitoDeReembolso(),
    // **Sem cliente no construtor**: a máquina recebe o `bd` da transacção do
    // consumo por argumento (ver o `estadoDe` de `estados.ts`). Uma máquina
    // ligada a outra sessão lia a `orders_mirror` sem o `app.tenant_id` e, sob
    // RLS `FORCE`, devolvia `null` sempre — isto é, adiava todos os eventos.
    maquina: new MaquinaNaBase(TABELA_DO_ESTADO),
    metricas: METRICAS,
    url: urlDaFila,
    // O `log` da biblioteca tem *allowlist* de campos (`docs/tecnica/08` §7.3):
    // `consumer`, `fila` e `event_id` **não** estão nela. Fica o desfecho, e o
    // detalhe vive na base (`events_consumed`, `events_dlq`).
    log: (dados) => log.info({ outcome: `consumo_${String(dados.desfecho)}` }),
  });
  log.info({ outcome: "service_started" });

  const paragem = new AbortController();
  for (const sinal of ["SIGTERM", "SIGINT"] as const) {
    process.on(sinal, () => paragem.abort());
  }
  const servidor = serve({ fetch: criarApp().fetch, port: porta() });

  await new Promise<void>((resolver) => {
    if (paragem.signal.aborted) return resolver();
    paragem.signal.addEventListener("abort", () => resolver(), { once: true });
  });
  // `fechar()` fecha os *workers* **e** as ligações à base.
  await consumo.fechar();
  servidor.close();
}

if (import.meta.main) {
  await principal().catch((erro: unknown) => {
    if (erro instanceof VariavelEmFaltaError) log.error({ outcome: "variavel_em_falta", error_code: erro.nome });
    throw erro;
  });
}
