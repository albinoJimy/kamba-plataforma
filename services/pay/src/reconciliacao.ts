/**
 * A reconciliação do ProxyPay ligada à base (KAM-278).
 *
 * O `reconcile.ts` do KAM-056 é a volta; aqui estão as portas dela sobre a
 * `payment_accounts` e o *worker*. É a rede de segurança dos casos de reinício do
 * KAM-277: um *callback* que se perdeu, ou que chegou e não se escreveu, está na
 * fila do facilitador até a volta o pôr no *ledger*.
 *
 * ## As lojas vêm de uma porta da base, e o estado vem da conta
 *
 * O papel do serviço (`kamba_pay_encomendas`, KAM-288) não vê contas de outros
 * tenants (RLS). As lojas a percorrer dá-as a `pay_lojas_a_reconciliar`
 * (decisão 2A do fundador, revisão `0097`), que devolve **só** o tenant; cada
 * conta lê-se depois com o contexto da loja, como sempre. O **estado** de cada
 * conta lê-se da base, e é o `Reconciliador` que decide com ele: o defeito do
 * `"activa"` era exactamente uma palavra que não existe no domínio da `0027`.
 */

import * as pagamentos from "@kamba/core-ts/pagamentos";

import type { TransaccaoDeTenant } from "./emissao.ts";
import type { MetricasDoPay } from "./metricas.ts";
import {
  ALERTA_FILA_ILEGIVEL,
  ALERTA_ORFAO,
  ALERTA_PAGO_DEPOIS_DE_ANULADA,
  type Alertar,
  pagouUmaAnulada,
  processarComRepeticao,
} from "./recepcao.ts";
import { SQL_COBRANCA_POR_REFERENCIA } from "./sql.ts";

const { proxypay } = pagamentos;

/**
 * Todas as contas do facilitador de uma loja, **em qualquer estado**: quem filtra
 * é o `Reconciliador`, com o estado que a base diz.
 */
export const SQL_CONTAS_DO_FACILITADOR = `
  SELECT id, credenciais_ref, entidade, pos_id, estado
    FROM platform.payment_accounts
   WHERE tenant_id = $1 AND provider = $2
`;

/**
 * As lojas com conta deste facilitador num estado que se reconcilia: só o tenant,
 * pela porta `SECURITY DEFINER` da `0097`. **Os estados são da função**: com eles
 * livres, o papel listava as lojas com conta em qualquer estado (achado da revisão
 * do KAM-288). Desde a `0098` (KAM-298) são os dois que cobram e o `suspenso`,
 * para que a expiração chegue à loja cuja única conta está suspensa; a volta de
 * 5 min continua a saltar essa conta, pelo estado que o `conhecerLoja` lê.
 */
export const SQL_LOJAS_A_RECONCILIAR = `
  SELECT tenant_id FROM platform.pay_lojas_a_reconciliar($1) AS lojas(tenant_id)
`;

type ContaConhecida = {
  readonly tenantId: string;
  readonly entidade: string | null;
  readonly posId: string | null;
};

export type DependenciasDaReconciliacaoNaBase = {
  /** As lojas desta volta: a `SQL_LOJAS_A_RECONCILIAR`, lida a cada volta. */
  readonly lojas: () => Promise<readonly string[]>;
  readonly transaccao: TransaccaoDeTenant;
  readonly fila: pagamentos.proxypay.FilaRps;
  readonly alertar: Alertar;
  /** Os contadores do KAM-463. */
  readonly metricas?: Pick<MetricasDoPay, "voltaFalhada" | "encontrado">;
  readonly agora?: () => number;
};

/**
 * O registo de cada conta cuja volta falhou: `pay_reconciliacao_<motivo>`. Leva o
 * `tenant_id`, que o *logger* aceita; o `account_id` ele deita fora.
 */
export const ALERTA_DA_VOLTA = "pay_reconciliacao";

/**
 * O `Reconciliador` com as portas sobre a base, e a forma de conhecer as contas
 * de uma loja fora de uma volta.
 *
 * O `conhecerLoja` existe por causa da expiração (KAM-289): o `antesDeExpirar`
 * pede uma volta fresca de **uma** conta (`conta(acct, true)`), sem passar pelo
 * `volta()` que enche o mapa das contas — e sem o mapa, o G3 e o *worker* não
 * sabem de que loja a conta é. Lê **todas** as contas da loja, em qualquer
 * estado: uma conta `suspenso`, que a volta de 5 min salta, também se
 * reconcilia antes de expirar (4A).
 */
export type ReconciliadorNaBase = pagamentos.proxypay.Reconciliador & {
  conhecerLoja(tenantId: string): Promise<readonly pagamentos.proxypay.ContaParaReconciliar[]>;
};

