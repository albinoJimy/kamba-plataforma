/**
 * Os cinco eventos de encomenda, pelo outbox (critério 8).
 *
 * O envelope **constrói-se em SQL** (`platform.evt_emitir`), como em todos os
 * produtores deste repositório: não há construtor de envelope em TypeScript, de
 * propósito, para não haver duas fontes para a mesma forma (KAM-005, ADR-009).
 * A emissão corre **na transacção de quem chama** — a transição e o evento
 * entram ou não entram juntos, que é o que faz do outbox um outbox e não um
 * segundo sistema a precisar de reconciliação.
 *
 * `validarPayload` corre **antes** do SQL: o `evt_emitir` não valida contra o
 * catálogo de contratos (aceita qualquer `p_tipo`, incluindo um que não exista),
 * e um payload errado entrava no outbox e só falhava no consumidor, do outro
 * lado da fila.
 *
 * ## Nenhum payload leva PII, e o contrato impõe-o
 *
 * Os cinco contratos têm `additionalProperties: false`, pelo que o conjunto de
 * campos é fechado por máquina e não por revisão. O `order.created` leva
 * `contact_id` — que é um identificador pseudonimizado e **não** um telefone
 * (ADR-010; o telefone vive cifrado em `contact_endpoints`) —, e os cinco
 * exemplos publicados declaram `classe_pii: "P0"`. Nenhum leva nome, morada,
 * texto de mensagem ou `msisdn`: os sete nomes que o *lint* do §7.3 proíbe não
 * aparecem em contrato nenhum.
 *
 * ## O `lines_snapshot` **projecta-se** e não se despeja
 *
 * O `payload.linhas` do `order.created` fecha cada item em `{sku, qty,
 * preco_minor}` com `additionalProperties: false`. O `lines_snapshot` da coluna
 * tem mais — `nome`, `preco_tipo`, `origem_preco` (§5.4) —, e despejá-lo tal e
 * qual era um envelope recusado pelo `validarPayload`. Projecta-se, e o `nome`
 * fica de fora também por uma segunda razão: é texto que o dono escreveu, e um
 * evento não é sítio para texto livre.
 */

import { validarPayload } from "@kamba/core-ts/eventos";

import type { ExcepcaoDoCancelamento } from "../cancelamento/contrato.ts";
import {
  AGREGADO_ORDER,
  CLASSE_PII_ENCOMENDA,
  FINALIDADES_ENCOMENDA,
  TIPO_CANCELLED,
  TIPO_CREATED,
  TIPO_DELIVERED,
  TIPO_DELIVERY_CHANGED,
  TIPO_EXPIRED,
  TIPO_EXCEPTION,
  TIPO_PAID,
  TIPO_OWNER_CONFIRMED,
  TIPO_PAYMENT_METHOD_CHANGED,
  TIPO_PREPARATION_CHANGED,
  TIPO_REFUND_REQUESTED,
  TIPO_REFUND_RESOLVED,
  VERSAO_CANCELLED,
  VERSAO_CREATED,
  VERSAO_DELIVERED,
  VERSAO_DELIVERY_CHANGED,
  VERSAO_EXCEPTION,
  VERSAO_EXCEPTION_DA_FALTA,
  VERSAO_EXCEPTION_DA_GESTAO,
  VERSAO_EXCEPTION_DO_CANCELAMENTO,
  VERSAO_EXPIRED,
  VERSAO_PAID,
  VERSAO_OWNER_CONFIRMED,
  VERSAO_PAYMENT_METHOD_CHANGED,
  VERSAO_PREPARATION_CHANGED,
  VERSAO_REFUND_REQUESTED,
  VERSAO_REFUND_REQUESTED_DA_CORRECCAO,
  VERSAO_REFUND_RESOLVED,
  type ClienteSql,
  type Excepcao,
  type LinhaDaEncomenda,
  type MotivoDeReembolso,
} from "./contrato.ts";
import { SQL_EMITIR } from "./consultas.ts";

/** O que se emite, já pronto para o `evt_emitir`. */
interface Emissao {
  readonly tipo: string;
  readonly versao: number;
  readonly orderId: string;
  readonly payload: Readonly<Record<string, unknown>>;
}

