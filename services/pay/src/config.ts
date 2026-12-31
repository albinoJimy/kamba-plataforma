/**
 * A configuração do serviço de pagamentos, lida do ambiente (KAM-278).
 *
 * ## As *flags* nascem desligadas, e só `staging` as liga
 *
 * O critério do bloco: «as *flags* continuam desligadas por omissão, e só a
 * configuração de `staging` as liga». A omissão é a do `FLAGS_PROXYPAY_OMISSAO`
 * do KAM-056 — as duas a `false` —, e ligá-las fora de `staging` **recusa o
 * arranque**: um serviço novo em `prod` não se decide aqui (ADR-L013, linha (m)),
 * e em `dev` não há chaves de *sandbox* nenhumas a usar.
 *
 * Só `"true"` liga. `"1"`, `"sim"` ou `"TRUE"` recusam, em vez de serem lidos
 * como desligados: um valor que alguém escreveu a pensar que ligava e que o
 * serviço lê como desligado é uma configuração errada em silêncio.
 *
 * ## A suite de conformidade
 *
 * O `registo.activar` do KAM-052 recusa um adaptador sem a suite verde no
 * *sandbox* (§3.5). Quem sabe o veredicto é quem corre a suite: a lista de
 * adaptadores verdes vem do ambiente (`KAMBA_PAY_CONFORMIDADE`), e a omissão é
 * a lista vazia — o `CONFORMIDADE_VAZIA`. Em `staging` entra depois da corrida
 * contra a *sandbox*, que é a primeira coisa feita com as chaves.
 *
 * ## A comissão
 *
 * `commission_enabled`, global ou de uma loja, sem a referência do parecer (D8) recusa o arranque: é a guarda do KAM-059
 * (critério 7), chamada aqui por ser este o serviço que lê as *flags* de dinheiro. Com o parecer arranca, e mais nada
 * muda: a base só aceita sombra, e a sombra não corre enquanto não houver taxa.
 */

import { FLAGS_OMISSAO, VARIAVEL_DA_MENSALIDADE, mensalidadeLigada, verificarComissao } from "@kamba/core-ts/pagamentos";
import type { Ambiente } from "@kamba/core-ts/secrets";
import { isAmbiente } from "@kamba/core-ts/secrets";

export const VARIAVEIS = {
  ambiente: "KAMBA_ENV",
  porta: "PORT",
  base: "KAMBA_PAY_DB_URL",
  baseDosHooks: "KAMBA_PAY_HOOKS_DB_URL",
  /** KAM-534: o `kamba_pay`, que abre os meses e os dá por pagos. Só com a mensalidade ligada. */
  baseDaMensalidade: "KAMBA_PAY_BILLING_DB_URL",
  fila: "KAMBA_QUEUE_URL",
  proxypay: "KAMBA_PAY_PROXYPAY_ENABLED",
  baseDoFacilitador: "KAMBA_PAY_PROXYPAY_BASE",
  conformidade: "KAMBA_PAY_CONFORMIDADE",
  numerario: "KAMBA_NUMERARIO",
  incompletos: "KAMBA_PAGAMENTOS_INCOMPLETOS",
  comissao: "KAMBA_COMMISSION_ENABLED",
  comissaoPorLoja: "KAMBA_COMMISSION_TENANTS",
  parecerDaComissao: "KAMBA_COMMISSION_PARECER_REF",
} as const;

export const PORTA_POR_OMISSAO = 3030;

/** O único ambiente em que as *flags* ligam. */
export const AMBIENTE_DAS_FLAGS: Ambiente = "staging";

export type Configuracao = {
  readonly ambiente: Ambiente;
  readonly porta: number;
  readonly proxypayEnabled: boolean;
  /** Obrigatória com a *flag* ligada. */
  readonly baseDoFacilitador: string | null;
  readonly conformidade: readonly string[];
  /** KAM-401: as cobranças da conta manual expiram sozinhas. Só `ligada` a liga, em qualquer ambiente. */
  readonly numerario: boolean;
  /** KAM-403: a declaração do cliente sem resposta da loja volta a por pagar. Só com o numerário ligado. */
  readonly incompletos: boolean;
  /** KAM-534: a ligação do `kamba_pay`, ou `null` com a mensalidade desligada. */
  readonly baseDaMensalidade: string | null;
};

