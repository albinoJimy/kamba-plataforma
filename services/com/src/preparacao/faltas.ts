/**
 * O artigo que falta ao preparar uma encomenda (KAM-406).
 *
 * ```text
 * registarFalta(c, orderId, linhas)     a loja diz o que falta; emite order.exception
 * escolherSaida(c, contactId, ...)      o cliente escolheu uma das saídas que a loja activou
 * fecharFalta(c, faltaId)               a loja resolveu de outra forma
 * marcarDevolvida(c, orderId, valor)    a loja já devolveu a diferença que a página lhe mostrou
 * ```
 *
 * **Nada aqui move dinheiro** (ADR-004). «Pedir reembolso» é um pedido: quem abre o caso é o
 * dono, no painel, pela transição da encomenda (KAM-050). A diferença de uma encomenda que
 * segue sem o artigo fica à vista na página até a loja dizer que a devolveu.
 */

import { ENCOMENDAS_FALTA_REEMBOLSO, ENCOMENDAS_FALTA_SEGUIR, lerDefinicoes } from "@kamba/core-ts/definicoes";

import { EMISSOES, emitir, payloadDeArtigoEmFalta } from "../orders/eventos.ts";
import type { ClienteSql } from "../orders/contrato.ts";
import {
  SQL_DEVOLVER_DIFERENCA,
  SQL_DIFERENCA,
  SQL_ENCOMENDA_DA_FALTA,
  SQL_ESCOLHER_SAIDA,
  SQL_FALTAS_DA_ENCOMENDA,
  SQL_POR_DEVOLVER,
  SQL_REGISTAR_FALTA,
  SQL_RESOLVER_FALTA,
  SQL_TRANCAR_ENCOMENDA,
  SQL_TRANCAR_FALTA,
} from "./consultas.ts";
import { type LinhaEmFalta, type Recusada, recusada, type SaidaDaFalta } from "./contrato.ts";
import { type Contexto, lerLinha, trancarPreparacao } from "./passos.ts";

export interface PedidoDeFalta {
  readonly sku: string;
  readonly qty: number;
}

export type RespostaDaFalta =
  | { readonly feito: true; readonly faltaId: string; readonly numeroPublico?: string }
  | Recusada;

type Linha = Readonly<Record<string, unknown>>;

/** As linhas de um `jsonb` da encomenda ou da falta. */
export function linhasDe(bruto: unknown): readonly LinhaEmFalta[] {
  const lidas = (typeof bruto === "string" ? JSON.parse(bruto) : (bruto ?? [])) as readonly Linha[];
  return lidas.map((l) => ({
    sku: String(l["sku"]),
    nome: String(l["nome"] ?? ""),
    qty: Number(l["qty"]),
    precoMinor: BigInt(String(l["preco_minor"])),
    ...(l["origem_preco"] === "cotacao_dono" ? { cotada: true } : {}),
  }));
}

/** As linhas da encomenda menos as unidades que estas faltas tiram. Uma linha sem nada sai. */
export function semAsFaltas(
  encomenda: readonly LinhaEmFalta[],
  faltas: readonly LinhaEmFalta[],
): readonly LinhaEmFalta[] {
  const tirar = new Map<string, number>();
  for (const f of faltas) tirar.set(f.sku, (tirar.get(f.sku) ?? 0) + f.qty);
  return encomenda.flatMap((linha) => {
    const menos = Math.min(linha.qty, tirar.get(linha.sku) ?? 0);
    tirar.set(linha.sku, (tirar.get(linha.sku) ?? 0) - menos);
    return linha.qty === menos ? [] : [{ ...linha, qty: linha.qty - menos }];
  });
}

/**
 * O pedaço de uma linha que falta. Uma cotação é um preço para a quantidade inteira, e «dez cotadas
 * não dizem nada sobre três» (`cart.ts`): de uma parte dela não se inventa o valor, e fica zero.
 */
const pedaco = (linha: LinhaEmFalta, qty: number): LinhaEmFalta => ({
  ...linha,
  qty,
  precoMinor: linha.cotada === true && qty < linha.qty ? 0n : linha.precoMinor,
});

/** Falta uma parte de uma linha cotada, e o valor dela só a loja o sabe. */
const semValor = (l: LinhaEmFalta): boolean => l.cotada === true && l.precoMinor === 0n;