/**
 * Um `bigint` como `number`, ou lança.
 *
 * A mesma função do `produtos/eventos.ts`, e pela mesma razão: o
 * `JSON.stringify` **lança** `TypeError` sobre um `bigint` e os contratos
 * declaram os campos de dinheiro `integer`. A conversão é segura porque o
 * `Number.MAX_SAFE_INTEGER` são ~90 mil bilhões de kwanzas — mas «é seguro na
 * prática» não é uma propriedade, pelo que se verifica.
 */
export function emInteiroSeguro(valor: bigint, onde: string): number {
  if (valor > BigInt(Number.MAX_SAFE_INTEGER)) {
    throw new RangeError(
      `${onde} acima de Number.MAX_SAFE_INTEGER (${valor}): o contrato do ` +
        "evento declara o campo `integer` e o JSON.stringify lanca sobre um " +
        "bigint, pelo que o payload tem de o converter — e a conversao perdia " +
        "precisao em silencio acima deste tecto (KAM-044)",
    );
  }
  return Number(valor);
}

/** As linhas do `lines_snapshot` projectadas para o payload. Ver a nota acima. */
export function linhasDoPayload(
  linhas: readonly LinhaDaEncomenda[],
): readonly Record<string, unknown>[] {
  return linhas.map((linha) => ({
    sku: linha.sku,
    qty: linha.qty,
    preco_minor: emInteiroSeguro(linha.precoMinor, `preco_minor de ${linha.sku}`),
  }));
}

/** O payload de `order.created`. */
export function payloadDeCriada(
  orderId: string,
  contactId: string,
  numeroPublico: string,
  origem: string,
  totalMinor: bigint,
  currency: string,
  entregaModo: string,
  linhas: readonly LinhaDaEncomenda[],
  expiraAt: string | null,
): Record<string, unknown> {
  const payload: Record<string, unknown> = {
    order_id: orderId,
    contact_id: contactId,
    numero_publico: numeroPublico,
    origem,
    total_minor: emInteiroSeguro(totalMinor, `total_minor de ${orderId}`),
    currency,
    entrega_modo: entregaModo,
    linhas: linhasDoPayload(linhas),
  };
  // **Ausente e não nulo** quando a encomenda ainda não tem reserva: o contrato
  // tem `expira_at` em `properties` e não em `required`, e um `null` afirmava um
  // instante cujo valor é nulo em vez de não haver instante. É a mesma distinção
  // que o `preco_minor` do `catalog.price_changed` faz no KAM-043.
  if (expiraAt !== null) payload["expira_at"] = expiraAt;
  return payload;
}

/**
 * O payload de `order.paid`.
 *
 * O campo é `valor_minor` e **não** `total_minor`, que é o nome do
 * `order.created`: é o contrato publicado que o diz, e os dois nomes estão no
 * dicionário §3.5. Escrever `total_minor` aqui era um envelope recusado.
 */
export function payloadDePaga(
  orderId: string,
  valorMinor: bigint,
  currency: string,
  pagaVia: string,
): Record<string, unknown> {
  return {
    order_id: orderId,
    valor_minor: emInteiroSeguro(valorMinor, `valor_minor de ${orderId}`),
    currency,
    paga_via: pagaVia,
  };
}

/**
 * O payload de `order.expired`.
 *
 * O `expira_at` é **obrigatório** no contrato, e é por isso que expirar uma
 * encomenda sem `expira_at` na linha é um erro deste módulo e não um envelope
 * inválido descoberto no consumidor.
 */
export function payloadDeExpirada(
  orderId: string,
  expiraAt: string,
): Record<string, unknown> {
  return { order_id: orderId, expira_at: expiraAt };
}

/**
 * O payload de `order.cancelled`.
 *
 * O campo é `motivo` e a coluna do registo chama-se `causa`: é a tradução que o
 * dicionário §3.5 fixa por escrito («o `motivo` é o nome de evento para a razão
 * de uma transição: a coluna do registo de estados chama-lhe causa, e em evento
 * esse nome colidia com `causa_id`, que é outra coisa»).
 */
