/**
 * A criação de lojas neste processo (KAM-530): do ambiente às portas do `CicloDoProvisionamento`, e o que
 * ele conta para o alerta.
 *
 * **A falta diz-se pelo nome, uma vez, no arranque**: o ambiente e o cofre deste processo lêem-se uma só
 * vez, e uma loja não se começa sem tudo o que os quatro passos pedem. Assim uma falta não gasta tentativas
 * nem deixa uma chave de LLM criada à espera de um atendimento que não se podia ligar.
 */

import { randomBytes } from "node:crypto";

import { ArquivoDoChatwoot, ProvisionadorDoChatwoot, nomeDaConta } from "@kamba/core-ts/hnd";
import type { Logger } from "@kamba/core-ts/logger";
import { ChaveDoLlmPeloProxy } from "@kamba/core-ts/offboarding";
import {
  MOTIVOS_DE_PARAGEM,
  PLANO_INICIAL,
  orcamentoDoPlano,
  segredosDasLojas,
  variavelDaMensalidade,
  type FontesDosOrfaos,
  type PortasDoProvisionamento,
  type ResultadoDoProvisionamento,
} from "@kamba/core-ts/provisioning";
import {
  FAMILIAS_DO_ATENDIMENTO,
  REF_DA_ESCRITA_DAS_CHAVES,
  REF_DA_ESCRITA_DO_ATENDIMENTO,
  SecretAusenteError,
  cofreDeEscritaDasChavesDoLlm,
  type CofreDeUmProjecto,
  type SecretProvider,
} from "@kamba/core-ts/secrets";

type Env = Readonly<Record<string, string | undefined>>;

/** A *flag*. Só «ligado» liga: a falta e qualquer outro valor deixam-na desligada. */
export const VARIAVEL_DO_PROVISIONAMENTO = "KAMBA_PROVISIONAMENTO";

const VARIAVEL_DO_LLM = "KAMBA_LLM_PROXY_URL";
const VARIAVEL_DO_CHATWOOT = "KAMBA_CHATWOOT_URL";
const VARIAVEL_DO_CALLBACK = "KAMBA_HND_CALLBACK_URL";

/** O tempo de um pedido ao LiteLLM: sem ele, um proxy que não responde segurava a volta. *Proposta*. */
const ESPERA_DO_LLM_MS = 15_000;

/** O que liga e o que desfaz uma conta do Chatwoot, com o *token* da Platform API lido. */
export function provisionadorDoTenant(o: { base: string; tokenDaPlataforma: string; callback: string; tenantId: string }) {
  return new ProvisionadorDoChatwoot({
    base: o.base,
    tokenDaPlataforma: o.tokenDaPlataforma,
    urlDeSaida: `${o.callback.replace(/\/+$/, "")}/hnd/callback/${o.tenantId}`,
    // Só para o Chatwoot aceitar o utilizador (maiúscula e dígito): entra-se sempre pelo token.
    palavraPasseDoUtilizador: async () => `Aa1-${randomBytes(24).toString("base64url")}`,
  });
}

/** O valor da variável. Vazia ou em falta, junta o nome às faltas. */
function exigida(env: Env, nome: string, faltas: string[]): string {
  const valor = env[nome]?.trim() ?? "";
  if (valor === "") faltas.push(nome);
  return valor;
}

/** O que a criação de lojas usa lá fora, e o que a comparação nocturna lá lê (KAM-537). */
export type PortasDaCriacao = PortasDoProvisionamento & { readonly fontesDosOrfaos: FontesDosOrfaos };

