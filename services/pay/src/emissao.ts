/**
 * A referência de uma encomenda, a partir do `order.created` (KAM-278, decisão
 * 1A do KAM-277).
 *
 * ## A ordem das chamadas só pode ser uma
 *
 * ```text
 * 1. POST /reference_ids          o número                (fora da base)
 * 2. INSERT payment_charges       a cobrança COM o número (transacção própria, confirmada)
 * 3. PUT  /references/{número}    torna-o pagável         (idempotente pelo número)
 * 4. referencia_emitida           iniciada -> emitida     (transacção do consumo)
 * ```
 *
 * Nenhum papel tem `UPDATE` na `payment_charges`, pelo que a referência entra no
 * `INSERT` ou não entra; e o `PUT` só se faz com a cobrança **já confirmada**,
 * senão um número pagável podia existir sem a base o conhecer. Por isso o passo
 * 2 corre numa transacção sua, e não na do consumo: a do consumo só confirma no
 * fim, e o `PUT` vem antes.
 *
 * ## Se falhar a meio, repete-se o evento, e a repetição retoma
 *
 * Qualquer falha levanta; o consumo reverte, e o BullMQ entrega outra vez. A
 * repetição lê a cobrança da encomenda primeiro (passo 0) e retoma do ponto
 * certo — é a tabela «Se falhar a meio» do KAM-277:
 *
 * ```text
 * POST perdido / base por gravar   nada na base: pede outro número; o primeiro nunca foi pagável
 * base gravada, PUT perdido        a cobrança existe: o MESMO PUT, com o mesmo valor e prazo
 * PUT feito, facto por escrever    o MESMO PUT outra vez, e o facto
 * facto escrito                    a cobrança já não está `iniciada`: nada a fazer
 * ```
 *
 * ## As quatro recusas definitivas
 *
 * Repetir não as resolve, e por isso **não levantam**: o evento consome-se, a
 * recusa regista-se e alerta-se, e a encomenda fica `criada` com o stock que o
 * COM reservou, até o COM a cancelar por prazo (KAM-289, 2A).
 *
 * ```text
 * confirmacao_dono   a encomenda espera pelo dono (8A: fora da primeira onda;
 *                    o `03` §7.3 proíbe a referência antes do «sim»)
 * sem_conta          a loja não tem conta do facilitador que possa cobrar
 * tecto              sem nível de confiança, ou o valor acima do tecto: o
 *                    *trigger* da `0065` recusaria o INSERT depois do POST
 * encomenda_fechada  a encomenda já não está `criada`: o COM cancelou-a por
 *                    prazo (KAM-289), e não se emite para ela
 * ```
 *
 * ## A barreira com o cancelamento por prazo (KAM-289)
 *
 * O COM cancela a encomenda `criada` que ficou sem cobrança. O `INSERT` da
 * cobrança (passo 2) toma a mesma tranca da encomenda que o cancelamento toma,
 * e só entra sobre uma encomenda `criada`: ou a cobrança entra primeiro e o COM
 * já não cancela, ou o cancelamento entra primeiro e a cobrança não entra — e
 * então o número pedido no passo 1 nunca chega a ser pagável (não há `PUT`).
 *
 * O tecto confere-se **antes** do `POST`, e não se deixa ao *trigger*: com o
 * *trigger*, o número já tinha sido pedido.
 */

import { randomUUID } from "node:crypto";

import * as pagamentos from "@kamba/core-ts/pagamentos";

import {
  SQL_COBRANCA_DA_ENCOMENDA,
  SQL_COBRANCA_POR_ID,
  SQL_CONTA_DA_LOJA,
  SQL_ENCOMENDA_A_COBRAR,
  SQL_INSERIR_COBRANCA,
  SQL_TECTO_DA_LOJA,
} from "./sql.ts";
import type { Sql } from "./worker.ts";

const { proxypay } = pagamentos;

/** A validade da referência: 24 h (decisão 9A do KAM-277). */
export const VALIDADE_DA_REFERENCIA_MS = 24 * 60 * 60_000;

/** Uma transacção **confirmada** com o contexto do tenant, numa ligação própria. */
export type TransaccaoDeTenant = <T>(tenantId: string, trabalho: (bd: Sql) => Promise<T>) => Promise<T>;

export type DependenciasDaEmissao = {
  readonly transaccao: TransaccaoDeTenant;
  /** O adaptador para uma conta e uma memória de referências: um por encomenda. */
  readonly adaptador: (
    conta: pagamentos.proxypay.ContaProxyPay,
    referencias: pagamentos.proxypay.ReferenciasEmitidas,
  ) => pagamentos.PaymentProvider;
  readonly agora?: () => number;
  readonly gerarId?: () => string;
};