export function payloadDeCancelada(
  orderId: string,
  motivo: string,
): Record<string, unknown> {
  return { order_id: orderId, motivo };
}

/** O payload de `order.delivered`. */
export function payloadDeEntregue(
  orderId: string,
  entregaConfirmadaPor: string,
): Record<string, unknown> {
  return { order_id: orderId, entrega_confirmada_por: entregaConfirmadaPor };
}

/**
 * O payload de `order.exception` (KAM-050).
 *
 * Três campos e nenhum de texto livre. O `evento_pagamento_id` é o `id` do
 * `payment.*` que causou a excepção, e é o que deixa ops ir do alerta ao
 * pagamento no *ledger* sem adivinhar qual dos dois de um duplicado é o
 * segundo. É um identificador de evento, não de pessoa.
 */
export function payloadDeExcepcao(
  orderId: string,
  excepcao: Excepcao,
  eventoPagamentoId: string,
): Record<string, unknown> {
  return {
    order_id: orderId,
    excepcao,
    evento_pagamento_id: eventoPagamentoId,
  };
}

/**
 * O payload de `order.refund_requested` (KAM-050).
 *
 * O `valor_minor` é **o do dinheiro a devolver**, e não o total da encomenda,
 * quando os dois diferem: nas regras 3 e 4 do §6.6 é o valor do pagamento que
 * chegou a mais; nas arestas para `reembolso_pendente` é o total, que é o que o
 * cliente pagou. Nenhum dos dois é movido pela plataforma (ADR-004): este
 * evento **pede** o caso, e quem devolve é a PME, a partir da conta dela.
 */
export function payloadDeReembolsoPedido(
  orderId: string,
  motivo: MotivoDeReembolso,
  valorMinor: bigint,
  currency: string,
): Record<string, unknown> {
  return {
    order_id: orderId,
    motivo,
    valor_minor: emInteiroSeguro(valorMinor, `valor_minor de ${orderId}`),
    currency,
  };
}

/** O payload de `order.payment_method_changed` (KAM-400). Quem o consome relê a encomenda. */
export function payloadDeMeioMudado(orderId: string, meio: string): Record<string, unknown> {
  return { order_id: orderId, meio };
}

/** O payload de `order.owner_confirmed` (KAM-432). Quem o consome relê a encomenda. */
export function payloadDeAceitePelaLoja(orderId: string): Record<string, unknown> {
  return { order_id: orderId };
}

/** O `payload` do `order.exception` de um artigo em falta (KAM-406). As linhas leem-se do COM. */
export function payloadDeArtigoEmFalta(orderId: string, faltaId: string): Record<string, unknown> {
  return { order_id: orderId, excepcao: "artigo_em_falta", falta_id: faltaId };
}

/** O `payload` do `order.exception` de um cancelamento pedido ou decidido (KAM-399). */
export function payloadDeCancelamento(
  orderId: string,
  excepcao: ExcepcaoDoCancelamento,
  cancelamentoId: string,
): Record<string, unknown> {
  return { order_id: orderId, excepcao, cancelamento_id: cancelamentoId };
}

/** O `payload` do `order.exception` de uma versão nova à espera do cliente (KAM-411). Lê-se do COM. */
export function payloadDeCorreccaoProposta(orderId: string, correccaoId: string): Record<string, unknown> {
  return { order_id: orderId, excepcao: "correccao_proposta", correccao_id: correccaoId };
}

/** O `payload` do `order.exception` de um prazo que a loja prolongou (KAM-411). A data lê-se do COM. */
export function payloadDePrazoProlongado(orderId: string): Record<string, unknown> {
  return { order_id: orderId, excepcao: "prazo_prolongado" };
}

/** O `payload` do `order.preparation_changed` (KAM-406). */
export function payloadDePreparacao(orderId: string, preparacao: string, causa: string): Record<string, unknown> {
  return { order_id: orderId, preparacao, causa };
}

/** O `payload` do `order.delivery_changed` (KAM-408). A versão diz a quem o consome se ainda é a última. */
export function payloadDeEntrega(orderId: string, entrega: string, version: number): Record<string, unknown> {
  return { order_id: orderId, entrega, entrega_version: version };
}

