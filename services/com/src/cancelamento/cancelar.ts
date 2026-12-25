/**
 * O cliente cancela uma encomenda (KAM-399), na transacção de quem chama.
 *
 * ```text
 * criada, aguarda_pagamento   cancelada + reserva libertada + order.cancelled (cliente_desiste)
 * paga                        um pedido à loja, ou o reembolso se a regra dela o aceita
 * o resto                     recusa, com o motivo
 * ```
 *
 * **A cobrança não se toca aqui.** Quem a anula é o serviço de pagamentos, ao ler o evento, e
 * repete se o facilitador não responder: a encomenda fica cancelada na mesma.
 *
 * Quem já disse que pagou (`pendente_confirmacao`), ou de quem a loja já recebeu uma parte, não
 * cancela sozinho: há dinheiro a caminho, e o *ledger* não anula essa cobrança. Fala com a loja.
 *
 * Uma que saiu para entrega, ou que já se entregou, também não, mesmo por pagar (KAM-408): o estado
 * da encomenda não o diz em dinheiro na entrega, e o estafeta está a caminho.
 *
 * A primeira tranca é a da cobrança, a mesma da emissão e da mudança de meio: sem ela, uma
 * cobrança que estivesse a nascer ficava por pagar numa encomenda cancelada.
 */

import { ENCOMENDAS_CANCELAR_PAGA, lerDefinicoes } from "@kamba/core-ts/definicoes";
import { SQL_TRANCAR_COBRANCA_DA_ENCOMENDA } from "@kamba/core-ts/pagamentos";

import { EMISSOES, emitir, payloadDeCancelamento } from "../orders/eventos.ts";
import { transition, type Encomendas } from "../orders/transition.ts";
import type { OrderState } from "../port/index.ts";
import { releaseReservation } from "../reservations/reserve.ts";
import {
  SQL_ACEITAR_O_ABERTO,
  SQL_CAUSA_DO_ESTADO,
  SQL_ENCOMENDA_A_CANCELAR,
  SUFIXO_DO_PEDIDO,
  TABELA_DOS_PEDIDOS,
} from "./consultas.ts";
import {
  CAUSA_ACEITE,
  CAUSA_DO_CLIENTE,
  CAUSA_PELA_REGRA,
  type QuemCancela,
  type RecusaDoCancelamento,
  type RespostaDoCancelamento,
} from "./contrato.ts";

type Linha = Readonly<Record<string, unknown>>;

/** Levanta para desfazer a transacção: ou se cancela tudo, ou nada. */
export class CancelamentoPorFazer extends Error {
  constructor(orderId: string, porque: string) {
    super(`a encomenda ${orderId} nao se cancelou (${porque})`);
    this.name = "CancelamentoPorFazer";
  }
}

/** O `decidido_por` de um pedido que a regra da loja aceitou, sem ninguém o abrir. */
const DECIDIDO_PELA_REGRA = "regra_da_loja";

const POR_PAGAR: readonly string[] = ["criada", "aguarda_pagamento"];

const RECUSA_POR_ESTADO: Readonly<Partial<Record<OrderState, RecusaDoCancelamento>>> = {
  pendente_confirmacao: "em_verificacao",
  em_entrega: "em_entrega",
  entregue: "entregue",
  expirada: "expirada",
};

/** A entrega prende a encomenda, qualquer que seja o estado dela (KAM-408). */
const RECUSA_POR_ENTREGA: Readonly<Record<string, RecusaDoCancelamento>> = {
  em_transito: "em_entrega",
  entregue: "entregue",
};

/** O que a leitura diz antes de se pedir nada. Quem decide é o `cancelar`, com a encomenda trancada. */
export function quemCancela(encomenda: {
  readonly estado: string;
  readonly cancelamentoPedido?: string | undefined;
  readonly entregaEstado?: string | undefined;
  readonly pagamento?: { readonly situacao: string; readonly recebidoMinor: bigint } | undefined;
}): QuemCancela | null {
  if (RECUSA_POR_ENTREGA[encomenda.entregaEstado ?? ""] !== undefined) return null;
  if (encomenda.estado === "paga") return encomenda.cancelamentoPedido === undefined ? "loja" : "pedido";
  if (!POR_PAGAR.includes(encomenda.estado)) return null;
  const { pagamento } = encomenda;
  return pagamento !== undefined && (pagamento.situacao === "em_verificacao" || pagamento.recebidoMinor > 0n)
    ? null
    : "cliente";
}

async function transitar(e: Encomendas, linha: Linha, para: OrderState, causa: string): Promise<void> {
  const t = await transition(e, {
    orderId: String(linha["id"]),
    para,
    expectedVersion: Number(linha["version"]),
    causa: { causa },
  });
  if (t.tipo !== "ok") throw new CancelamentoPorFazer(String(linha["id"]), t.tipo === "erro" ? t.erro : t.tipo);
}

