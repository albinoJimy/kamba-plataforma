/**
 * As duas provas do titular sobre a base (KAM-248, critério 1): o OTP ao
 * telefone provado e a ligação ao e-mail registado, com validade e uso único
 * persistidos na `platform.offboarding_prova` (revisão `0101`).
 *
 * ## O OTP é o do onboarding, e não uma cópia
 *
 * A `Otp` do `../inscricao/otp.ts` (KAM-086 e KAM-236) já tem tudo o que este
 * critério pede e mais o que a revisão adversarial dela pagou: as barreiras por
 * telefone e o orçamento diário antes do efeito, a tentativa contada antes da
 * comparação, a comparação em tempo constante sobre o HMAC, o desafio apagado
 * quando o envio falha, e o envio pela porta `SmsProvider` do KAM-116 (o
 * `OtpPorSmsLocal`). Este ficheiro dá-lhe outro sítio onde guardar o desafio —
 * o `RepositorioDeOtp` sobre a `offboarding_prova`, com a chave do **tenant** no
 * lugar da do caso — e nada mais. Os contadores são os mesmos de propósito: o
 * tecto de envios é por telefone, seja qual for o motivo do SMS.
 *
 * O desafio do encerramento não partilha linha com o do registo: um código
 * mandado para entrar no painel não confirma um encerramento, e o inverso.
 *
 * ## A ligação do e-mail
 *
 * Um *token* de 32 octetos do gerador do sistema, guardado só pelo `sha256` —
 * sem chave, pela razão da `owner_contacts` do KAM-115: 256 bits não se
 * enumeram. A comparação é dentro do `UPDATE` que o consome, pelo que o uso
 * único e a validade são da base: dois pedidos com o mesmo *token* dão **um**
 * `true`.
 *
 * ## O que este ficheiro não faz, e quem o faz
 *
 * - **Não lê o telefone nem o e-mail do dono.** Recebe o `Telefone` já aberto, e
 *   devolve o *token* da ligação a quem o manda: só o processo do dono tem as
 *   KEK do caso e do contacto (`ops/secrets-inventory.yaml`).
 * - **Não manda o e-mail.** Não há fornecedor de e-mail escolhido (KAM-115,
 *   `KAMBA_AVISO_EMAIL_PROVIDER=pendente`), e o SMS também não sai em `prod`
 *   enquanto o agregador do KAM-116 estiver `pendente`. As duas escolhas são do
 *   fundador.
 * - **Nada do dono no resultado:** o `abrirPedido` grava só `confirmacoes`.
 *
 * ## Quem confere, e quem abre (KAM-332, critério 1)
 *
 * O painel do dono confere as duas provas (`provasEmFalta` sobre o
 * `ProvasNaBase`): só o `onboarding-web` tem o `pepper_onboarding_ident` de que o
 * HMAC do código precisa. O pedido abre-o o processo de lote, que é quem tem o
 * `kamba_batch` (o `onboarding-web` não o tem, D2-A do KAM-236), pela rota
 * interna dele. O lote não confia no chamador às cegas: abre com o
 * `provasConferidasNaBase`, que só diz sim se as **duas** provas do tenant foram
 * consumidas na base há menos de `JANELA_DA_CONFIRMACAO_MIN`.
 */

import { createHash, randomBytes } from "node:crypto";

import type { DesafioGuardado, RepositorioDeOtp } from "../inscricao/contrato.ts";
import type { Telefone } from "../inscricao/identificadores.ts";
import { Otp, type OpcoesDeOtp, type ResultadoDeEnvio } from "../inscricao/otp.ts";
import { SQL_DEFINIR_CONTEXTO } from "../tenant_guard/index.ts";
import type { ProvasDoTitular } from "./contrato.ts";
import type { ClienteSql } from "./encerramento.ts";

/** Quanto vale a ligação do e-mail, em minutos. ***Proposta***: o OTP vale 5. */
export const VALIDADE_DA_LIGACAO_MIN = 30;

/** Octetos do *token* da ligação. */
export const OCTETOS_DO_TOKEN = 32;

