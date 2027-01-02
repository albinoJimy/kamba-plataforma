/**
 * O plano com que uma loja nasce e o que ela paga (KAM-530, KAM-439), com os direitos de cada um.
 *
 * **É uma cópia do `registry/plans.yaml`**, que não vai na imagem do `onboarding-web` e que nenhum
 * código em TypeScript lê; o `tests/provisioning.planos.test.ts` confronta os dois. Os valores são os
 * de exemplo do ficheiro (`hipotese_nao_validada`), e mudam-se lá primeiro.
 */

/** O plano que a `platform.advance_case` escreve no `tenant.approved` (revisão `0058`). */
export const PLANO_INICIAL = "free";

export const DIREITOS_DO_PLANO: Readonly<Record<string, Readonly<Record<string, Readonly<Record<string, number>>>>>> = {
  free: {
    vendedor: {
      msgs_ai_mes: 1000,
      valor_max_pedido_minor: 5_000_000,
      manual_max_minor: 5_000_000,
      manual_dupla_acima_minor: 2_000_000,
      manual_daily_max_minor: 20_000_000,
      manual_max_por_contacto_24h: 2,
    },
  },
  // O plano pago (KAM-439). A função `platform.loja_mudar_plano` tem a mesma cópia.
  vendedor: {
    vendedor: {
      msgs_ai_mes: 1000,
      valor_max_pedido_minor: 50_000_000,
      manual_max_minor: 50_000_000,
      manual_dupla_acima_minor: 2_000_000,
      manual_daily_max_minor: 200_000_000,
      manual_max_por_contacto_24h: 2,
    },
  },
};

/** A fracção da mensalidade que vai para IA: a `FRACCAO_DO_ORCAMENTO` do `infra/llm/chaves.py` (*proposta*). */
export const FRACCAO_DO_ORCAMENTO = 0.15;

/** A variável com a mensalidade do plano, em USD. A mesma do `chaves.py`. */
export function variavelDaMensalidade(plano: string): string {
  return `KAMBA_LLM_MENSALIDADE_USD_${plano.toUpperCase()}`;
}

/**
 * O tecto mensal de IA da loja, em USD, ou `null` sem mensalidade positiva: um tecto inventado era um
 * custo que ninguém decidiu. **Vale também nos 30 dias grátis**, em que a loja não paga e o assistente gasta.
 */
export function orcamentoDoPlano(env: Readonly<Record<string, string | undefined>>, plano: string): number | null {
  const mensalidade = Number(env[variavelDaMensalidade(plano)]?.trim() || Number.NaN);
  if (!Number.isFinite(mensalidade) || mensalidade <= 0) return null;
  return Math.round(mensalidade * FRACCAO_DO_ORCAMENTO * 1e6) / 1e6;
}