/** `null` quando a encomenda não existe, ou é de outro cliente. */
export async function cancelar(e: Encomendas, orderId: string, contactId: string): Promise<RespostaDoCancelamento | null> {
  await e.emitir.query(SQL_TRANCAR_COBRANCA_DA_ENCOMENDA, [orderId]);
  const [linha] = await e.repo.noTenant(SQL_ENCOMENDA_A_CANCELAR, [orderId, contactId]);
  if (linha === undefined) return null;
  const dela = {
    numeroPublico: String(linha["numero_publico"]),
    totalMinor: BigInt(String(linha["total_minor"])),
    currency: String(linha["currency"]),
  };
  const recusar = (motivo: RecusaDoCancelamento): RespostaDoCancelamento => ({ feito: false, motivo, ...dela });
  const estado = String(linha["estado"]) as OrderState;

  const presa = RECUSA_POR_ENTREGA[String(linha["entrega_estado"])];
  if (presa !== undefined && (estado === "paga" || POR_PAGAR.includes(estado))) return recusar(presa);
  if (POR_PAGAR.includes(estado)) {
    if (linha["cobranca_estado"] === "pendente_confirmacao") return recusar("em_verificacao");
    if (linha["cobranca_com_recebido"] === true) return recusar("com_recebido");
    await transitar(e, linha, "cancelada", CAUSA_DO_CLIENTE);
    const libertadas = await releaseReservation(
      { repo: e.repo, ...(e.agora === undefined ? {} : { agora: e.agora }) },
      orderId,
      "cancelada",
    );
    if (libertadas.tipo === "erro") throw new CancelamentoPorFazer(orderId, libertadas.erro);
    return { feito: true, desfecho: "cancelada", ...dela };
  }
  if (estado === "paga") {
    if (await aRegraAceita(e, linha["preparacao"])) {
      const [aberto] = await e.repo.noTenant(SQL_ACEITAR_O_ABERTO, [orderId, DECIDIDO_PELA_REGRA]);
      const [novo] = aberto !== undefined ? [aberto] : await e.repo.inserirNoTenant({
        tabela: TABELA_DOS_PEDIDOS,
        valores: {
          order_id: orderId,
          decisao: "aceite",
          decidido_at: (e.agora?.() ?? new Date()).toISOString(),
          decidido_por: DECIDIDO_PELA_REGRA,
        },
        sufixo: "RETURNING id",
      });
      await transitar({ ...e, reembolsoPelaRegra: true }, linha, "reembolso_pendente", CAUSA_PELA_REGRA);
      await avisar(e, orderId, "cancelamento_pela_regra", novo);
      return { feito: true, desfecho: "reembolso", ...dela };
    }
    const [pedido] = await e.repo.inserirNoTenant({
      tabela: TABELA_DOS_PEDIDOS,
      valores: { order_id: orderId },
      sufixo: SUFIXO_DO_PEDIDO,
    });
    // O segundo toque encontra o primeiro pedido, e a loja não o ouve outra vez.
    if (pedido !== undefined) await avisar(e, orderId, "cancelamento_pedido", pedido);
    return { feito: true, desfecho: "pedido", ...dela };
  }
  // O segundo toque: já se cancelou, e a resposta é a mesma. Uma que a loja recusou, ou que caducou
  // sem referência, não foi o cliente que a cancelou, e isso diz-se de outra forma.
  if (estado === "cancelada" || estado === "reembolso_pendente") {
    const causa = (await e.repo.noTenant(SQL_CAUSA_DO_ESTADO, [orderId]))[0]?.["causa"];
    if (causa === CAUSA_DO_CLIENTE) return { feito: true, desfecho: "cancelada", ...dela };
    if (causa === CAUSA_PELA_REGRA || causa === CAUSA_ACEITE) return { feito: true, desfecho: "reembolso", ...dela };
  }
  return recusar(RECUSA_POR_ESTADO[estado] ?? "outra");
}

/** A loja aceita sempre o cancelamento de uma paga que ainda não está pronta? Desligado por omissão. */
async function aRegraAceita(e: Encomendas, preparacao: unknown): Promise<boolean> {
  if ((preparacao ?? "em_preparacao") !== "em_preparacao") return false;
  const [regra] = await lerDefinicoes(e.emitir, e.ctx.tenantId, [ENCOMENDAS_CANCELAR_PAGA]);
  return regra?.valor === true;
}

export async function avisar(
  e: Encomendas,
  orderId: string,
  excepcao: Parameters<typeof payloadDeCancelamento>[1],
  pedido: Linha | undefined,
): Promise<void> {
  await emitir(e.emitir, e.ctx.tenantId, {
    ...EMISSOES.cancelamento,
    orderId,
    payload: payloadDeCancelamento(orderId, excepcao, String(pedido?.["id"])),
  });
}
