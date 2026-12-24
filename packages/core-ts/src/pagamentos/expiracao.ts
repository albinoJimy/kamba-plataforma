/**
 * O que o serviço de pagamentos e o COM partilham na expiração (KAM-289).
 *
 * Decisões do fundador de 2026-12-03 (bloco do KAM-289): 1A, 2A, 3A e 4A.
 *
 * ```text
 * serviço de pagamentos   a cobrança `emitida` vencida há mais da folga: reconcilia
 *                         primeiro e, com a volta limpa e por pagar, escreve
 *                         `cobranca_expirada` (sai o `payment.expired`)
 * COM                     lê o `payment.expired` e, numa transacção, liberta a
 *                         reserva, passa a encomenda a `expirada` e emite o
 *                         `order.expired`
 * COM, por prazo          a encomenda `criada` sem cobrança ao fim de 24 h 15 min:
 *                         `cancelada`, com o motivo `sem_referencia`
 * ```
 *
 * ## A barreira entre a cobrança e o cancelamento
 *
 * O cancelamento por prazo e a criação da cobrança lêem cada um «nada do outro»
 * e escrevem em tabelas diferentes: sem tranca, os dois confirmavam (*write
 * skew*) e ficava uma referência pagável numa encomenda cancelada. Os dois tomam
 * **a mesma tranca consultiva da encomenda**, na transacção que escreve, antes de
 * ler o que decide: o serviço só insere a cobrança sobre uma encomenda `criada`,
 * e o COM só cancela a que não tem cobrança. A tranca é de transacção (larga-se
 * no `COMMIT`) e não pede privilégio nenhum, pelo que serve o `kamba_app` e o
 * papel próprio do serviço (KAM-288).
 */

/**
 * A tranca da encomenda, nos dois lados. `$1` é o `order_id`.
 *
 * O prefixo separa este espaço das chaves que o AGR já tranca com o mesmo
 * `hashtextextended` (`services/agr/src/kamba_agr/consultas.py`).
 */
export const SQL_TRANCAR_COBRANCA_DA_ENCOMENDA = `
  SELECT pg_advisory_xact_lock(hashtextextended('kamba:cobranca-da-encomenda:' || $1::text, 0))
`;

/**
 * A folga depois do fim da validade, antes de expirar: **15 min**, a do `03`
 * §6.4 («para absorver callbacks atrasados antes de libertar stock»). *Proposta*,
 * como lá; é o `FOLGA_MS` das reservas do COM.
 */
export const FOLGA_DA_EXPIRACAO_MS = 15 * 60_000;

/**
 * Ao fim de quanto tempo a adiar a mesma cobrança se alerta: **1 h**,
 * *proposta* aprovada pelo fundador (4A). Conta-se a partir do instante em que
 * a cobrança devia ter expirado (`valid_until` mais a folga). Não é um tecto de
 * tentativas: a expiração continua a adiar, e nunca expira por falta de
 * resposta do facilitador.
 */
export const ALERTA_DA_EXPIRACAO_ADIADA_MS = 60 * 60_000;

/**
 * O `outcome` do alerta. Leva o `tenant_id` e o motivo no `error_code`, que são
 * os campos que a *allowlist* do *logger* admite (`../logger/politica.ts`): o
 * `charge_id` não está lá, e um ponto no `outcome` também não.
 */
export const ALERTA_DA_EXPIRACAO_ADIADA = "pay_expiracao_adiada";

/**
 * O prazo de uma encomenda em que a loja nada escolheu: **24 h** (9A do KAM-277). É o que
 * vale um `orders_mirror.prazo_reserva_min` nulo, no COM e no serviço de pagamentos (KAM-398).
 */
export const PRAZO_DE_OMISSAO_MIN = 24 * 60;

/** O mais que uma encomenda espera pelo pagamento, a contar da criação: **72 h** (KAM-398, 9(a)). */
export const PRAZO_MAXIMO_MIN = 72 * 60;

/** O `prazo_reserva_min` de uma linha da `orders_mirror`, em milissegundos. Um `integer` chega do `pg` como número. */
export function prazoDaLinhaMs(prazoReservaMin: unknown): number {
  return (typeof prazoReservaMin === "number" ? prazoReservaMin : PRAZO_DE_OMISSAO_MIN) * 60_000;
}

/** O motivo do `order.cancelled` (e a `causa` do registo) desse cancelamento. */
export const MOTIVO_SEM_REFERENCIA = "sem_referencia";
