/**
 * As lojas que estão a acabar o tecto de gasto do modelo (KAM-571), no `onboarding-lote`.
 *
 * ```text
 * llm_orcamento_lojas{estado}   gauge   `perto`: gastou 80 % ou mais; `esgotado`: os clientes já só lêem menus
 * ```
 *
 * O gasto lê-se no LiteLLM, que é quem impõe o tecto, e não na `dat.llm_call_log`: somam coisas diferentes. A
 * métrica não leva a loja (`OBS-I`); quem é vai ao registo quando muda de estado, e depois uma vez por dia
 * enquanto lá estiver: o alerta dura semanas, e o registo roda. A chave do screening tem o alerta dela (`screening_gasto_alto`).
 *
 * Uma leitura que falha tira a série, e a regra `orcamento_do_modelo_por_medir` vê a falta.
 */

import type { Logger } from "@kamba/core-ts/logger";
import { ChaveDoLlmPeloProxy, LiteLlmRecusouError, type OrcamentoDeUmaLoja } from "@kamba/core-ts/offboarding";
import type { SecretProvider } from "@kamba/core-ts/secrets";

const VARIAVEL_DO_LLM = "KAMBA_LLM_PROXY_URL";

/** De quanto em quanto tempo se lê. O proxy recomeça o gasto no dia 1 de cada mês. ***Proposta***. */
export const INTERVALO_DOS_ORCAMENTOS_MS = 300_000;

/** A fracção do tecto que avisa: o `LIMIAR_DE_ALERTA` do `infra/llm/chaves.py`. */
export const LIMIAR_DO_ORCAMENTO = 0.8;

/**
 * Quando a conversa pára de chamar o modelo: a `PARTE_DA_CONVERSA` do `llm/tecto.py` do AGR, e porquê (KAM-626). O que
 * sobra é só para reconhecer quem pode estar em perigo, e o aviso sai enquanto ainda sobra.
 */
export const LIMIAR_DO_ESGOTADO = 0.95;

/** Um proxy que não responde não segura a volta. ***Proposta***. */
const ESPERA_MS = 15_000;

export const ESTADOS_DO_ORCAMENTO = ["perto", "esgotado"] as const;
export type EstadoDoOrcamento = (typeof ESTADOS_DO_ORCAMENTO)[number];

export const METRICA_DOS_ORCAMENTOS = "llm_orcamento_lojas";

/** O que o gasto diz do tecto, ou `null` com folga. */
export function estadoDoOrcamento(o: Pick<OrcamentoDeUmaLoja, "gasto" | "tecto">): EstadoDoOrcamento | null {
  if (o.gasto >= o.tecto * LIMIAR_DO_ESGOTADO) return "esgotado";
  return o.gasto >= o.tecto * LIMIAR_DO_ORCAMENTO ? "perto" : null;
}

/** O estado HTTP separa a chave mestra errada (401) de uma chave de loja que não se lê (200). */
function codigoDoErro(erro: unknown): string {
  if (erro instanceof LiteLlmRecusouError) return `litellm_${erro.estado}`;
  return erro instanceof Error ? erro.name : "leitura_falhou";
}

export class OrcamentosDasLojas {
  #ditos: ReadonlyMap<string, string> = new Map();
  #valores: Readonly<Record<EstadoDoOrcamento, number>> | null = null;

  async ler(
    orcamentos: () => Promise<readonly OrcamentoDeUmaLoja[]>,
    log: Pick<Logger, "warn" | "error">,
    agora: Date = new Date(),
  ): Promise<void> {
    let lidos: readonly OrcamentoDeUmaLoja[];
    try {
      lidos = await orcamentos();
    } catch (erro) {
      this.#valores = null;
      log.error({ outcome: "orcamentos_por_ler", error_code: codigoDoErro(erro) });
      return;
    }
    const dia = agora.toISOString().slice(0, 10);
    const ditos = new Map<string, string>();
    const valores = { perto: 0, esgotado: 0 };
    for (const o of lidos) {
      const estado = estadoDoOrcamento(o);
      if (estado === null) continue;
      valores[estado] += 1;
      const dito = `${estado} ${dia}`;
      ditos.set(o.tenantId, dito);
      if (this.#ditos.get(o.tenantId) !== dito) log.warn({ tenant_id: o.tenantId, outcome: `orcamento_do_modelo_${estado}` });
    }
    this.#ditos = ditos;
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

/** Quem lê os orçamentos. */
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
