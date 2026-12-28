/**
 * As lojas que estão a acabar o tecto de gasto do modelo (KAM-571), no `onboarding-lote`.
 *
 * ```text
 * llm_orcamento_lojas{estado}   gauge   `perto`: gastou 80 % ou mais; `esgotado`: o proxy já recusa as chamadas
 * ```
 *
 * O gasto lê-se no LiteLLM, que é quem impõe o tecto, e não na `dat.llm_call_log`: somam coisas diferentes. A
 * métrica não leva a loja (`OBS-I`); quem é vai ao registo, uma vez por cada vez que muda de estado e outra
 * depois de um reinício deste processo. A chave do screening tem o alerta dela (`screening_gasto_alto`).
 *
 * Uma leitura que falha tira a série, e a regra `orcamento_do_modelo_por_medir` vê a falta.
 */

import type { Logger } from "@kamba/core-ts/logger";
import { ChaveDoLlmPeloProxy, type OrcamentoDeUmaLoja } from "@kamba/core-ts/offboarding";
import type { SecretProvider } from "@kamba/core-ts/secrets";

const VARIAVEL_DO_LLM = "KAMBA_LLM_PROXY_URL";

/** De quanto em quanto tempo se lê. O ciclo do tecto é de 30 dias. ***Proposta***. */
export const INTERVALO_DOS_ORCAMENTOS_MS = 300_000;

/** A fracção do tecto que avisa: o `LIMIAR_DE_ALERTA` do `infra/llm/chaves.py`. */
export const LIMIAR_DO_ORCAMENTO = 0.8;

/** Um proxy que não responde não segura a volta. ***Proposta***. */
const ESPERA_MS = 15_000;

export const ESTADOS_DO_ORCAMENTO = ["perto", "esgotado"] as const;
export type EstadoDoOrcamento = (typeof ESTADOS_DO_ORCAMENTO)[number];

export const METRICA_DOS_ORCAMENTOS = "llm_orcamento_lojas";

/** O que o gasto diz do tecto, ou `null` com folga. O proxy recusa quando o gasto chega ao tecto. */
export function estadoDoOrcamento(o: Pick<OrcamentoDeUmaLoja, "gasto" | "tecto">): EstadoDoOrcamento | null {
  if (o.gasto >= o.tecto) return "esgotado";
  return o.gasto >= o.tecto * LIMIAR_DO_ORCAMENTO ? "perto" : null;
}

export class OrcamentosDasLojas {
  #ditos: ReadonlyMap<string, EstadoDoOrcamento> = new Map();
  #valores: Readonly<Record<EstadoDoOrcamento, number>> | null = null;

  async ler(orcamentos: () => Promise<readonly OrcamentoDeUmaLoja[]>, log: Pick<Logger, "warn" | "error">): Promise<void> {
    let lidos: readonly OrcamentoDeUmaLoja[];
    try {
      lidos = await orcamentos();
    } catch (erro) {
      this.#valores = null;
      log.error({ outcome: "orcamentos_por_ler", error_code: erro instanceof Error ? erro.name : "leitura_falhou" });
      return;
    }
    const agora = new Map<string, EstadoDoOrcamento>();
    const valores = { perto: 0, esgotado: 0 };
    for (const o of lidos) {
      const estado = estadoDoOrcamento(o);
      if (estado === null) continue;
      valores[estado] += 1;
      agora.set(o.tenantId, estado);
      if (this.#ditos.get(o.tenantId) !== estado) log.warn({ tenant_id: o.tenantId, outcome: `orcamento_do_modelo_${estado}` });
    }
    this.#ditos = agora;
    this.#valores = valores;
  }

  exposicao(): string {
    const nome = METRICA_DOS_ORCAMENTOS;
    const v = this.#valores;
    const cabeca = `# HELP ${nome} Lojas que gastaram 80 por cento ou mais do tecto do modelo, por estado.\n# TYPE ${nome} gauge\n`;
    return v === null ? cabeca : cabeca + ESTADOS_DO_ORCAMENTO.map((e) => `${nome}{estado="${e}"} ${v[e]}\n`).join("");
  }
}

/** A do processo, como as `RETIDOS`. */
export const ORCAMENTOS = new OrcamentosDasLojas();

/** Quem lê os orçamentos. A chave mestra lê-se a cada volta: uma rotação não pede reinício. */
export function leitorDosOrcamentos(o: {
  readonly cofre: SecretProvider;
  readonly env: Readonly<Record<string, string | undefined>>;
  readonly buscar?: typeof fetch;
}): () => Promise<readonly OrcamentoDeUmaLoja[]> {
  const buscar = o.buscar ?? fetch;
  return async () => {
    const base = o.env[VARIAVEL_DO_LLM]?.trim() ?? "";
    if (base === "") throw new Error(`${VARIAVEL_DO_LLM} em falta`);
    const proxy = new ChaveDoLlmPeloProxy({
      base,
      chaveMestra: await o.cofre.get("litellm_master_key"),
      buscar: (url, init) => buscar(url, { ...init, signal: AbortSignal.timeout(ESPERA_MS) }),
    });
    return proxy.orcamentosDasLojas();
  };
}