/** O pedido da loja em linhas da encomenda, ou `null` se pede o que lá não está. */
export function linhasPedidas(
  restam: readonly LinhaEmFalta[],
  pedidas: readonly PedidoDeFalta[],
): readonly LinhaEmFalta[] | null {
  if (pedidas.length === 0 || new Set(pedidas.map((p) => p.sku)).size !== pedidas.length) return null;
  const faltam: LinhaEmFalta[] = [];
  for (const { sku, qty } of pedidas) {
    if (!Number.isInteger(qty) || qty < 1) return null;
    let porTirar = qty;
    for (const linha of restam) {
      if (linha.sku !== sku || porTirar === 0) continue;
      const daqui = Math.min(linha.qty, porTirar);
      faltam.push(pedaco(linha, daqui));
      porTirar -= daqui;
    }
    if (porTirar > 0) return null;
  }
  return faltam;
}

export const valorDe = (linhas: readonly LinhaEmFalta[]): bigint =>
  linhas.reduce((soma, l) => soma + (l.cotada === true ? l.precoMinor : l.precoMinor * BigInt(l.qty)), 0n);

interface FaltaLida {
  readonly id: string;
  readonly aceite: boolean;
  readonly resolucao: string | null;
  readonly linhas: readonly LinhaEmFalta[];
}

export async function faltasDaEncomenda(
  cliente: ClienteSql,
  tenantId: string,
  orderId: string,
): Promise<readonly FaltaLida[]> {
  const { rows } = await cliente.query(SQL_FALTAS_DA_ENCOMENDA, [tenantId, orderId]);
  return rows.map((r) => {
    const resolucao = (r["resolucao"] ?? null) as string | null;
    return { id: String(r["id"]), resolucao, aceite: resolucao === "seguir_sem_ele", linhas: linhasDe(r["linhas"]) };
  });
}

/**
 * As saídas que se oferecem agora: as que a loja activou, só numa encomenda paga, e «seguir»
 * só se fica alguma coisa por levar, a diferença tem valor e ela ainda cabe no que se pagou. Vazia, a conversa vai para um colega.
 *
 * Numa encomenda em numerário por pagar não se oferece nenhuma: o total que a loja vai receber não
 * se muda sozinho, e registar outro era escrever um pagamento que não aconteceu.
 */
export async function saidasDaFalta(
  cliente: ClienteSql,
  tenantId: string,
  orderId: string,
  encomenda: Linha,
  faltas: readonly FaltaLida[],
  jaLidas?: readonly SaidaDaFalta[],
): Promise<readonly SaidaDaFalta[]> {
  if (String(encomenda["estado_da_encomenda"] ?? encomenda["estado"]) !== "paga") return [];
  const activas = jaLidas ?? (await saidasActivas(cliente, tenantId));
  if (activas.length === 0) return [];
  const emFalta = faltas.flatMap((f) => f.linhas);
  // Se a loja já devolve uma parte desta encomenda (KAM-411), a diferença pode já não caber no que se pagou.
  const { rows } = await cliente.query(SQL_POR_DEVOLVER, [tenantId, orderId]);
  const cabe = valorDe(emFalta) <= BigInt(String(rows[0]?.["resta"] ?? 0));
  const restam = semAsFaltas(linhasDe(encomenda["lines_snapshot"]), emFalta);
  const segue = restam.length > 0 && !emFalta.some(semValor) && cabe;
  return activas.filter((s) => s !== "seguir_sem_ele" || segue);
}

/** As saídas que a loja activou, antes de saber o que falta: a página avisa quem ainda não registou (KAM-633). */
export async function saidasActivas(cliente: ClienteSql, tenantId: string): Promise<readonly SaidaDaFalta[]> {
  const [seguir, reembolso] = await lerDefinicoes(cliente, tenantId, [ENCOMENDAS_FALTA_SEGUIR, ENCOMENDAS_FALTA_REEMBOLSO]);
  return [
    ...(seguir?.valor === true ? (["seguir_sem_ele"] as const) : []),
    ...(reembolso?.valor === true ? (["pedir_reembolso"] as const) : []),
  ];
}

export async function registarFalta(
  c: Contexto,
  orderId: string,
  pedidas: readonly PedidoDeFalta[],
): Promise<RespostaDaFalta> {
  const encomenda = await lerLinha(c, SQL_TRANCAR_ENCOMENDA, [orderId]);
  if (encomenda?.["prepara"] !== true) return recusada("encomenda_nao_prepara");
  const preparacao = await trancarPreparacao(c, orderId);
  if (preparacao === null) return recusada("sem_preparacao");
  if (preparacao.estado === "pronta") return recusada("ja_pronta");
  const antes = await faltasDaEncomenda(c.cliente, c.tenantId, orderId);
  if (antes.some((f) => !f.aceite)) return recusada("falta_por_resolver");
  const restam = semAsFaltas(linhasDe(encomenda["lines_snapshot"]), antes.flatMap((f) => f.linhas));
  const linhas = linhasPedidas(restam, pedidas);
  if (linhas === null) return recusada("linhas_erradas");
  const nova = await lerLinha(c, SQL_REGISTAR_FALTA, [
    orderId,
    JSON.stringify(
      linhas.map(({ sku, nome, qty, precoMinor, cotada }) => ({
        sku,
        nome,
        qty,
        preco_minor: precoMinor.toString(),
        ...(cotada === true ? { origem_preco: "cotacao_dono" } : {}),
      })),
    ),
    valorDe(linhas).toString(),
    c.actor.kind,
    c.actor.id,
  ]);
  const faltaId = String(nova?.["id"]);
  await emitir(c.cliente, c.tenantId, {
    ...EMISSOES.artigoEmFalta,
    orderId,
    payload: payloadDeArtigoEmFalta(orderId, faltaId),
  });
  return { feito: true, faltaId };
}

