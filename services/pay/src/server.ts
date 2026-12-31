/**
 * Arranque do serviço de pagamentos (KAM-278). Só corre em `staging` com as
 * *flags* ligadas (ADR-L013, linha (m)); noutro ambiente serve só a sonda e
 * guarda os *callbacks* sem os verificar.
 *
 * ## Cinco peças num processo
 *
 * ```text
 * HTTP           /healthz e o callback (§5.1), pela borda de staging
 * consumidor     order.created -> a referência (decisão 1A do KAM-277);
 *                order.cancelled e order.expired -> cancela a referência
 *                ainda pagável (KAM-297)
 * reconciliação  a fila do facilitador, de 5 em 5 min (§8)
 * expiração      as cobranças vencidas, de minuto a minuto (KAM-289)
 * mensalidade    o que as lojas pagam à KAMBÁ, com a ligação dela (KAM-534)
 * ```
 *
 * Num processo, e não em três, porque a primeira onda tem uma loja.
 *
 * ## Duas ligações, dois papéis (KAM-288)
 *
 * `KAMBA_PAY_DB_URL` é o `kamba_pay_encomendas` (cobrar, ler, a porta do
 * *ledger*, as lojas a reconciliar; revisão `0097`, decisão 1A do fundador), que
 * substituiu o `kamba_app` da decisão 4A do KAM-277, e `KAMBA_PAY_HOOKS_DB_URL`
 * é o `kamba_pay_hooks` (o *inbox* e o *token*). O
 * `application_name` é o `produtor` do envelope (KAM-282): o
 * `payment.reference_issued` e o `payment.confirmed` saem com `pay`.
 *
 * ## Sem a suite de conformidade, o adaptador não activa
 *
 * O `registo.activar` recusa-o (§3.5), e este processo **segue** sem ele: a
 * sonda responde, os *callbacks* gravam-se (em `erro`, sem adaptador) e nada se
 * cobra. É *fail-closed* sem derrubar a borda.
 */

import { createHash } from "node:crypto";

import { serve } from "@hono/node-server";
import { Pool, Client } from "pg";
import { LIMITES_DE_UM_PEDIDO, LIMITES_DO_CONSUMO, vigiarConjunto } from "@kamba/core-ts";
import { METRICAS, filasDe } from "@kamba/core-ts/eventos";
import { criarTrabalhadores } from "@kamba/core-ts/eventos/trabalhador_bullmq";
import { instalar } from "@kamba/core-ts/logger";
import * as pagamentos from "@kamba/core-ts/pagamentos";
import { EnvSecretProvider, Secrets } from "@kamba/core-ts/secrets";
import { comTenant } from "@kamba/core-ts/tenant_guard";

import { criarApp } from "./app.ts";
import { ConfiguracaoRecusada, VARIAVEIS, lerConfiguracao, type Configuracao } from "./config.ts";
import { criarEfeito, criarNaDlq } from "./consumo.ts";
import { type DependenciasDaEmissao, type TransaccaoDeTenant } from "./emissao.ts";
import { agendarExpiracao, agendarVoltas, expirarManuais, voltarSemResposta } from "./expiracao.ts";
import { ligarMensalidade } from "./mensalidade.ts";
import { SERVICE } from "./meta.ts";
import { METRICAS_DO_PAY } from "./metricas.ts";
import { SQL_LOJAS_A_RECONCILIAR, reconciliadorNaBase, reconciliarLimpa } from "./reconciliacao.ts";
import { adaptadorDoHook, encaminhador, type Lidos } from "./recepcao.ts";
import { SQL_SEGREDOS_DA_CONTA } from "./sql.ts";
import type { Sql } from "./worker.ts";

const { proxypay } = pagamentos;

/** O consumidor do `order.created`, do `order.cancelled` e do `order.expired` em `evt_subscricoes`. */
export const CONSUMIDOR = "pay";

/** Prazo de cada pedido ao facilitador, em ms. *Proposta*, como o do `http.ts`. */
const PRAZO_DO_FACILITADOR_MS = 10_000;

const log = instalar(SERVICE);

let configuracao: Configuracao;
try {
  configuracao = lerConfiguracao(process.env);
} catch (erro) {
  const recusa = erro instanceof ConfiguracaoRecusada ? "configuracao_recusada" : "configuracao_ilegivel";
  log.excepcao(erro, erro instanceof pagamentos.ArranqueRecusado ? erro.codigo.toLowerCase() : recusa);
  process.exit(2);
}

