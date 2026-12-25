/**
 * A referência de pagamento de uma encomenda, para o aviso ao cliente (KAM-284).
 *
 * É a leitura da forma **7A** do KAM-277 (decisão do fundador de 2026-12-01): o
 * `payment.reference_issued` acorda o AGR, e a entidade, a referência, o valor,
 * o prazo e o contacto **leem-se aqui**, e não do evento. Três razões, e a
 * primeira é a que obriga:
 *
 * - o contrato do evento **não tem a entidade**, que o cliente precisa para
 *   pagar (uma referência Multicaixa é Entidade + Referência, `evidencia/E2` §2);
 * - os números citados ao cliente vêm do Registo, com proveniência (ADR-007): a
 *   cobrança é a fonte, e o valor do *payload* não é conferido por ninguém
 *   (dívida 200);
 * - a mesma leitura dá o `contact_id`, **sem telefone** (ADR-010). O telefone
 *   resolve-o o Outbound.
 *
 * ## O que se devolve, e o que não
 *
 * O estado da encomenda vai sempre: é com ele que o AGR **adia** uma referência
 * de uma encomenda que o COM ainda não passou a `aguarda_pagamento` (o COM e o
 * AGR leem o mesmo evento em filas independentes). A cobrança vai só se houver
 * uma **`emitida` com referência**: o índice `payment_charges_activa_uq` da
 * revisão `0029` garante no máximo uma activa por encomenda, e uma `paga`,
 * `falhada` ou `expirada` não é uma referência que se mande pagar.
 *
 * **A cobrança manual (KAM-318, decisão 2 do fundador) também vai**, sem
 * referência: é `emitida` de `provider = 'manual'`, e o AGR manda ao cliente as
 * `manual_instrucoes` da conta em vez de Entidade + Referência. O `provider`, a
 * `tentativa` (o evento correlaciona por `<cobrança>#<tentativa>`, a chave do
 * *ledger* da `0029`) e o `numero_publico` (o `{numero_publico}` do aviso)
 * vão para isso.
 *
 * ## Só o agente
 *
 * O único chamador é o consumidor de eventos do AGR. O dono tem o painel, e um
 * `sistema` ou `ops` não manda mensagens a clientes; um actor fora da regra dá o
 * mesmo `NOT_FOUND` de uma encomenda que não existe, pela razão do
 * `contacto.ts`.
 */

import { pagamentoPorConcluir } from "../orders/listagem.ts";
import { eUuid, erro, exigirCtx, ok, type PagamentoPorConcluir, type ResultadoFinal } from "../port/index.ts";
import type { Leitura } from "../orders/cart.ts";
import { contactoVigente } from "../orders/consultas.ts";

/**
 * A encomenda, a cobrança emitida dela e a entidade da conta, num só `SELECT`
 * como `kamba_app` e com a RLS do tenant do `ctx`. `$1` é o tenant (posto pelo
 * repo-base) e `$2` a encomenda.
 *
 * **O `LEFT JOIN` é deliberado**: uma encomenda sem cobrança emitida devolve a
 * linha com as colunas da cobrança a nulo, e o AGR decide com o estado. Um
 * `JOIN` devolvia zero linhas, que é a resposta de uma encomenda que não existe.
 *
 * **A conta junta-se pelo tenant e pelo `id`**: a mesma referência pode existir
 * em duas contas (`payment_charges_ref_uq`), e a entidade é a da
 * conta **desta** cobrança.
 */
export const SQL_REFERENCIA_DA_ENCOMENDA = `
  SELECT o.id AS order_id, o.estado, ${contactoVigente("o")} AS contact_id,
         c.id AS charge_id, c.referencia, c.amount_minor, c.currency, c.valid_until,
         a.entidade, now() AS lido_em,
         c.provider, c.tentativa, c.metodo, o.meio_pagamento,
         (SELECT p.amount_minor FROM platform.payment_charges p
           WHERE p.tenant_id = o.tenant_id AND p.order_id = o.id AND p.estado = 'paga'
           ORDER BY p.tentativa DESC LIMIT 1) AS pago_minor, o.currency AS moeda,
         a.manual_instrucoes AS instrucoes, o.numero_publico,
         s.situacao, s.recebido_minor, s.falta_minor, s.tentar_ate
    FROM platform.orders_mirror o
    LEFT JOIN platform.payment_charges c
           ON c.tenant_id = o.tenant_id AND c.order_id = o.id
          AND c.estado = 'emitida' AND (c.referencia IS NOT NULL OR c.provider = 'manual')
    LEFT JOIN platform.payment_accounts a
           ON a.tenant_id = c.tenant_id AND a.id = c.account_id
    LEFT JOIN LATERAL (
      SELECT x.situacao, x.recebido_minor, x.falta_minor, x.tentar_ate
        FROM (SELECT p.id
                FROM platform.payment_charges p
               WHERE p.tenant_id = o.tenant_id AND p.order_id = o.id
               ORDER BY p.tentativa DESC
               LIMIT 1) u
       CROSS JOIN LATERAL platform.cobranca_situacao(u.id) x
    ) s ON true
   WHERE o.tenant_id = $1 AND o.id = $2 AND o.deleted_at IS NULL
`;