/** As duas provas, pelos nomes do `offboarding_prova_prova_ck`. */
export const PROVAS = ["otp", "email"] as const;
export type Prova = (typeof PROVAS)[number];

export const SQL_GUARDAR_PROVA = `
  INSERT INTO platform.offboarding_prova (tenant_id, prova, segredo_hmac, expira_at, tentativas)
  VALUES ($1, $2, $3, $4, $5)
  ON CONFLICT (tenant_id, prova) DO UPDATE
     SET segredo_hmac = EXCLUDED.segredo_hmac, expira_at = EXCLUDED.expira_at,
         tentativas = EXCLUDED.tentativas, usado_at = NULL`;

/** Um desafio usado não se lê: é o «apagado» da porta. */
export const SQL_PROVA_ACTUAL = `
  SELECT segredo_hmac, expira_at, tentativas FROM platform.offboarding_prova
   WHERE tenant_id = $1 AND prova = $2 AND usado_at IS NULL`;

export const SQL_SOMAR_TENTATIVA_DA_PROVA = `
  UPDATE platform.offboarding_prova SET tentativas = tentativas + 1
   WHERE tenant_id = $1 AND prova = $2 AND usado_at IS NULL RETURNING tentativas`;

/**
 * O `apagar` da porta **não apaga** (o `kamba_app` não tem `DELETE`): marca o desafio usado.
 * O `RETURNING` diz quem o marcou: de dois acertos concorrentes, só um ganha.
 */
export const SQL_USAR_PROVA = `
  UPDATE platform.offboarding_prova SET usado_at = now()
   WHERE tenant_id = $1 AND prova = $2 AND usado_at IS NULL
  RETURNING 1 AS usada`;

/**
 * O desafio já estava usado quando este pedido o quis marcar: outro pedido
 * concorrente chegou primeiro. O `Otp` decide «acertou» antes do `apagar`, e
 * sem isto dois pedidos com o código certo acertavam os dois (achado da revisão
 * adversarial do KAM-248).
 */
export class ProvaJaUsadaError extends Error {
  override readonly name = "ProvaJaUsadaError";
}

/** A ligação vale, sem a consumir: a mesma condição do `SQL_CONSUMIR_LIGACAO`. */
export const SQL_LIGACAO_VALIDA = `
  SELECT 1 AS valida FROM platform.offboarding_prova
   WHERE tenant_id = $1 AND prova = 'email' AND usado_at IS NULL
     AND expira_at > $3 AND segredo_hmac = $2`;

/** Consome a ligação: só uma vez, só dentro da validade, só com o *token* certo. */
export const SQL_CONSUMIR_LIGACAO = `
  UPDATE platform.offboarding_prova SET usado_at = $3
   WHERE tenant_id = $1 AND prova = 'email' AND usado_at IS NULL
     AND expira_at > $3 AND segredo_hmac = $2
  RETURNING 1 AS consumida`;

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

/**
 * Uma consulta na RLS do tenant, numa transacção curta.
 *
 * O cliente não se partilha entre pedidos concorrentes: o `BEGIN` de um
 * apanhava a consulta do outro. Cada pedido do processo leva a sua ligação.
 */
async function noTenant(
  bd: ClienteSql,
  tenantId: string,
  sql: string,
  parametros: readonly unknown[],
): Promise<Record<string, unknown>[]> {
  await bd.query("BEGIN");
  try {
    await bd.query(SQL_DEFINIR_CONTEXTO, [tenantId]);
    const { rows } = await bd.query(sql, parametros);
    await bd.query("COMMIT");
    return rows;
  } catch (erro) {
    await bd.query("ROLLBACK");
    throw erro;
  }
}

/**
 * O `RepositorioDeOtp` do encerramento: o `onboardingId` da porta é aqui o
 * `tenant_id`. Um identificador fora da forma lê-se como «sem desafio» e não
 * guarda nada, como o do registo.
 */