/** Quantas ligações cada um dos dois conjuntos abre: a omissão do `pg`, escrita. Ver `infra/ligacoes.yaml`. */
const LIGACOES = 10;
const poolDaApp = new Pool({
  connectionString: process.env[VARIAVEIS.base],
  max: LIGACOES,
  ...LIMITES_DE_UM_PEDIDO,
  application_name: "pay",
});
const poolDosHooks = new Pool({
  connectionString: process.env[VARIAVEIS.baseDosHooks],
  max: LIGACOES,
  ...LIMITES_DE_UM_PEDIDO,
  application_name: "pay:hooks",
});
// Uma ligacao que cai, parada ou emprestada, nao derruba o processo (KAM-322).
vigiarConjunto(poolDaApp, "ligacao_da_app_caiu", log);
vigiarConjunto(poolDosHooks, "ligacao_dos_hooks_caiu", log);

const transaccao: TransaccaoDeTenant = async (tenantId, trabalho) => {
  const cliente = await poolDaApp.connect();
  try {
    return await comTenant(cliente, tenantId, () => trabalho(cliente as unknown as Sql));
  } finally {
    cliente.release();
  }
};

const segredos = await Secrets.arrancar({
  servico: SERVICE,
  provider: new EnvSecretProvider({ ambiente: configuracao.ambiente }),
  obrigatorios: [],
  aviso: () => log.warn({ outcome: "cofre_indisponivel_no_arranque" }),
});

const alertar = METRICAS_DO_PAY.contarRecusas((alerta, detalhe) => {
  log.warn({ outcome: alerta, ...detalhe });
});

const inbox: pagamentos.Inbox = {
  async inserir(e) {
    const { rows } = await poolDosHooks.query(pagamentos.SQL_INBOX_INSERT, [
      e.accountId,
      Buffer.from(e.corpo),
      Buffer.from(e.corpoHash),
      JSON.stringify(e.cabecalhos),
      e.sourceIp ?? null,
      e.estado,
    ]);
    return BigInt(String(rows[0]?.id));
  },
  async marcar(recibo, estado, campos) {
    await poolDosHooks.query(pagamentos.SQL_INBOX_MARK, [
      recibo.toString(),
      estado,
      campos?.authnOk ?? null,
      campos?.erro ?? null,
    ]);
  },
};

/** O RPS, só com a *flag* ligada e a suite verde. `null` noutro caso. */
function activarRps(c: Configuracao): pagamentos.proxypay.ProxyPayRps | null {
  if (!c.proxypayEnabled || c.baseDoFacilitador === null) return null;
  const rps = new proxypay.ProxyPayRps({
    base: c.baseDoFacilitador,
    transporte: proxypay.transporteFetch(PRAZO_DO_FACILITADOR_MS),
    // Não usadas pela verificação nem pela fila: a emissão cria o seu por encomenda.
    contas: { conta: async () => undefined },
    chaves: (ref) => segredos.get(ref), // kamba:secrets-inventory dinamico a referencia e a credenciais_ref da conta, lida da base
    referencias: new proxypay.ReferenciasEmMemoria(),
  });
  const registo = new pagamentos.RegistoDeProviders({ green: (id) => c.conformidade.includes(id) });
  try {
    proxypay.activarProxyPay(registo, { proxypayEnabled: true, proxypayOpgEnabled: false }, { rps });
  } catch (erro) {
    log.excepcao(erro, "proxypay_por_activar");
    return null;
  }
  return rps;
}

const rps = activarRps(configuracao);
const lidos: Lidos = new WeakMap();

const hooks: pagamentos.DependenciasDoHook = {
  inbox,
  async resolverToken(token) {
    const { rows } = await poolDosHooks.query(pagamentos.SQL_RESOLVE_WEBHOOK_TOKEN, [token]);
    const l = rows[0];
    if (l === undefined) return null;
    return {
      accountId: String(l.account_id),
      tenantId: l.tenant_id === null ? null : String(l.tenant_id),
      provider: String(l.provider),
      entidade: l.entidade === null ? null : String(l.entidade),
      posId: l.pos_id === null ? null : String(l.pos_id),
      estado: String(l.estado),
    };
  },
  adaptador: (provider) =>
    rps !== null && provider === proxypay.ID_PROXYPAY_RPS
      ? adaptadorDoHook(
          rps,
          async (conta) => {
            if (conta.tenantId === null) throw new Error("conta sem loja");
            const ref = await transaccao(conta.tenantId, async (bd) =>
              (await bd.query(SQL_SEGREDOS_DA_CONTA, [conta.accountId])).rows[0]?.credenciais_ref,
            );
            if (typeof ref !== "string") throw new Error("conta sem credenciais_ref");
            return { accountId: conta.accountId, credenciaisRef: ref };
          },
          lidos,
          alertar,
        )
      : null,
  encaminhar: encaminhador({
    transaccao,
    inbox,
    lidos,
    alertar,
    aoTratarAviso: (accountId, id) => METRICAS_DO_PAY.avisoTratado(accountId, id),
    aoTerminar: (_recibo, r) =>
      r instanceof Error ? log.excepcao(r, "callback_por_escrever") : log.info({ outcome: `callback_${r.veredicto.tipo}` }),
  }),
  alertar,
  sha256: (corpo) => new Uint8Array(createHash("sha256").update(corpo).digest()),
};

