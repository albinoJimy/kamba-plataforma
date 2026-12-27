/**
 * O que a loja quer mudar numa encomenda por pagar (KAM-411): a versão nova inteira, conferida.
 *
 * **Uma linha que já estava guarda o preço com que o cliente a aceitou**; só um artigo acrescentado leva
 * o de agora. Um preço combinado foi para aquela quantidade, e noutra não se sabe qual é.
 *
 * A entrega muda para outro ponto, para outra zona ou para levantar na loja. De levantar para entregar
 * não: a loja não sabe a morada, que quem a dá é o cliente.
 */

import { checkCeiling } from "@kamba/core-ts/ten";

import { taxaDoRascunho } from "../entregas/index.ts";
import { pontoDoRascunho, semPonto } from "../levantamento/index.ts";
import { type MeioDePagamento, meiosActivos, meiosComQuemConfirme } from "../meios/index.ts";
import { CHAVE_DO_TECTO_MANUAL, type LinhaDaEncomenda } from "../orders/contrato.ts";
import { resolverLinha, totalDaLinha } from "../orders/cart.ts";
import { linhasDoSnapshot } from "../orders/listagem.ts";
import type { Encomendas } from "../orders/transition.ts";
import { SQL_OFERTA_DA_LINHA } from "./consultas.ts";
import type { PedidoDeCorreccao, RecusaDeCorrigir } from "./contrato.ts";
import type { Linha } from "./encomenda.ts";

/** O que está ligado no COM, e que a encomenda nova tem de cumprir como outra qualquer. */
export interface MontagemDaGestao {
  readonly meiosOferecidos: readonly MeioDePagamento[];
  readonly prazoDaLoja: boolean;
  readonly segundaPessoa: boolean;
  readonly reservarNaCriacao: boolean;
}

/** A encomenda como ficará se o cliente aceitar. */
export interface VersaoNova {
  readonly linhas: readonly LinhaDaEncomenda[];
  readonly entregaModo: "levantamento" | "entrega";
  readonly zona: { readonly id: string; readonly nome: string } | null;
  readonly ponto: { readonly id: string; readonly nome: string } | null;
  readonly entregaMinor: bigint;
  readonly totalMinor: bigint;
}

export interface Recusada {
  readonly motivo: RecusaDeCorrigir;
  readonly sku?: string;
}

const eRecusada = (v: object): v is Recusada => "motivo" in v;

const texto = (valor: unknown): string | null => ((valor ?? null) === null ? null : String(valor));

/** A encomenda como está. */
export function versaoDeAgora(l: Linha): VersaoNova {
  const [zonaId, pontoId] = [texto(l["entrega_zona_id"]), texto(l["levantamento_ponto_id"])];
  return {
    linhas: linhasDoSnapshot(l["lines_snapshot"]),
    entregaModo: String(l["entrega_modo"]) as VersaoNova["entregaModo"],
    zona: zonaId === null ? null : { id: zonaId, nome: String(l["entrega_zona_nome"]) },
    ponto: pontoId === null ? null : { id: pontoId, nome: String(l["levantamento_ponto_nome"]) },
    entregaMinor: BigInt(String(l["entrega_minor"])),
    totalMinor: BigInt(String(l["total_minor"])),
  };
}

type Entrega = Pick<VersaoNova, "entregaModo" | "zona" | "ponto" | "entregaMinor">;

async function entregaNova(
  e: Encomendas,
  antes: VersaoNova,
  pedida: PedidoDeCorreccao["entrega"],
  linhas: readonly LinhaDaEncomenda[],
  agora: Date,
): Promise<Entrega | Recusada> {
  if (pedida === undefined) return antes;
  if (pedida.modo === "entrega") {
    if (antes.entregaModo !== "entrega") return { motivo: "sem_morada" };
    if (pedida.zonaId.toLowerCase() === antes.zona?.id) return antes;
    const lida = await taxaDoRascunho(e, { entregaModo: "entrega", entregaZonaId: pedida.zonaId }, true);
    if (lida.tipo === "erro" || lida.taxa === null) return { motivo: "zona_indisponivel" };
    const { zonaId, zonaNome, precoMinor } = lida.taxa;
    return { entregaModo: "entrega", zona: { id: zonaId, nome: zonaNome }, ponto: null, entregaMinor: precoMinor };
  }
  if (antes.entregaModo === "levantamento" && (pedida.pontoId === undefined || pedida.pontoId.toLowerCase() === antes.ponto?.id)) {
    return antes;
  }
  const levantar = { entregaModo: "levantamento", zona: null, entregaMinor: 0n } as const;
  const ponto = await pontoDoRascunho(
    e,
    { levantamentoPontoId: pedida.pontoId, linhas: linhas.map(({ sku, qty }) => ({ sku, qty })) },
    agora,
  );
  if (!semPonto(ponto)) return { ...levantar, ponto: { id: ponto.id, nome: ponto.nome } };
  // Uma loja sem pontos declarados combina o sítio com o cliente, como sempre fez.
  return ponto.motivo === "loja_sem_pontos" && pedida.pontoId === undefined
    ? { ...levantar, ponto: null }
    : { motivo: "ponto_indisponivel" };
}

