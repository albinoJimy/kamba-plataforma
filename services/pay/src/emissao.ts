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
 * confirmacao_dono   a encomenda espera pela loja, ou ela recusou-a: o `03` §7.3
 *                    proíbe a referência antes do «sim». Não é falha, e não se
 *                    alerta: quando a loja aceitar, o `order.owner_confirmed`
 *                    traz a cobrança outra vez aqui (KAM-432)
 * sem_conta          a loja não tem conta do facilitador que possa cobrar
 * tecto              sem nível de confiança, o valor acima do tecto, ou o pago e por
 *                    entregar acima do limite (KAM-676): o *trigger* recusaria o
 *                    INSERT depois do POST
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
 *
 * ## A conta manual (KAM-318)
 *
 * Sem conta do facilitador e com uma conta `manual` que possa cobrar, a
 * cobrança é a do `ManualProvider`: não há número a pedir nem a tornar pagável,
 * e a ordem encurta-se para três passos.
 *
 * ```text
 * 1. ManualProvider.createCharge  o M-2 (manual_max_minor) e o tecto de confiança
 * 2. INSERT payment_charges       sem referência, metodo 'manual' (transacção própria)
 * 3. referencia_emitida           iniciada -> emitida (transacção do consumo)
 * ```
 *
 * O facto do passo 3 é o mesmo da referência (decisão 2 do fundador, 2026-12-07):
 * o *ledger* escreve `<cobrança>#<tentativa>` no lugar do número, e o
 * `payment.reference_issued` sai com `provider = 'manual'`. Quem manda as
 * instruções ao cliente é o agente, lidas pelo COM; o `pay` não as lê.
 *
 * ## O meio que o cliente escolheu (KAM-400)
 *
 * A encomenda traz o `meio_pagamento`, e é ele que diz a conta e o `metodo`:
 *
 * ```text
 * multicaixa_express   a conta do facilitador   metodo 'referencia'
 * transferencia        a conta manual           metodo 'manual'
 * numerario_loja       a conta manual           metodo 'cod'
 * numerario_entrega    a conta manual           metodo 'cod'
 * nulo                 ninguém perguntou        a regra antiga: o facilitador ganha
 * ```
 *
 * Um meio sem a conta dele é a recusa `sem_conta`, e **nunca** o outro meio: cobrar por
 * onde o cliente não escolheu é o defeito que o ticket corrige. O numerário não tem
 * conta própria no *ledger* (`account_id` é obrigatório), e usa a manual.
 */

import { randomUUID } from "node:crypto";

import { ForaDoTectoDeConfiancaError } from "@kamba/core-ts/confianca";
import * as pagamentos from "@kamba/core-ts/pagamentos";

import {
  SQL_COBRANCA_DA_ENCOMENDA,
  SQL_COBRANCA_POR_ID,
  SQL_CONTA_DA_LOJA,
  SQL_ENCOMENDA_A_COBRAR,
  SQL_INSERIR_COBRANCA,
  SQL_TECTO_DA_LOJA,
  SQL_TECTO_MANUAL_DA_LOJA,
} from "./sql.ts";
import type { Sql } from "./worker.ts";

const { proxypay } = pagamentos;

/** Os meios que o cliente pode escolher (dicionário, KAM-400), e o `metodo` da cobrança de cada um. */
export const METODO_DO_MEIO = {
  transferencia: "manual",
  multicaixa_express: "referencia",
  numerario_loja: "cod",
  numerario_entrega: "cod",
} as const satisfies Readonly<Record<string, pagamentos.Metodo>>;
export type MeioDePagamento = keyof typeof METODO_DO_MEIO;

/**
 * A conta manual serve para este método? Uma loja nova tem-na vazia até o dono escrever o IBAN (KAM-595): cobrar uma
 * transferência por ela deixava o cliente sem saber para onde pagar. O numerário não pede instruções.
 */
export function servePara(metodo: pagamentos.Metodo, conta: Readonly<Record<string, unknown>>): boolean {
  return metodo === "cod" || conta["com_instrucoes"] === true;
}

/** O meio gravado na encomenda. Um valor que este serviço não conhece levanta: não se adivinha. */
export function meioDaEncomenda(encomenda: Readonly<Record<string, unknown>>): MeioDePagamento | null {
  const meio = encomenda.meio_pagamento;
  if (meio === null || meio === undefined) return null;
  if (!Object.hasOwn(METODO_DO_MEIO, String(meio))) throw new Error("meio de pagamento desconhecido");
  return String(meio) as MeioDePagamento;
}

/** A tentativa que substitui uma cobrança cancelada, com o prazo da primeira (KAM-400). */
export type Recomeco = { readonly tentativa: number; readonly validUntil: string };