/** O adaptador de uma conta, para a emissão e para o cancelamento. */
const adaptadorDaConta: DependenciasDaEmissao["adaptador"] = (conta, referencias) =>
  new proxypay.ProxyPayRps({
    base: configuracao.baseDoFacilitador ?? "",
    transporte: proxypay.transporteFetch(PRAZO_DO_FACILITADOR_MS),
    contas: { conta: async (id) => (id === conta.segredos.accountId ? conta : undefined) },
    chaves: (ref) => segredos.get(ref), // kamba:secrets-inventory dinamico a referencia e a credenciais_ref da conta, lida da base
    referencias,
  });

/** As lojas de cada volta, pela porta da base: só o tenant (decisão 2A do KAM-288). */
async function lojasAReconciliar(provider: string = proxypay.ID_PROXYPAY_RPS): Promise<readonly string[]> {
  const { rows } = await poolDaApp.query(SQL_LOJAS_A_RECONCILIAR, [provider]);
  return rows.map((linha) => String(linha.tenant_id));
}

// Um só reconciliador para a volta de 5 min, para a expiração e para a mudança de meio: é
// ele que não deixa correr duas voltas sobre a mesma conta ao mesmo tempo, neste processo.
const reconciliador =
  rps === null ? null : reconciliadorNaBase({ lojas: () => lojasAReconciliar(), transaccao, fila: rps, alertar, metricas: METRICAS_DO_PAY });

const dependenciasDoConsumo = {
  activo: rps !== null,
  reconciliar: reconciliarLimpa(reconciliador),
  emissao: { transaccao, adaptador: adaptadorDaConta },
  relatar: (outcome: string) => log.info({ outcome }),
  alertar: (alerta: string) => alertar(alerta, {}),
};
const efeito = criarEfeito(dependenciasDoConsumo);

// Sem o RPS o consumo corre na mesma: a conta manual (KAM-318) emite sem ele,
// e o efeito devolve à fila só o que chamaria o facilitador.
const consumo =
  process.env[VARIAVEIS.fila] === undefined
    ? null
    : criarTrabalhadores({
        ligar: async () => {
          const cliente = new Client({
            connectionString: process.env[VARIAVEIS.base],
            ...LIMITES_DO_CONSUMO,
            application_name: "pay",
          });
          await cliente.connect();
          return cliente;
        },
        subscricao: { consumer: CONSUMIDOR, exigeOrdem: false },
        filas: filasDe(CONSUMIDOR),
        efeito,
        naDlq: criarNaDlq(dependenciasDoConsumo),
        metricas: METRICAS,
        url: process.env[VARIAVEIS.fila] ?? "",
        log: (dados) => log.info({ outcome: `consumo_${String(dados.desfecho)}` }),
      });

const pararReconciliacao =
  reconciliador === null ? () => undefined : reconciliador.agendar((erro) => log.excepcao(erro, "reconciliacao_falhou"));
const pararExpiracao =
  reconciliador === null
    ? () => undefined
    : agendarExpiracao({ lojas: () => lojasAReconciliar(), transaccao, reconciliador, alertar }, (erro) =>
        log.excepcao(erro, "expiracao_falhou"),
      );

// KAM-401: a conta manual não tem facilitador a que perguntar, e não espera pelo RPS.
const daContaManual = { lojas: () => lojasAReconciliar(pagamentos.PROVIDER_MANUAL), transaccao, alertar };
const pararManuais = configuracao.numerario
  ? agendarVoltas(
      async () => {
        if (configuracao.incompletos) await voltarSemResposta(daContaManual);
        await expirarManuais(daContaManual);
      },
      (erro) => log.excepcao(erro, "expiracao_manual_falhou"),
    )
  : () => undefined;

// KAM-534: os meses das lojas, com a ligação do `kamba_pay`.
const pararMensalidade =
  configuracao.baseDaMensalidade === null ? async () => undefined : ligarMensalidade(configuracao.baseDaMensalidade, log);

const servidor = serve({ fetch: criarApp(hooks, log).fetch, port: configuracao.porta, hostname: process.env.HOST ?? "127.0.0.1" });
log.info({ outcome: rps === null ? "service_started_sem_adaptador" : "service_started" });

for (const sinal of ["SIGTERM", "SIGINT"] as const) {
  process.on(sinal, () => {
    pararReconciliacao();
    pararExpiracao();
    pararManuais();
    void Promise.allSettled([consumo?.fechar(), pararMensalidade()]).finally(() => {
      servidor.close();
      void Promise.allSettled([poolDaApp.end(), poolDosHooks.end()]);
    });
  });
}
