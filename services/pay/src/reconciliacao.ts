/**
 * A reconciliação do ProxyPay ligada à base (KAM-278).
 *
 * O `reconcile.ts` do KAM-056 é a volta; aqui estão as portas dela sobre a
 * `payment_accounts` e o *worker*. É a rede de segurança dos casos de reinício do
 * KAM-277: um *callback* que se perdeu, ou que chegou e não se escreveu, está na
 * fila do facilitador até a volta o pôr no *ledger*.
 *
 * ## As contas vêm da configuração, e o estado vem da base
 *
 * `kamba_app` não vê contas de outros tenants (RLS), e a decisão 4A do KAM-277
 * diz que em `staging` a lista de lojas vem da configuração (com muitas, pede o
 * papel de lote: KAM-288). Mas o **estado** de cada conta lê-se da base, e é o
 * `Reconciliador` que decide com ele: o defeito do `"activa"` era exactamente
 * uma palavra que não existe no domínio da `0027`.
 */

import * as pagamentos from "@kamba/core-ts/pagamentos";

import type { TransaccaoDeTenant } from "./emissao.ts";
import { ALERTA_FILA_ILEGIVEL, ALERTA_ORFAO, type Alertar, processarComRepeticao } from "./recepcao.ts";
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

type ContaConhecida = {
  readonly tenantId: string;
  readonly entidade: string | null;
  readonly posId: string | null;
};

export type DependenciasDaReconciliacaoNaBase = {
  readonly tenants: readonly string[];
  readonly transaccao: TransaccaoDeTenant;
  readonly fila: pagamentos.proxypay.FilaRps;
  readonly alertar: Alertar;
  readonly agora?: () => number;
};

/** O `Reconciliador` com as portas sobre a base. */
export function reconciliadorNaBase(deps: DependenciasDaReconciliacaoNaBase): pagamentos.proxypay.Reconciliador {
  const conhecidas = new Map<string, ContaConhecida>();
  const daConta = (accountId: string): ContaConhecida => {
    const conta = conhecidas.get(accountId);
    if (conta === undefined) throw new Error("conta fora da lista desta volta");
    return conta;
  };
  const contas = async (): Promise<readonly pagamentos.proxypay.ContaParaReconciliar[]> => {
    const todas: pagamentos.proxypay.ContaParaReconciliar[] = [];
    for (const tenantId of deps.tenants) {
      const linhas = await deps.transaccao(tenantId, async (bd) =>
        (await bd.query(SQL_CONTAS_DO_FACILITADOR, [tenantId, proxypay.ID_PROXYPAY_RPS])).rows,
      );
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
    }
    return todas;
  };
  return new proxypay.Reconciliador(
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
        await processarComRepeticao(
          deps.transaccao,
          conta.tenantId,
          { accountId: acct.accountId, provider: proxypay.ID_PROXYPAY_RPS, entidade: conta.entidade, posId: conta.posId },
          evento,
          pagamento,
        );
      },
      alertarOrfao: async (accountId) => {
        deps.alertar(ALERTA_ORFAO, { account_id: accountId });
      },
      alertarIlegivel: async (accountId, chave, motivo) => {
        deps.alertar(ALERTA_FILA_ILEGIVEL, { account_id: accountId, chave, motivo });
      },
      ...(deps.agora === undefined ? {} : { agora: deps.agora }),
    },
    contas,
  );
}