/** A encomenda, a preparação e a falta, trancadas por esta ordem. `null` se a falta não é desta loja. */
async function trancarFalta(c: Contexto, faltaId: string): Promise<{ encomenda: Linha; falta: Linha } | null> {
  const dela = await lerLinha(c, SQL_ENCOMENDA_DA_FALTA, [faltaId]);
  const encomenda = dela === null ? null : await lerLinha(c, SQL_TRANCAR_ENCOMENDA, [dela["order_id"]]);
  if (encomenda !== null) await trancarPreparacao(c, String(encomenda["id"]));
  const falta = encomenda === null ? null : await lerLinha(c, SQL_TRANCAR_FALTA, [faltaId]);
  return encomenda === null || falta === null ? null : { encomenda, falta };
}

/**
 * O cliente escolheu. A mesma escolha outra vez (um segundo toque) responde como a primeira;
 * uma saída que a loja desligou entretanto não se cumpre, e quem chama passa a um colega.
 */
export async function escolherSaida(
  c: Contexto,
  contactId: string,
  faltaId: string,
  saida: SaidaDaFalta,
): Promise<RespostaDaFalta> {
  const lida = await trancarFalta(c, faltaId);
  if (lida === null || String(lida.encomenda["contact_id"]) !== contactId) return recusada("falta_desconhecida");
  const numeroPublico = String(lida.encomenda["numero_publico"]);
  const antes = lida.falta["resolucao"] ?? null;
  if (antes !== null) {
    return antes === saida ? { feito: true, faltaId, numeroPublico } : { ...recusada("falta_ja_resolvida"), numeroPublico };
  }
  const orderId = String(lida.encomenda["id"]);
  const faltas = await faltasDaEncomenda(c.cliente, c.tenantId, orderId);
  const saidas = await saidasDaFalta(c.cliente, c.tenantId, orderId, lida.encomenda, faltas);
  if (!saidas.includes(saida)) return { ...recusada("saida_indisponivel"), numeroPublico };
  await lerLinha(c, SQL_ESCOLHER_SAIDA, [faltaId, saida, `cliente:${contactId}`, saida]);
  return { feito: true, faltaId, numeroPublico };
}

/** A loja encontrou o artigo, trocou-o ou combinou outra coisa. Também fecha um reembolso só pedido. */
export async function fecharFalta(c: Contexto, faltaId: string): Promise<RespostaDaFalta> {
  const lida = await trancarFalta(c, faltaId);
  if (lida === null) return recusada("falta_desconhecida");
  const antes = lida.falta["resolucao"] ?? null;
  if (antes === "loja_resolveu") return { feito: true, faltaId };
  if (antes === "seguir_sem_ele") return recusada("falta_ja_resolvida");
  await lerLinha(c, SQL_RESOLVER_FALTA, [faltaId, "loja_resolveu", c.actor.id]);
  return { feito: true, faltaId };
}

/**
 * A loja já devolveu a diferença. O `valorMinor` é o que a página lhe mostrou: se entretanto o
 * cliente aceitou seguir sem outro artigo, recusa-se, para a loja ver o valor novo. Repetido, não
 * muda nada.
 */
export async function marcarDevolvida(
  c: Contexto,
  orderId: string,
  valorMinor: bigint,
): Promise<{ readonly feito: true } | Recusada> {
  // A escolha do cliente também tranca a preparação: o que se conta é o que se marca.
  await lerLinha(c, SQL_TRANCAR_ENCOMENDA, [orderId]);
  await trancarPreparacao(c, orderId);
  const falta = BigInt(String((await lerLinha(c, SQL_DIFERENCA, [orderId]))?.["diferenca"] ?? 0));
  if (falta === 0n) return { feito: true };
  if (falta !== valorMinor) return recusada("diferenca_mudou");
  await c.cliente.query(SQL_DEVOLVER_DIFERENCA, [c.tenantId, orderId, c.actor.id]);
  return { feito: true };
}
