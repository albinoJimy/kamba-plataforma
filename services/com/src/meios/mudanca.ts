/**
 * O cliente muda de meio de pagamento depois de a encomenda existir (KAM-400).
 *
 * ```text
 * mudarMeio(e, oferecidos, { orderId, contactId })         só lê: o meio de agora e os que há
 * mudarMeio(e, oferecidos, { orderId, contactId, meio })   grava e emite order.payment_method_changed
 * ```
 *
 * **O COM grava a escolha e não toca na cobrança.** Quem anula a primeira e emite a
 * segunda é o serviço de pagamentos, ao ler o evento: é ele que sabe apagar a referência
 * no facilitador e confirmar que ninguém a pagou entretanto.
 *
 * A tranca é a da cobrança da encomenda (`SQL_TRANCAR_COBRANCA_DA_ENCOMENDA`), a mesma
 * que a emissão e o cancelamento por prazo tomam: sem ela, dois toques seguidos liam o
 * mesmo meio e emitiam dois eventos iguais, ou gravava-se numa encomenda a ser cancelada.
 *
 * **Pedir o meio que a encomenda já tem emite outra vez, se a cobrança não o acompanha**: o
 * serviço de pagamentos pode ter recusado a mudança, ou falhado até à DLQ, e sem isto a
 * encomenda ficava com um meio e a cobrança com outro para sempre. O evento lê-se do estado,
 * e repeti-lo não faz nada a uma cobrança que já esteja certa.
 *
 * Não se muda depois de o cliente dizer que pagou (`pendente_confirmacao`): há dinheiro
 * talvez a caminho, e o dono tem um pedido de confirmação na mão. Fecha-se primeiro esse.
 * Nem com ela a caminho ou já entregue (KAM-408): quem leva a encomenda conta com o meio de antes.
 * **Nem depois de a loja receber uma parte** (KAM-403): a cobrança nova pedia o total outra vez.
 */

import { SQL_TRANCAR_COBRANCA_DA_ENCOMENDA } from "@kamba/core-ts/pagamentos";

import { contactoVigente, entregaDaEncomenda } from "../orders/consultas.ts";
import { EMISSOES, emitir, payloadDeMeioMudado } from "../orders/eventos.ts";
import { meiosQueCabem } from "../orders/tecto.ts";
import type { Encomendas } from "../orders/transition.ts";
import { erro, eUuid, ok, type ResultadoFinal } from "../port/index.ts";
import { type ErroDoMeio, type MeioDePagamento, meiosActivos, meiosComQuemConfirme, recusaDoMeio } from "./index.ts";
import { prazoDaEncomenda } from "./prazos.ts";

export interface PedidoDeMudanca {
  readonly orderId: string;
  /** O dono da encomenda: a de outro cliente é `NOT_FOUND`, como uma que não existe. */
  readonly contactId: string;
  /** Ausente, só se lê. */
  readonly meio?: MeioDePagamento | undefined;
}

export interface MeioDaEncomenda {
  readonly orderId: string;
  readonly numeroPublico: string;
  /** O de agora. `null` se ninguém perguntou e ainda não há cobrança que o diga. */
  readonly meio: MeioDePagamento | null;
  /** Os que se podem escolher. Vazio se a encomenda já não muda. */
  readonly meios: readonly MeioDePagamento[];
  readonly mudou: boolean;
}

/**
 * A encomenda e a última cobrança dela. O `metodo` serve para as encomendas de antes, em
 * que ninguém perguntou: `referencia` é o Multicaixa Express e `manual` a transferência.
 */
export const SQL_MEIO_DA_ENCOMENDA = `
  SELECT o.id, o.numero_publico, o.estado, o.confirmacao_dono, o.entrega_modo, o.meio_pagamento, o.total_minor,
         ${entregaDaEncomenda("o")} AS entrega_estado,
         c.estado AS cobranca_estado, c.metodo AS cobranca_metodo,
         c.valid_until <= now() AS cobranca_vencida,
         (SELECT s.recebido_minor > 0 FROM platform.cobranca_situacao(c.id) s) AS cobranca_com_recebido
    FROM platform.orders_mirror o
    LEFT JOIN LATERAL (
      SELECT id, estado, metodo, valid_until
        FROM platform.payment_charges
       WHERE tenant_id = o.tenant_id AND order_id = o.id
       ORDER BY tentativa DESC
       LIMIT 1
    ) c ON true
   WHERE o.tenant_id = $1 AND o.id = $2 AND ${contactoVigente("o")} = $3::uuid AND o.deleted_at IS NULL
`;

/**
 * Só enquanto não está paga. Sem tocar na `version`: a escolha não é uma transição de estado.
 *
 * O prazo fica o **maior** dos dois (KAM-398): encurtá-lo tirava ao cliente o que ele leu
 * antes de confirmar, e não o esticar deixava minutos para uma transferência a quem falhou o
 * Express. Conta sempre da criação, pelo que mudar muitas vezes não renova a reserva. O 1440 é
 * o `PRAZO_DE_OMISSAO_MIN`, escrito por extenso porque o ensaio da base lê esta cadeia.
 */
export const SQL_MUDAR_MEIO = `
  UPDATE platform.orders_mirror
     SET meio_pagamento = $3,
         prazo_reserva_min = nullif(greatest(coalesce(prazo_reserva_min, 1440), $4::integer), 1440)
   WHERE tenant_id = $1 AND id = $2 AND estado IN ('criada', 'aguarda_pagamento') AND deleted_at IS NULL
  RETURNING id
`;