export function otpDoEncerramentoNaBase(bd: ClienteSql): RepositorioDeOtp {
  return {
    async guardar(d: DesafioGuardado) {
      if (!UUID.test(d.onboardingId)) return;
      await noTenant(bd, d.onboardingId, SQL_GUARDAR_PROVA, [
        d.onboardingId, "otp", d.codigoHmac, d.expiraEm, d.tentativas,
      ]);
    },
    async actual(tenantId: string) {
      if (!UUID.test(tenantId)) return null;
      const [l] = await noTenant(bd, tenantId, SQL_PROVA_ACTUAL, [tenantId, "otp"]);
      if (l === undefined) return null;
      return {
        onboardingId: tenantId,
        codigoHmac: String(l["segredo_hmac"]),
        expiraEm: new Date(l["expira_at"] as string | Date),
        tentativas: Number(l["tentativas"]),
      };
    },
    async somarTentativa(tenantId: string) {
      if (!UUID.test(tenantId)) return null;
      const [l] = await noTenant(bd, tenantId, SQL_SOMAR_TENTATIVA_DA_PROVA, [tenantId, "otp"]);
      return l === undefined ? null : Number(l["tentativas"]);
    },
    async apagar(tenantId: string) {
      if (!UUID.test(tenantId)) return;
      const linhas = await noTenant(bd, tenantId, SQL_USAR_PROVA, [tenantId, "otp"]);
      if (linhas.length === 0) throw new ProvaJaUsadaError("o desafio do OTP ja estava usado");
    },
  };
}

/** O `sha256` do *token*, em hexadecimal: a forma do `offboarding_prova_segredo_hmac_ck`. */
export function resumoDoToken(token: string): string {
  return createHash("sha256").update(token, "utf8").digest("hex");
}

/** Opções das provas: as do OTP do registo, menos o repositório, que é este. */
export interface OpcoesDasProvas {
  readonly bd: ClienteSql;
  readonly otp: Omit<OpcoesDeOtp, "repositorio">;
  readonly relogio?: () => Date;
  /** Os octetos do *token*. Só os ensaios o trocam. */
  readonly novoToken?: () => Buffer;
}

/** O adaptador da `ProvasDoTitular` sobre a base, com o emissor de cada prova. */
export class ProvasNaBase implements ProvasDoTitular {
  readonly #bd: ClienteSql;
  readonly #otp: Otp;
  readonly #relogio: () => Date;
  readonly #novoToken: () => Buffer;

  constructor(o: OpcoesDasProvas) {
    this.#bd = o.bd;
    // O repositório é sempre o do encerramento: um `Otp` montado com o do
    // registo verificava o código contra o desafio de outro motivo.
    this.#otp = new Otp({ ...o.otp, repositorio: otpDoEncerramentoNaBase(o.bd) });
    this.#relogio = o.relogio ?? ((): Date => new Date());
    this.#novoToken = o.novoToken ?? ((): Buffer => randomBytes(OCTETOS_DO_TOKEN));
  }

  /** Gera, guarda e manda o OTP ao telefone provado do dono, pela porta do KAM-116. */
  emitirOtp(tenantId: string, telefone: Telefone): Promise<ResultadoDeEnvio> {
    return this.#otp.enviar(tenantId, telefone);
  }