export class ConfiguracaoRecusada extends Error {
  constructor(mensagem: string) {
    super(mensagem);
    this.name = "ConfiguracaoRecusada";
  }
}

export function lerConfiguracao(env: Readonly<Record<string, string | undefined>>): Configuracao {
  const bruto = env[VARIAVEIS.ambiente]?.trim() ?? "";
  const ambiente: Ambiente = bruto === "" ? "dev" : (isAmbiente(bruto) ? bruto : _recusa(`${VARIAVEIS.ambiente} desconhecido`));

  const proxypayEnabled = _verdadeiro(env, VARIAVEIS.proxypay);
  if (proxypayEnabled && ambiente !== AMBIENTE_DAS_FLAGS) {
    _recusa(
      `${VARIAVEIS.proxypay}=true so em ${AMBIENTE_DAS_FLAGS} (ADR-L013, linha (m)); ` +
        "um servico de pagamentos noutro ambiente e decisao do fundador",
    );
  }

  const baseBruta = env[VARIAVEIS.baseDoFacilitador]?.trim() ?? "";
  if (proxypayEnabled && baseBruta === "") {
    _recusa(`${VARIAVEIS.proxypay}=true pede ${VARIAVEIS.baseDoFacilitador}`);
  }

  const portaBruta = env[VARIAVEIS.porta]?.trim() ?? "";
  const porta = portaBruta === "" ? PORTA_POR_OMISSAO : Number(portaBruta);
  if (!Number.isInteger(porta) || porta < 1 || porta > 65_535) _recusa(`${VARIAVEIS.porta} invalida`);

  const numerario = env[VARIAVEIS.numerario]?.trim() === "ligada";
  const incompletos = env[VARIAVEIS.incompletos]?.trim() === "ligada";
  // A cobrança que volta a `emitida` só acaba se alguém a expirar, e isso é do numerário.
  if (incompletos && !numerario) _recusa(`${VARIAVEIS.incompletos}=ligada pede ${VARIAVEIS.numerario}=ligada`);

  const mensalidade = env[VARIAVEIS.baseDaMensalidade]?.trim() ?? "";
  if (mensalidadeLigada(env) && mensalidade === "") _recusa(`${VARIAVEL_DA_MENSALIDADE}=ligada pede ${VARIAVEIS.baseDaMensalidade}`);

  verificarComissao(
    { ...FLAGS_OMISSAO, commissionEnabled: _verdadeiro(env, VARIAVEIS.comissao) },
    {
      porTenant: Object.fromEntries(
        _lista(env[VARIAVEIS.comissaoPorLoja]).map((loja) => [UUID.test(loja) ? loja : _recusa(`${VARIAVEIS.comissaoPorLoja} leva ids de lojas`), true]),
      ),
      parecerRef: env[VARIAVEIS.parecerDaComissao] ?? null,
    },
  );

  return {
    ambiente,
    porta,
    proxypayEnabled,
    baseDoFacilitador: baseBruta === "" ? null : baseBruta,
    conformidade: _lista(env[VARIAVEIS.conformidade]),
    numerario,
    incompletos,
    baseDaMensalidade: mensalidadeLigada(env) ? mensalidade : null,
  };
}

const UUID = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

function _verdadeiro(env: Readonly<Record<string, string | undefined>>, nome: string): boolean {
  const valor = env[nome]?.trim() ?? "";
  if (valor !== "" && valor !== "true" && valor !== "false") _recusa(`${nome} so aceita "true" ou "false"`);
  return valor === "true";
}

function _lista(bruto: string | undefined): readonly string[] {
  return (bruto ?? "")
    .split(",")
    .map((s) => s.trim())
    .filter((s) => s !== "");
}

function _recusa(mensagem: string): never {
  throw new ConfiguracaoRecusada(mensagem);
}