/** A validade da referência em que a loja nada escolheu: 24 h (decisão 9A do KAM-277). */
export const VALIDADE_DA_REFERENCIA_MS = pagamentos.PRAZO_DE_OMISSAO_MIN * 60_000;

/** O fim das 72 h da encomenda (KAM-398): o COM recusa um prazo que passe daí (`SQL_CONFIRMAR`). */
export function tectoDoPrazo(encomenda: Readonly<Record<string, unknown>>): number {
  return new Date(encomenda.cobravel_desde as string | Date).getTime() + pagamentos.PRAZO_MAXIMO_MIN * 60_000;
}

/**
 * Até quando se pode pagar a primeira cobrança: o prazo que o COM gravou na encomenda, a contar
 * de agora, e nunca além das 72 h da criação (ou da aceitação da loja, KAM-432). Sem o tecto, uma loja com 72 h perdia todas as
 * encomendas: a cobrança nasce uns segundos depois delas, e o COM recusava o prazo.
 */
export function validadeDaPrimeira(encomenda: Readonly<Record<string, unknown>>, agora: number): string {
  const fim = agora + pagamentos.prazoDaLinhaMs(encomenda.prazo_reserva_min);
  return new Date(Math.min(fim, tectoDoPrazo(encomenda))).toISOString();
}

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
  | { readonly tipo: "emitida_manual"; readonly chargeId: string }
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
  recomeco?: Recomeco,
): Promise<ResultadoDaEmissao> {
  const agora = deps.agora ?? Date.now;
  const lido = await deps.transaccao(tenantId, async (bd) => {
    const encomenda = (await bd.query(SQL_ENCOMENDA_A_COBRAR, [orderId])).rows[0];
    const ultima = (await bd.query(SQL_COBRANCA_DA_ENCOMENDA, [orderId])).rows[0];
    // Num recomeço, a cobrança cancelada que ele substitui não se retoma.
    const cobranca =
      ultima !== undefined && recomeco !== undefined && Number(ultima.tentativa) < recomeco.tentativa ? undefined : ultima;
    const estados = [...pagamentos.ESTADOS_QUE_OCUPAM];
    const doFacilitador = (await bd.query(SQL_CONTA_DA_LOJA, [tenantId, proxypay.ID_PROXYPAY_RPS, estados])).rows[0];
    // Sem conta do facilitador, a manual (KAM-318). Uma cobrança já gravada
    // retoma pelo fornecedor dela, e não pelo que a loja tem agora.
    // Uma conta do facilitador `suspenso` (fraude, §7 do doc 04) não abre a
    // manual: a suspensão não se contorna (achado 5 da revisão adversarial).
    const suspensa =
      doFacilitador === undefined
        ? (await bd.query(SQL_CONTA_DA_LOJA, [tenantId, proxypay.ID_PROXYPAY_RPS, ["suspenso"]])).rows[0]
        : undefined;
    const meio = encomenda === undefined ? null : meioDaEncomenda(encomenda);
    const pelaManual = meio === null ? doFacilitador === undefined : METODO_DO_MEIO[meio] !== "referencia";
    const metodo = meio === null ? "manual" : METODO_DO_MEIO[meio];
    const manual =
      pelaManual && suspensa === undefined
        ? (await bd.query(SQL_CONTA_DA_LOJA, [tenantId, pagamentos.PROVIDER_MANUAL, estados])).rows[0]
        : undefined;
    const contaManual = manual !== undefined && servePara(metodo, manual) ? manual : undefined;
    const tecto = (
      await bd.query(SQL_TECTO_DA_LOJA, [tenantId, metodo === "cod", String(encomenda?.total_minor ?? 0), orderId])
    ).rows[0];
    // Uma cobrança a meio retoma pelo fornecedor dela, seja qual for o meio de agora.
    const aRetomar = cobranca !== undefined && String(cobranca.provider) === proxypay.ID_PROXYPAY_RPS;
    const conta = pelaManual && !aRetomar ? undefined : doFacilitador;
    return { encomenda, cobranca, conta, contaManual, tecto, metodo };
  });
  if (lido.encomenda === undefined) {
    // O `order.created` sai na transacção do `INSERT` na `orders_mirror`: uma
    // encomenda que não se vê é RLS ou base errada, e não um caso de negócio.
    throw new Error("a encomenda do order.created nao se ve no tenant do envelope");
  }
  // Só se cobra a que não espera pela loja, ou a que ela já aceitou (KAM-432).
  if (!["nao_aplicavel", "confirmada"].includes(String(lido.encomenda.confirmacao_dono))) {
    return { tipo: "recusada", motivo: "confirmacao_dono" };
  }
  if (lido.cobranca !== undefined && String(lido.cobranca.estado) !== "iniciada") {
    return { tipo: "ja_emitida", chargeId: String(lido.cobranca.id) };
  }
  // Sem cobrança, só uma encomenda `criada` se cobra (KAM-289): uma cancelada
  // pelo COM por prazo, ou num estado a que já não chega referência, não. Com
  // cobrança `iniciada` retoma-se sempre, mesmo que o cliente já a tenha cancelado
  // (KAM-399): só uma `emitida` se anula, e o `order.cancelled` repete-se até lá.
  if (lido.cobranca === undefined && !_podeCobrar(String(lido.encomenda.estado), recomeco)) {
    return { tipo: "recusada", motivo: "encomenda_fechada" };
  }
  const total = BigInt(String(lido.encomenda.total_minor));
  const tectoGravado =
    lido.tecto === undefined || lido.tecto.tecto_pedido_minor === null ? null : BigInt(String(lido.tecto.tecto_pedido_minor));
  const cobrancaManual = lido.cobranca !== undefined && String(lido.cobranca.provider) === pagamentos.PROVIDER_MANUAL;
  if (cobrancaManual || (lido.cobranca === undefined && lido.conta === undefined && lido.contaManual !== undefined)) {
    return emitirManual(bdDoConsumo, tenantId, orderId, deps, {
      encomenda: lido.encomenda,
      cobranca: lido.cobranca,
      conta: lido.contaManual,
      total,
      tectoGravado,
      metodo: lido.metodo === "cod" ? "cod" : "manual",
      recomeco,
    });
  }
  if (lido.conta === undefined) return { tipo: "recusada", motivo: "sem_conta" };
  if (lido.cobranca === undefined && (tectoGravado === null || total > tectoGravado)) {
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
      ? (recomeco?.validUntil ?? validadeDaPrimeira(lido.encomenda, agora()))
      : new Date(lido.cobranca.valid_until as string | Date).toISOString();
  const referencias = new ReferenciasDaEncomenda(deps.transaccao, tenantId, orderId, recomeco?.tentativa);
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
  await _referenciaEmitida(bdDoConsumo, chargeId, accountId, total);
  return { tipo: "emitida", chargeId, referencia: resultado.referencia };
}

/** Uma primeira cobrança só entra sobre a `criada`; a que substitui outra, também em `aguarda_pagamento`. */
function _podeCobrar(estado: string, recomeco: Recomeco | undefined): boolean {
  return estado === "criada" || (recomeco !== undefined && recomeco.tentativa > 1 && estado === "aguarda_pagamento");
}

/** O facto `iniciada -> emitida`, na transacção do consumo. O mesmo nos dois caminhos. */
async function _referenciaEmitida(bd: Sql, chargeId: string, accountId: string, total: bigint): Promise<void> {
  await bd.query(pagamentos.SQL_APPEND_PAYMENT_EVENT, [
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
}

type LidoDaManual = {
  readonly encomenda: Record<string, unknown>;
  readonly cobranca: Record<string, unknown> | undefined;
  readonly conta: Record<string, unknown> | undefined;
  readonly total: bigint;
  readonly tectoGravado: bigint | null;
  /** `cod` é o numerário, que só existe quando a loja o activou (KAM-400). */
  readonly metodo: "manual" | "cod";
  readonly recomeco: Recomeco | undefined;
};

/**
 * A cobrança da conta manual (KAM-318): ver «A conta manual» na nota do módulo.
 *
 * Uma cobrança manual já gravada e ainda `iniciada` retoma só com o facto: não
 * há nada fora da base a repetir. Sem ela, o `createCharge` decide antes do
 * `INSERT`, e um `REJECTED` (o M-2, o tecto de confiança) é a recusa definitiva
 * `tecto`, como o tecto da referência.
 */
async function emitirManual(
  bdDoConsumo: Sql,
  tenantId: string,
  orderId: string,
  deps: DependenciasDaEmissao,
  lido: LidoDaManual,
): Promise<ResultadoDaEmissao> {
  if (lido.cobranca !== undefined) {
    const chargeId = String(lido.cobranca.id);
    await _referenciaEmitida(bdDoConsumo, chargeId, String(lido.cobranca.account_id), lido.total);
    return { tipo: "emitida_manual", chargeId };
  }
  if (lido.conta === undefined) return { tipo: "recusada", motivo: "sem_conta" };
  const accountId = String(lido.conta.id);
  const chargeId = (deps.gerarId ?? randomUUID)();
  const validUntil = lido.recomeco?.validUntil ?? validadeDaPrimeira(lido.encomenda, (deps.agora ?? Date.now)());
  const tecto = lido.tectoGravado;
  const adaptador = new pagamentos.ManualProvider({
    limites: {
      limitesDoManual: async (t) => {
        const linha = await deps.transaccao(t, async (bd) => (await bd.query(SQL_TECTO_MANUAL_DA_LOJA, [t])).rows[0]);
        const max = linha?.manual_max_minor;
        // O opt-in do `cod` (ADR-016) é a definição da loja, que o COM leu ao gravar o
        // meio na encomenda (KAM-400): sem meio de numerário, continua desligado.
        return {
          manualMaxMinor: max === null || max === undefined ? null : BigInt(String(max)),
          codActivado: lido.metodo === "cod",
        };
      },
    },
    // shortcut: o `pay` não lê as instruções (são o IBAN do dono, fora das colunas
    // do papel); quem as manda ao cliente é o agente, pelo COM. Se o `pay` vier a
    // precisar do texto, a coluna entra numa revisão com o porquê.
    instrucoes: { instrucoesDaConta: async () => "" },
    // O tecto gravado, que é o que o *trigger* `payment_charges_dentro_do_tecto` compara.
    confianca: {
      assertWithinTrustCeiling: async (_t, valor) => {
        if (tecto === null) throw new ForaDoTectoDeConfiancaError("sem_nivel");
        if (valor > tecto) throw new ForaDoTectoDeConfiancaError("acima_do_tecto");
      },
    },
  });
  try {
    await adaptador.createCharge({
      chargeId,
      tenantId,
      accountId,
      numeroPublico: String(lido.encomenda.numero_publico),
      amount: lido.total,
      currency: "AOA",
      metodo: lido.metodo,
      validUntil,
      customFields: { charge: chargeId },
    });
  } catch (erro) {
    if (erro instanceof pagamentos.ProviderError && erro.codigo === "REJECTED") return { tipo: "recusada", motivo: "tecto" };
    throw erro;
  }
  const gravada = await deps.transaccao(tenantId, async (bd) => {
    await bd.query(pagamentos.SQL_TRANCAR_COBRANCA_DA_ENCOMENDA, [orderId]);
    await bd.query(SQL_INSERIR_COBRANCA, [
      chargeId,
      tenantId,
      orderId,
      accountId,
      pagamentos.PROVIDER_MANUAL,
      null,
      lido.total.toString(),
      validUntil,
      lido.metodo,
      lido.recomeco?.tentativa ?? 1,
    ]);
    return (await bd.query(SQL_COBRANCA_DA_ENCOMENDA, [orderId])).rows[0];
  });
  if (gravada === undefined || Number(gravada.tentativa) < (lido.recomeco?.tentativa ?? 1)) {
    return { tipo: "recusada", motivo: "encomenda_fechada" };
  }
  if (String(gravada.id) !== chargeId) {
    // Outra entrega gravou primeiro. Se é manual, retoma pela dela; se é de outro
    // fornecedor, levanta, e a repetição do evento lê-a pelo caminho dela.
    if (String(gravada.provider) !== pagamentos.PROVIDER_MANUAL) {
      throw new Error("a encomenda ja tem uma cobranca de outro fornecedor");
    }
    // Já emitida por essa entrega: o facto está escrito (achado 9 da revisão).
    if (String(gravada.estado) !== "iniciada") return { tipo: "ja_emitida", chargeId: String(gravada.id) };
    return emitirManual(bdDoConsumo, tenantId, orderId, deps, { ...lido, cobranca: gravada });
  }
  await _referenciaEmitida(bdDoConsumo, chargeId, accountId, lido.total);
  return { tipo: "emitida_manual", chargeId };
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
  readonly #tentativa: number;

  constructor(transaccao: TransaccaoDeTenant, tenantId: string, orderId: string, tentativa = 1) {
    this.#tentativa = tentativa;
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
        "referencia",
        this.#tentativa,
      ]);
      const ultima = (await bd.query(SQL_COBRANCA_DA_ENCOMENDA, [this.#orderId])).rows[0];
      // A cancelada que esta ia substituir não é a que ficou.
      const ficou = ultima !== undefined && Number(ultima.tentativa) < this.#tentativa ? undefined : _emitida(ultima);
      if (ficou === undefined) {
        // O `INSERT` não entrou e não há cobrança da encomenda. Ou a encomenda
        // já não está `criada` (o COM cancelou-a por prazo: recusa definitiva),
        // ou o conflito foi noutro índice (o mesmo número noutra cobrança da
        // conta): levanta, e a repetição pede outro número.
        const encomenda = (await bd.query(SQL_ENCOMENDA_A_COBRAR, [this.#orderId])).rows[0];
        const aberta = this.#tentativa > 1 ? ["criada", "aguarda_pagamento"] : ["criada"];
        if (encomenda === undefined || !aberta.includes(String(encomenda.estado))) {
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