/**
 * O payload de `order.refund_resolved` (KAM-404): qual o caso e como acabou.
 *
 * Quem o consome volta a ler a decisão na base: o `desfecho` daqui serve para o
 * registo e para quem conta, e não para fechar o caso.
 */
export function payloadDeReembolsoResolvido(
  orderId: string,
  casoId: string,
  desfecho: "reembolsado" | "credito" | "engano",
): Record<string, unknown> {
  return { order_id: orderId, refund_case_id: casoId, desfecho };
}

/**
 * Emite um evento e devolve o `event_id`.
 *
 * O `agregado.tipo` é `order` nos cinco (é `const` em todos os contratos) e o
 * `agregado.id` é o `order_id`: é por esse par que o `evt_agregado_seq` dá a
 * sequência, pelo que a linhagem de uma encomenda é a dela e de mais nenhuma.
 */
export async function emitir(
  cliente: ClienteSql,
  tenantId: string,
  emissao: Emissao,
): Promise<string> {
  validarPayload(emissao.tipo, emissao.versao, emissao.payload);
  const { rows } = await cliente.query(SQL_EMITIR, [
    emissao.tipo,
    emissao.versao,
    tenantId,
    AGREGADO_ORDER,
    emissao.orderId,
    JSON.stringify(emissao.payload),
    CLASSE_PII_ENCOMENDA,
    [...FINALIDADES_ENCOMENDA],
  ]);
  const id = rows[0]?.["event_id"];
  if (typeof id !== "string") {
    throw new Error(
      `platform.evt_emitir nao devolveu um event_id para ${emissao.tipo}: a ` +
        "transicao ficou escrita e o evento nao, o que e exactamente o que o " +
        "outbox existe para impedir (KAM-044, criterio 2)",
    );
  }
  return id;
}

/** O tipo e a versão de cada um dos oito, para quem emite. */
export const EMISSOES = {
  criada: { tipo: TIPO_CREATED, versao: VERSAO_CREATED },
  paga: { tipo: TIPO_PAID, versao: VERSAO_PAID },
  expirada: { tipo: TIPO_EXPIRED, versao: VERSAO_EXPIRED },
  cancelada: { tipo: TIPO_CANCELLED, versao: VERSAO_CANCELLED },
  entregue: { tipo: TIPO_DELIVERED, versao: VERSAO_DELIVERED },
  excepcao: { tipo: TIPO_EXCEPTION, versao: VERSAO_EXCEPTION },
  reembolso: { tipo: TIPO_REFUND_REQUESTED, versao: VERSAO_REFUND_REQUESTED },
  reembolsoResolvido: { tipo: TIPO_REFUND_RESOLVED, versao: VERSAO_REFUND_RESOLVED },
  artigoEmFalta: { tipo: TIPO_EXCEPTION, versao: VERSAO_EXCEPTION_DA_FALTA },
  cancelamento: { tipo: TIPO_EXCEPTION, versao: VERSAO_EXCEPTION_DO_CANCELAMENTO },
  correccao: { tipo: TIPO_EXCEPTION, versao: VERSAO_EXCEPTION_DA_GESTAO },
  prazo: { tipo: TIPO_EXCEPTION, versao: VERSAO_EXCEPTION_DA_GESTAO },
  reembolsoDaCorreccao: { tipo: TIPO_REFUND_REQUESTED, versao: VERSAO_REFUND_REQUESTED_DA_CORRECCAO },
  preparacao: { tipo: TIPO_PREPARATION_CHANGED, versao: VERSAO_PREPARATION_CHANGED },
  entrega: { tipo: TIPO_DELIVERY_CHANGED, versao: VERSAO_DELIVERY_CHANGED },
  aceite: { tipo: TIPO_OWNER_CONFIRMED, versao: VERSAO_OWNER_CONFIRMED },
  meioMudado: { tipo: TIPO_PAYMENT_METHOD_CHANGED, versao: VERSAO_PAYMENT_METHOD_CHANGED },
} as const;