/** Os estados da cobrança em que o serviço de pagamentos ainda a consegue substituir. */
const COBRANCA_QUE_SE_MUDA = [null, "iniciada", "emitida", "cancelada"];

/** O `metodo` da cobrança de cada meio: o mapa do `services/pay/src/emissao.ts`, que é quem o grava. */
export const METODO_DA_COBRANCA: Readonly<Record<MeioDePagamento, string>> = {
  transferencia: "manual",
  multicaixa_express: "referencia",
  numerario_loja: "cod",
  numerario_entrega: "cod",
};

function doMetodo(metodo: unknown): MeioDePagamento | null {
  if (metodo === "referencia") return "multicaixa_express";
  return metodo === "manual" ? "transferencia" : null;
}

/** A última cobrança é do meio da encomenda? Sem cobrança nenhuma, ainda vem a caminho. */
function cobrancaAcompanha(linha: Readonly<Record<string, unknown>>, meio: MeioDePagamento): boolean {
  if ((linha["cobranca_estado"] ?? null) === null) return true;
  return linha["cobranca_estado"] !== "cancelada" && linha["cobranca_metodo"] === METODO_DA_COBRANCA[meio];
}

function aindaSeMuda(linha: Readonly<Record<string, unknown>>): boolean {
  return (
    ["criada", "aguarda_pagamento"].includes(String(linha["estado"])) &&
    ["nao_aplicavel", "confirmada"].includes(String(linha["confirmacao_dono"])) &&
    COBRANCA_QUE_SE_MUDA.includes((linha["cobranca_estado"] ?? null) as string | null) &&
    [null, "falhada"].includes((linha["entrega_estado"] ?? null) as string | null) &&
    linha["cobranca_vencida"] !== true &&
    linha["cobranca_com_recebido"] !== true
  );
}

export async function mudarMeio(
  e: Encomendas,
  oferecidos: readonly MeioDePagamento[],
  pedido: PedidoDeMudanca,
  {
    prazoDaLoja = false,
    /** KAM-433: acima do limiar, sem duas pessoas na loja, não se muda para a conta manual. */
    duasPessoas = false,
  }: { readonly prazoDaLoja?: boolean; readonly duasPessoas?: boolean } = {},
): Promise<ResultadoFinal<MeioDaEncomenda> | ErroDoMeio> {
  if (!eUuid(pedido.orderId) || !eUuid(pedido.contactId)) return erro("NOT_FOUND");
  const orderId = pedido.orderId.toLowerCase();
  if (pedido.meio !== undefined) await e.emitir.query(SQL_TRANCAR_COBRANCA_DA_ENCOMENDA, [orderId]);
  const [linha] = await e.repo.noTenant(SQL_MEIO_DA_ENCOMENDA, [orderId, pedido.contactId.toLowerCase()]);
  if (linha === undefined) return erro("NOT_FOUND");
  const actual = (linha["meio_pagamento"] as MeioDePagamento | null) ?? doMetodo(linha["cobranca_metodo"]);
  const muda = aindaSeMuda(linha);
  const activos = muda ? await meiosActivos(e, oferecidos, String(linha["entrega_modo"])) : [];
  const comQuemConfirme = duasPessoas
    ? await meiosComQuemConfirme(e, pedido.contactId.toLowerCase(), BigInt(String(linha["total_minor"])), activos)
    : activos;
  // KAM-676: só se passa a pagar antes se ainda cabe no que a loja pode ter por entregar.
  const meios = await meiosQueCabem(e, BigInt(String(linha["total_minor"])), comQuemConfirme === "sem_quem_confirme" ? [] : comQuemConfirme, {
    orderId,
    trancar: pedido.meio !== undefined,
  });
  const resposta = (meio: MeioDePagamento | null, mudou: boolean) =>
    ok({ orderId, numeroPublico: String(linha["numero_publico"]), meio, meios, mudou });

  const { meio } = pedido;
  if (meio === undefined) return resposta(actual, false);
  if (meio === actual && (!muda || cobrancaAcompanha(linha, meio))) return resposta(actual, false);
  // KAM-432: muda-se depois de a loja aceitar. Antes, ainda não há nada a pagar.
  if (linha["estado"] === "criada" && linha["confirmacao_dono"] === "pendente") return recusaDoMeio("por_aceitar");
  if (!muda) return recusaDoMeio("pagamento_em_curso");
  if (!meios.includes(meio)) return recusaDoMeio(meios.length === 0 ? "loja_sem_meios" : "meio_inactivo", meios);
  const mudadas = await e.repo.noTenant(SQL_MUDAR_MEIO, [
    orderId,
    meio,
    // Nulo no `greatest` não conta: sem a flag, o prazo fica o que a encomenda tem.
    prazoDaLoja ? await prazoDaEncomenda(e, meio) : null,
  ]);
  // Pagou-se entre a leitura e aqui: a transição da encomenda não toma esta tranca.
  if (mudadas.length === 0) return recusaDoMeio("pagamento_em_curso");
  await emitir(e.emitir, e.ctx.tenantId, { ...EMISSOES.meioMudado, orderId, payload: payloadDeMeioMudado(orderId, meio) });
  return resposta(meio, true);
}