  /**
   * Gera e guarda o *token* da ligação, e devolve-o a quem o manda ao e-mail
   * registado. O *token* não se guarda nem vai a registo: só o resumo fica.
   */
  async emitirLigacao(tenantId: string): Promise<{ readonly token: string; readonly expiraEm: Date }> {
    if (!UUID.test(tenantId)) throw new TypeError("o tenant do encerramento nao e um uuid");
    const token = this.#novoToken().toString("base64url");
    const expiraEm = new Date(this.#relogio().getTime() + VALIDADE_DA_LIGACAO_MIN * 60_000);
    await noTenant(this.#bd, tenantId, SQL_GUARDAR_PROVA, [tenantId, "email", resumoDoToken(token), expiraEm, 0]);
    return { token, expiraEm };
  }

  async otpConfere(tenantId: string, codigo: string): Promise<boolean> {
    try {
      return (await this.#otp.verificar(tenantId, codigo)) === "acertou";
    } catch (erro) {
      // Perdeu a corrida para outro pedido: o desafio é de uso único.
      if (erro instanceof ProvaJaUsadaError) return false;
      throw erro;
    }
  }

  ligacaoDoEmailConfere(tenantId: string, token: string): Promise<boolean> {
    return this.#ligacao(SQL_CONSUMIR_LIGACAO, tenantId, token);
  }

  ligacaoDoEmailValida(tenantId: string, token: string): Promise<boolean> {
    return this.#ligacao(SQL_LIGACAO_VALIDA, tenantId, token);
  }

  async #ligacao(sql: string, tenantId: string, token: string): Promise<boolean> {
    if (!UUID.test(tenantId) || typeof token !== "string" || token === "" || token.length > 256) return false;
    const linhas = await noTenant(this.#bd, tenantId, sql, [tenantId, resumoDoToken(token), this.#relogio()]);
    return linhas.length === 1;
  }
}

// ------------------------------------------- o pedido aberto pelo lote (KAM-332)

/**
 * O que o painel manda ao lote no lugar do código e do *token*: já os conferiu.
 * O código e o *token* não viajam até ao lote.
 */
export const CONFERIDA_NO_PAINEL = "conferida_no_painel";

/**
 * Há quanto tempo, no máximo, a prova foi consumida, em minutos. ***Proposta***:
 * o painel confere e chama o lote no mesmo pedido.
 */
export const JANELA_DA_CONFIRMACAO_MIN = 5;

/**
 * A prova foi consumida entre `$3` e `$4`. O `usado_at` do OTP é o `now()` da
 * base, e o da ligação o relógio de quem a consumiu. O limite de cima recusa um
 * `usado_at` no futuro, que deixava a janela aberta (revisão de segurança).
 */
export const SQL_PROVA_CONSUMIDA = `
  SELECT 1 AS consumida FROM platform.offboarding_prova
   WHERE tenant_id = $1 AND prova = $2 AND usado_at >= $3 AND usado_at <= $4`;

/**
 * A `ProvasDoTitular` do lote: confere, na base, que o painel consumiu as duas
 * provas do tenant há menos de `JANELA_DA_CONFIRMACAO_MIN`. Só aceita o
 * `CONFERIDA_NO_PAINEL`: um código ou um *token* a sério que chegue aqui é um
 * chamador enganado, e recusa.
 *
 * **Sobre o `kamba_app`**, sob a RLS do tenant: o `kamba_batch` só lê o
 * `tenant_id` desta tabela (`0101`). Uma ligação por pedido, pela razão do
 * `noTenant`.
 *
 * **O que isto prova, e o que não prova.** O `usado_at` do OTP também se grava
 * quando o código expira ou as tentativas acabam, mas a ligação só se consome
 * com o OTP certo (`provasEmFalta`): as duas consumidas na janela são o acerto.
 * Não resiste a quem tenha o `kamba_app`, que escreve a `offboarding_prova` de
 * qualquer tenant; esse tem o `onboarding-web`, e com ele a credencial do lote,
 * que é a barreira a sério. Uma marca que só o acerto escreva pede uma coluna e
 * um privilégio novos, e é proposta ao fundador.
 *
 * shortcut: dentro da janela, um pedido cancelado reabre-se com as mesmas
 * provas; revê-se quando o cancelamento pelo titular tiver rota.
 */
export function provasConferidasNaBase(bd: ClienteSql, relogio: () => Date = () => new Date()): ProvasDoTitular {
  const consumida = async (tenantId: string, prova: Prova, valor: string): Promise<boolean> => {
    if (valor !== CONFERIDA_NO_PAINEL || !UUID.test(tenantId)) return false;
    const agora = relogio();
    const desde = new Date(agora.getTime() - JANELA_DA_CONFIRMACAO_MIN * 60_000);
    // Um minuto de folga para cima: o `usado_at` do OTP é o relógio da base.
    const ate = new Date(agora.getTime() + 60_000);
    return (await noTenant(bd, tenantId, SQL_PROVA_CONSUMIDA, [tenantId, prova, desde, ate])).length === 1;
  };
  return {
    otpConfere: (tenantId, codigo) => consumida(tenantId, "otp", codigo),
    ligacaoDoEmailConfere: (tenantId, token) => consumida(tenantId, "email", token),
  };
}