/** O `Reconciliador` com as portas sobre a base. */
export function reconciliadorNaBase(deps: DependenciasDaReconciliacaoNaBase): ReconciliadorNaBase {
  const conhecidas = new Map<string, ContaConhecida>();
  const daConta = (accountId: string): ContaConhecida => {
    const conta = conhecidas.get(accountId);
    if (conta === undefined) throw new Error("conta fora da lista desta volta");
    return conta;
  };
  const conhecerLoja = async (tenantId: string): Promise<readonly pagamentos.proxypay.ContaParaReconciliar[]> => {
    const linhas = await deps.transaccao(tenantId, async (bd) =>
      (await bd.query(SQL_CONTAS_DO_FACILITADOR, [tenantId, proxypay.ID_PROXYPAY_RPS])).rows,
    );
    const todas: pagamentos.proxypay.ContaParaReconciliar[] = [];
    for (const linha of linhas) {
      const accountId = String(linha.id);
      conhecidas.set(accountId, {
        tenantId,
        entidade: linha.entidade === null ? null : String(linha.entidade),
        posId: linha.pos_id === null ? null : String(linha.pos_id),
      });
      todas.push({
        segredos: { accountId, credenciaisRef: String(linha.credenciais_ref) },
        estado: String(linha.estado),
      });
    }
    return todas;
  };
  const contas = async (): Promise<readonly pagamentos.proxypay.ContaParaReconciliar[]> => {
    const todas: pagamentos.proxypay.ContaParaReconciliar[] = [];
    for (const tenantId of await deps.lojas()) todas.push(...(await conhecerLoja(tenantId)));
    return todas;
  };
  const reconciliador = new proxypay.Reconciliador(
    {
      fila: deps.fila,
      cobrancaNossa: async (accountId, referencia) => {
        const { tenantId } = daConta(accountId);
        const linha = await deps.transaccao(tenantId, async (bd) =>
          (await bd.query(SQL_COBRANCA_POR_REFERENCIA, [accountId, referencia])).rows[0],
        );
        return linha === undefined ? undefined : { chargeId: String(linha.id) };
      },
      processar: async (acct, evento, pagamento) => {
        const conta = daConta(acct.accountId);
        const r = await processarComRepeticao(
          deps.transaccao,
          conta.tenantId,
          { accountId: acct.accountId, provider: proxypay.ID_PROXYPAY_RPS, entidade: conta.entidade, posId: conta.posId },
          evento,
          pagamento,
        );
        if (pagouUmaAnulada(r)) deps.alertar(ALERTA_PAGO_DEPOIS_DE_ANULADA, { account_id: acct.accountId });
        // Escreveu: o aviso ainda não o tinha posto no *ledger*.
        if (r.escritos.length > 0) deps.metricas?.encontrado(acct.accountId, evento.providerEventId);
      },
      alertarOrfao: async (accountId) => {
        deps.alertar(ALERTA_ORFAO, { account_id: accountId });
      },
      alertarIlegivel: async (accountId, chave, motivo) => {
        deps.alertar(ALERTA_FILA_ILEGIVEL, { account_id: accountId, chave, motivo });
      },
      aoTerminarVolta: (volta) => {
        const falhadas: [string, string][] = [];
        for (const accountId of volta?.falhas.keys() ?? []) falhadas.push([accountId, "conta_por_ler"]);
        for (const [accountId, resultado] of volta?.resultados ?? []) {
          const motivo = proxypay.motivoPorLimpar(resultado);
          if (motivo !== null) falhadas.push([accountId, motivo]);
        }
        if (volta === undefined || falhadas.length > 0) deps.metricas?.voltaFalhada();
        for (const [accountId, motivo] of falhadas) {
          deps.alertar(`${ALERTA_DA_VOLTA}_${motivo}`, { tenant_id: conhecidas.get(accountId)?.tenantId });
        }
      },
      ...(deps.agora === undefined ? {} : { agora: deps.agora }),
    },
    contas,
  );
  return Object.assign(reconciliador, { conhecerLoja });
}

/**
 * Uma volta fresca e **limpa** da fila de uma conta, para quem vai anular uma referência
 * (KAM-400). A mesma regra da expiração: uma volta suja levanta (`ExpiracaoAdiada`), e
 * sem o facilitador activo não há como saber se o cliente já pagou.
 */
export function reconciliarLimpa(
  reconciliador: ReconciliadorNaBase | null,
): (tenantId: string, accountId: string) => Promise<void> {
  return async (tenantId, accountId) => {
    if (reconciliador === null) throw new Error("o adaptador nao esta activo: o evento volta a fila");
    const contas = await reconciliador.conhecerLoja(tenantId);
    const conta = contas.find((c) => c.segredos.accountId === accountId);
    if (conta === undefined) throw new Error("a conta da cobranca nao e da loja");
    await proxypay.antesDeExpirar(reconciliador, conta.segredos, async () => false);
  };
}