/** A cobrança emitida: os quatro números da mensagem e a chave que os prova. */
export interface CobrancaEmitida {
  /** O `id` da cobrança: o `fact_id` dos números no AGR. */
  readonly chargeId: string;
  /** `null` numa conta sem entidade: o AGR não manda uma referência sem ela. */
  readonly entidade: string | null;
  /** `null` só na cobrança manual, que não tem referência (KAM-318). */
  readonly referencia: string | null;
  /** Unidade menor, `bigint` pela razão da `OrderView`. */
  readonly valorMinor: bigint;
  readonly currency: string;
  /** O `valid_until` da cobrança, em ISO UTC. */
  readonly validaAte: string;
  /** `'manual'` manda as instruções em vez de Entidade + Referência (KAM-318). */
  readonly provider: string;
  readonly tentativa: number;
  /** `cod` é numerário: não se manda o IBAN (KAM-400). */
  readonly metodo: string;
  /** As `manual_instrucoes` da conta; `null` se a conta não as tiver. */
  readonly instrucoes: string | null;
}

/** O que sai do COM. **Sem telefone**: o contacto é o `contact_id`. */
export interface ReferenciaDaEncomenda {
  readonly orderId: string;
  /** O número que o cliente conhece: o `{numero_publico}` do aviso do manual. */
  readonly numeroPublico: string;
  readonly estado: string;
  readonly contactId: string;
  readonly cobranca: CobrancaEmitida | null;
  /** O meio que o cliente escolheu; `null` se ninguém perguntou (KAM-400). */
  readonly meioPagamento: string | null;
  /** O que se recebeu, da cobrança paga, para a confirmação ao cliente. `null` por pagar. */
  readonly pago: { readonly valorMinor: bigint; readonly currency: string } | null;
  /**
   * O que falta para o pagamento fechar (KAM-403): da **última** cobrança, também depois de
   * expirada. `null` sem cobrança ou já paga.
   */
  readonly pagamento: PagamentoPorConcluir | null;
  /** O instante da leitura, na base: o `retrieved_at` dos *facts* no AGR. */
  readonly lidoEm: string;
}

function instante(valor: unknown): string {
  return valor instanceof Date ? valor.toISOString() : String(valor);
}

function textoOuNulo(valor: unknown): string | null {
  return valor === null || valor === undefined ? null : String(valor);
}

/** A linha lida, na forma da resposta. Exportada para o ensaio. */
export function comoReferencia(linha: Readonly<Record<string, unknown>>): ReferenciaDaEncomenda {
  const chargeId = linha["charge_id"];
  const cobranca =
    chargeId === null || chargeId === undefined
      ? null
      : {
          chargeId: String(chargeId),
          entidade: textoOuNulo(linha["entidade"]),
          referencia: textoOuNulo(linha["referencia"]),
          valorMinor: BigInt(String(linha["amount_minor"])),
          currency: String(linha["currency"]),
          validaAte: instante(linha["valid_until"]),
          provider: String(linha["provider"]),
          tentativa: Number(linha["tentativa"]),
          metodo: String(linha["metodo"]),
          instrucoes: textoOuNulo(linha["instrucoes"]),
        };
  return {
    orderId: String(linha["order_id"]),
    numeroPublico: String(linha["numero_publico"]),
    estado: String(linha["estado"]),
    contactId: String(linha["contact_id"]),
    cobranca,
    meioPagamento: textoOuNulo(linha["meio_pagamento"]),
    pago:
      linha["pago_minor"] === null || linha["pago_minor"] === undefined
        ? null
        : { valorMinor: BigInt(String(linha["pago_minor"])), currency: String(linha["moeda"]) },
    pagamento: pagamentoPorConcluir(linha).pagamento ?? null,
    lidoEm: instante(linha["lido_em"]),
  };
}

/**
 * A referência de **uma** encomenda do tenant do `ctx`, ao agente.
 *
 * `NOT_FOUND` cobre o actor fora da regra, o identificador que não é UUID, a
 * encomenda que não existe e a de outro tenant (o predicado do tenant e a RLS dão zero linhas): as quatro
 * são a mesma resposta, pela razão do `getOrder`.
 */
export async function referenciaDaEncomenda(
  l: Leitura,
  orderId: string,
): Promise<ResultadoFinal<ReferenciaDaEncomenda>> {
  const validado = exigirCtx(l.ctx);
  if (validado.actor.kind !== "agente") return erro("NOT_FOUND");
  if (!eUuid(orderId)) return erro("NOT_FOUND");
  const linhas = await l.repo.noTenant(SQL_REFERENCIA_DA_ENCOMENDA, [orderId.toLowerCase()]);
  const linha = linhas[0];
  if (linha === undefined) return erro("NOT_FOUND");
  return ok(comoReferencia(linha));
}