export type ResultadoDaEmissao =
  | { readonly tipo: "emitida"; readonly chargeId: string; readonly referencia: string }
  | { readonly tipo: "ja_emitida"; readonly chargeId: string }
  | {
      readonly tipo: "recusada";
      readonly motivo: "confirmacao_dono" | "sem_conta" | "tecto" | "encomenda_fechada";
    };

/**
 * A encomenda deixou de estar `criada` entre a leitura e o `INSERT` da cobrança
 * (o COM cancelou-a por prazo). Lança-o o `reservar`, e o `emitirReferencia`
 * lê-o como a recusa `encomenda_fechada`.
 */
export class EncomendaFechada extends Error {
  constructor(orderId: string) {
    super(`a encomenda ${orderId} ja nao esta criada: nao se emite referencia para ela`);
    this.name = "EncomendaFechada";
  }
}

/**
 * Emite a referência de uma encomenda. `bdDoConsumo` é a ligação da transacção
 * do consumo (com o contexto do tenant já posto pelo `consumir`): o facto do
 * passo 4 entra nela, e confirma com o `events_consumed`.
 */
export async function emitirReferencia(
  bdDoConsumo: Sql,
  tenantId: string,
  orderId: string,
  deps: DependenciasDaEmissao,
): Promise<ResultadoDaEmissao> {
  const agora = deps.agora ?? Date.now;
  const lido = await deps.transaccao(tenantId, async (bd) => {
    const encomenda = (await bd.query(SQL_ENCOMENDA_A_COBRAR, [orderId])).rows[0];
    const cobranca = (await bd.query(SQL_COBRANCA_DA_ENCOMENDA, [orderId])).rows[0];
    const conta = (
      await bd.query(SQL_CONTA_DA_LOJA, [tenantId, proxypay.ID_PROXYPAY_RPS, [...pagamentos.ESTADOS_QUE_OCUPAM]])
    ).rows[0];
    const tecto = (await bd.query(SQL_TECTO_DA_LOJA, [tenantId])).rows[0];
    return { encomenda, cobranca, conta, tecto };
  });
  if (lido.encomenda === undefined) {
    // O `order.created` sai na transacção do `INSERT` na `orders_mirror`: uma
    // encomenda que não se vê é RLS ou base errada, e não um caso de negócio.
    throw new Error("a encomenda do order.created nao se ve no tenant do envelope");
  }
  if (String(lido.encomenda.confirmacao_dono) !== "nao_aplicavel") {
    return { tipo: "recusada", motivo: "confirmacao_dono" };
  }
  if (lido.cobranca !== undefined && String(lido.cobranca.estado) !== "iniciada") {
    return { tipo: "ja_emitida", chargeId: String(lido.cobranca.id) };
  }
  // Sem cobrança, só uma encomenda `criada` se cobra (KAM-289): uma cancelada
  // pelo COM por prazo, ou num estado a que já não chega referência, não. Com
  // cobrança `iniciada` retoma-se sempre — a barreira garante que o COM não
  // cancelou uma encomenda que já tinha cobrança.
  if (lido.cobranca === undefined && String(lido.encomenda.estado) !== "criada") {
    return { tipo: "recusada", motivo: "encomenda_fechada" };
  }
  if (lido.conta === undefined) return { tipo: "recusada", motivo: "sem_conta" };
  const total = BigInt(String(lido.encomenda.total_minor));
  if (
    lido.cobranca === undefined &&
    (lido.tecto === undefined || lido.tecto.tecto_pedido_minor === null || total > BigInt(String(lido.tecto.tecto_pedido_minor)))
  ) {
    return { tipo: "recusada", motivo: "tecto" };
  }

  const accountId = String(lido.conta.id);
  const conta: pagamentos.proxypay.ContaProxyPay = {
    segredos: { accountId, credenciaisRef: String(lido.conta.credenciais_ref) },
    entidade: lido.conta.entidade === null ? "" : String(lido.conta.entidade),
  };
  // Retoma: a mesma cobrança, o mesmo prazo. Um prazo recalculado faria o
  // `_mesmoPedido` do `rps.ts` recusar a repetição do `PUT`, com razão.
  const chargeId = lido.cobranca === undefined ? (deps.gerarId ?? randomUUID)() : String(lido.cobranca.id);
  const validUntil =
    lido.cobranca === undefined
      ? new Date(agora() + VALIDADE_DA_REFERENCIA_MS).toISOString()
      : new Date(lido.cobranca.valid_until as string | Date).toISOString();
  const referencias = new ReferenciasDaEncomenda(deps.transaccao, tenantId, orderId);
  let resultado: Awaited<ReturnType<pagamentos.PaymentProvider["createCharge"]>>;
  try {
    resultado = await deps.adaptador(conta, referencias).createCharge({
      chargeId,
      tenantId,
      accountId,
      numeroPublico: String(lido.encomenda.numero_publico),
      amount: total,
      currency: "AOA",
      metodo: "referencia",
      validUntil,
      customFields: { charge: chargeId },
    });
  } catch (erro) {
    if (erro instanceof EncomendaFechada) return { tipo: "recusada", motivo: "encomenda_fechada" };
    throw erro;
  }
  if (resultado.kind !== "referencia") {
    throw new Error("o adaptador nao devolveu uma referencia");
  }
  // Passo 4, na transacção do consumo: confirma com o `events_consumed`.
  await bdDoConsumo.query(pagamentos.SQL_APPEND_PAYMENT_EVENT, [
    chargeId,
    "referencia_emitida",
    accountId,
    total.toString(),
    "sistema",
    true,
    "informativo",
    null,
    "sistema",
    null,
    null,
    "{}",
    null,
  ]);
  return { tipo: "emitida", chargeId, referencia: resultado.referencia };
}