/** As portas, ou o motivo de não as haver. As faltas vão ao registo pelo nome da variável ou do segredo. */
export async function portasDoProvisionamento(o: {
  readonly base: SecretProvider;
  readonly env: Env;
  /** O cofre de escrita dos segredos do atendimento (KAM-448), que o processo já montou. */
  readonly atendimento: CofreDeUmProjecto | null;
  readonly log: Pick<Logger, "info" | "warn">;
}): Promise<PortasDaCriacao | "sem_configuracao" | "desligado"> {
  if (o.env[VARIAVEL_DO_PROVISIONAMENTO]?.trim() !== "ligado") {
    o.log.info({ outcome: "provisionamento_desligado" });
    return "desligado";
  }
  const faltas: string[] = [];
  const segredo = async (ref: "litellm_master_key" | "chatwoot_platform_token"): Promise<string> => {
    try {
      return await o.base.get(ref); // kamba:secrets-inventory dinamico as duas referencias estao no tipo do parametro; alcanca litellm_master_key e chatwoot_platform_token
    } catch (erro) {
      if (!(erro instanceof SecretAusenteError)) throw erro;
      faltas.push(ref);
      return "";
    }
  };
  const llm = exigida(o.env, VARIAVEL_DO_LLM, faltas);
  const chatwoot = exigida(o.env, VARIAVEL_DO_CHATWOOT, faltas);
  const callback = exigida(o.env, VARIAVEL_DO_CALLBACK, faltas);
  const orcamento = orcamentoDoPlano(o.env, PLANO_INICIAL);
  if (orcamento === null) faltas.push(variavelDaMensalidade(PLANO_INICIAL));
  const chaveMestra = await segredo("litellm_master_key");
  const tokenDaPlataforma = await segredo("chatwoot_platform_token");
  const cofreDeChaves = await cofreDeEscritaDasChavesDoLlm({ base: o.base, env: o.env });
  if (cofreDeChaves === null) faltas.push(REF_DA_ESCRITA_DAS_CHAVES);
  if (o.atendimento === null) faltas.push(REF_DA_ESCRITA_DO_ATENDIMENTO);
  if (faltas.length > 0 || orcamento === null || cofreDeChaves === null || o.atendimento === null) {
    for (const falta of faltas) o.log.warn({ outcome: "provisionamento_sem_configuracao", error_code: falta.toLowerCase() });
    return "sem_configuracao";
  }
  o.log.info({ outcome: "provisionamento_ligado" });
  const atendimento = o.atendimento;
  const chaveDeLlm = new ChaveDoLlmPeloProxy({
    base: llm,
    chaveMestra,
    buscar: (url, init) => fetch(url, { ...init, signal: AbortSignal.timeout(ESPERA_DO_LLM_MS) }),
  });
  const arquivo = new ArquivoDoChatwoot({ base: chatwoot, tokenDaPlataforma });
  const prefixoDaConta = nomeDaConta("");
  return {
    chaveDeLlm,
    cofreDeChaves,
    cofreDoAtendimento: atendimento,
    provisionador: (tenantId) => provisionadorDoTenant({ base: chatwoot, tokenDaPlataforma, callback, tenantId }),
    arquivo,
    orcamento,
    fontesDosOrfaos: {
      chave_llm: async () => (await chaveDeLlm.lojasDasChaves()).map((tenantId) => ({ tenantId })),
      conta_atendimento: async (conhecidas) =>
        (await arquivo.todasAsContas(conhecidas)).map(({ id, name }) => ({
          conta: id,
          tenantId: name.startsWith(prefixoDaConta) ? name.slice(prefixoDaConta.length) : null,
        })),
      segredo_llm: async () => segredosDasLojas(await cofreDeChaves.nomes(), ["litellm_virtual_key"]),
      segredo_atendimento: async () => segredosDasLojas(await atendimento.nomes(), FAMILIAS_DO_ATENDIMENTO),
    },
  };
}

export const METRICA_DAS_LOJAS_PARADAS = "saga_lojas_paradas";

/** As lojas aprovadas que não nascem, por motivo. Uma contagem que falha tira a série, como nos retidos. */
export class LojasParadas {
  #valores: ResultadoDoProvisionamento["paradas"] = null;

  medir(paradas: ResultadoDoProvisionamento["paradas"]): void {
    this.#valores = paradas;
  }

  exposicao(): string {
    const nome = METRICA_DAS_LOJAS_PARADAS;
    const v = this.#valores;
    const cabeca = `# HELP ${nome} Lojas aprovadas que nao nascem, ou desfeitas por apagar, por motivo.\n# TYPE ${nome} gauge\n`;
    return v === null ? cabeca : cabeca + MOTIVOS_DE_PARAGEM.map((m) => `${nome}{motivo="${m}"} ${v[m]}\n`).join("");
  }
}

/** A do processo, como as `RETIDOS`. */
export const LOJAS_PARADAS = new LojasParadas();

export function registarVoltaDoProvisionamento(
  log: Pick<Logger, "info" | "warn" | "error">,
  r: ResultadoDoProvisionamento,
  metrica: LojasParadas = LOJAS_PARADAS,
): void {
  metrica.medir(r.paradas);
  for (const e of r.escaladas) log.error({ tenant_id: e.tenantId, outcome: "loja_por_nascer_escalada", error_code: e.passo });
  for (const f of r.falhas) {
    log.error({ ...(f.tenantId === null ? {} : { tenant_id: f.tenantId }), outcome: "provisionamento_falhou", error_code: f.codigo });
  }
  if (r.criadas > 0) log.info({ outcome: "lojas_criadas" });
  if (r.desfeitas > 0) log.info({ outcome: "lojas_desfeitas" });
}