async function linhasNovas(
  e: Encomendas,
  m: MontagemDaGestao,
  antes: VersaoNova,
  contactId: string,
  pedidas: PedidoDeCorreccao["linhas"],
  agora: Date,
): Promise<readonly LinhaDaEncomenda[] | Recusada> {
  const novas: LinhaDaEncomenda[] = [];
  for (const { sku, qty } of pedidas) {
    // O mesmo artigo pode estar em mais do que uma linha: conta-se o que elas somam.
    const delas = antes.linhas.filter((l) => l.sku === sku);
    const [dela] = delas;
    if (dela === undefined) {
      const lida = await resolverLinha(e, contactId, { sku, qty }, agora, { reservaNaCriacao: m.reservarNaCriacao });
      if (lida.tipo === "erro") return { motivo: lida.erro === "OUT_OF_STOCK" ? "sem_stock" : "artigo_indisponivel", sku };
      const { nome, precoMinor, precoTipo, origemPreco } = lida.valor;
      novas.push({ sku: lida.valor.sku, nome, qty, precoMinor, precoTipo, origemPreco });
      continue;
    }
    const havia = delas.reduce((soma, l) => soma + l.qty, 0);
    const semPrecoUnico = delas.some((l) => l.origemPreco === "cotacao_dono" || l.precoMinor !== dela.precoMinor);
    if (qty !== havia && semPrecoUnico) return { motivo: "preco_combinado", sku };
    // Aceitar volta a reservar tudo, e uma opção que a loja tirou da venda já não se reserva.
    const [oferta] = await e.repo.noTenant(SQL_OFERTA_DA_LINHA, [sku]);
    if (oferta?.["reservavel"] !== true) return { motivo: "artigo_indisponivel", sku };
    if (qty > havia) {
      // As que já estão reservadas para esta encomenda voltam com ela: só faltam as que se somam.
      if (oferta["estado"] !== "publicado") return { motivo: "artigo_indisponivel", sku };
      const ha = oferta["stock_quantidade"];
      if (ha !== null && Number(ha) - Number(oferta["stock_reservada"]) < qty - havia) return { motivo: "sem_stock", sku };
    }
    if (qty === havia) novas.push(...delas);
    else novas.push({ ...dela, qty });
  }
  return novas;
}

const chave = (v: VersaoNova): string =>
  JSON.stringify([
    v.linhas.map(({ sku, qty }) => `${sku}\x1f${qty}`).sort(),
    v.entregaModo,
    v.zona?.id ?? null,
    v.ponto?.id ?? null,
  ]);

/** A versão nova, com tudo o que se sabe conferir antes de o cliente responder. */
export async function comporVersao(
  e: Encomendas,
  m: MontagemDaGestao,
  l: Linha,
  pedido: PedidoDeCorreccao,
): Promise<VersaoNova | Recusada> {
  const agora = (e.agora ?? (() => new Date()))();
  const antes = versaoDeAgora(l);
  const linhas = await linhasNovas(e, m, antes, String(l["contact_id"]), pedido.linhas, agora);
  if (eRecusada(linhas)) return linhas;
  const entrega = await entregaNova(e, antes, pedido.entrega, linhas, agora);
  if (eRecusada(entrega)) return entrega;
  const versao: VersaoNova = {
    linhas,
    entregaModo: entrega.entregaModo,
    zona: entrega.zona,
    ponto: entrega.ponto,
    entregaMinor: entrega.entregaMinor,
    totalMinor: linhas.reduce((soma, linha) => soma + totalDaLinha(linha), entrega.entregaMinor),
  };
  if (chave(versao) === chave(antes)) return { motivo: "sem_mudanca" };
  const meio = await meioDaVersao(e, m, l, versao);
  return typeof meio === "object" && meio !== null ? meio : versao;
}

/**
 * O meio com que se paga a versão nova: o que o cliente escolheu, se ainda serve. Quem ia pagar em
 * dinheiro na entrega e passa a levantar paga em dinheiro na loja. O tecto e as duas pessoas são os
 * da criação (KAM-009 e KAM-433).
 */
export async function meioDaVersao(
  e: Encomendas,
  m: MontagemDaGestao,
  l: Linha,
  versao: Pick<VersaoNova, "entregaModo" | "totalMinor">,
): Promise<MeioDePagamento | null | Recusada> {
  if (versao.totalMinor > BigInt(Number.MAX_SAFE_INTEGER)) return { motivo: "acima_do_limite" };
  const tecto = await checkCeiling(e.emitir, e.ctx.tenantId, CHAVE_DO_TECTO_MANUAL, Number(versao.totalMinor));
  if (!tecto.cabe) return { motivo: "acima_do_limite" };
  const escolhido = (l["meio_pagamento"] ?? null) as MeioDePagamento | null;
  let meio: MeioDePagamento | null = null;
  if (escolhido !== null) {
    meio = escolhido === "numerario_entrega" && versao.entregaModo === "levantamento" ? "numerario_loja" : escolhido;
    const activos = await meiosActivos(e, m.meiosOferecidos, versao.entregaModo);
    if (!activos.includes(meio)) return { motivo: "meio_indisponivel" };
  }
  if (m.segundaPessoa) {
    const restam = await meiosComQuemConfirme(e, String(l["contact_id"]), versao.totalMinor, meio === null ? null : [meio]);
    if (restam === "sem_quem_confirme") return { motivo: "acima_do_limite" };
  }
  return meio;
}