/**
 * A memória das referências do `rps.ts`, sobre a `payment_charges` de **uma**
 * encomenda. «Em produção a reserva vive na `payment_charges`» (cabeçalho do
 * `rps.ts`): é esta.
 *
 * O `reservar` grava a cobrança com o número numa transacção **confirmada** antes
 * de devolver — o `rps.ts` faz o `PUT` logo a seguir, e o `PUT` só pode tornar
 * pagável um número que a base já conhece.
 */
export class ReferenciasDaEncomenda implements pagamentos.proxypay.ReferenciasEmitidas {
  readonly #transaccao: TransaccaoDeTenant;
  readonly #tenantId: string;
  readonly #orderId: string;

  constructor(transaccao: TransaccaoDeTenant, tenantId: string, orderId: string) {
    this.#transaccao = transaccao;
    this.#tenantId = tenantId;
    this.#orderId = orderId;
  }

  async porCobranca(chargeId: string): Promise<pagamentos.proxypay.ReferenciaEmitida | undefined> {
    return this.#transaccao(this.#tenantId, async (bd) => _emitida((await bd.query(SQL_COBRANCA_POR_ID, [chargeId])).rows[0]));
  }

  async porReferencia(): Promise<readonly pagamentos.proxypay.ReferenciaEmitida[]> {
    // O `createCharge` não a usa; o `status()` e o `cancelCharge` não correm por aqui.
    return [];
  }

  async reservar(nova: pagamentos.proxypay.ReferenciaEmitida): Promise<pagamentos.proxypay.ReferenciaEmitida> {
    return this.#transaccao(this.#tenantId, async (bd) => {
      // A tranca antes do `INSERT`, que lê o estado da encomenda: ver a nota do
      // módulo, «a barreira com o cancelamento por prazo».
      await bd.query(pagamentos.SQL_TRANCAR_COBRANCA_DA_ENCOMENDA, [this.#orderId]);
      await bd.query(SQL_INSERIR_COBRANCA, [
        nova.chargeId,
        this.#tenantId,
        this.#orderId,
        nova.accountId,
        proxypay.ID_PROXYPAY_RPS,
        nova.referencia,
        nova.valor.toString(),
        nova.validoAte,
      ]);
      const ficou = _emitida((await bd.query(SQL_COBRANCA_DA_ENCOMENDA, [this.#orderId])).rows[0]);
      if (ficou === undefined) {
        // O `INSERT` não entrou e não há cobrança da encomenda. Ou a encomenda
        // já não está `criada` (o COM cancelou-a por prazo: recusa definitiva),
        // ou o conflito foi noutro índice (o mesmo número noutra cobrança da
        // conta): levanta, e a repetição pede outro número.
        const encomenda = (await bd.query(SQL_ENCOMENDA_A_COBRAR, [this.#orderId])).rows[0];
        if (encomenda === undefined || String(encomenda.estado) !== "criada") {
          throw new EncomendaFechada(this.#orderId);
        }
        throw new Error("a cobranca nao ficou gravada: o numero colide com outra cobranca da conta");
      }
      return ficou;
    });
  }
}

function _emitida(linha: Record<string, unknown> | undefined): pagamentos.proxypay.ReferenciaEmitida | undefined {
  if (linha === undefined || linha.referencia === null || linha.referencia === undefined) return undefined;
  return {
    chargeId: String(linha.id),
    accountId: String(linha.account_id),
    referencia: String(linha.referencia),
    validoAte: new Date(linha.valid_until as string | Date).toISOString(),
    valor: BigInt(String(linha.amount_minor)),
  };
}
