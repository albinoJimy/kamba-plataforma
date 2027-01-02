/**
 * O limite de uma encomenda: o menor entre o do plano e o da confiança da loja (KAM-439).
 *
 * É o que a cobrança aplica (o `ManualProvider` e o *trigger* `payment_charges_dentro_do_tecto`). Com a
 * criação a medir só o plano, uma loja no plano pago e no nível 0 criava encomendas que ninguém podia cobrar.
 *
 * **Sem um dos dois não cabe**: uma loja sem nível também não cobra (critério 2 do KAM-009, e a `0065`).
 * O nível lê-se gravado, como o *trigger* o lê; uma sanção chega-lhe em cerca de um minuto, pela varredura.
 *
 * **Com o limite do pago e por entregar ligado (KAM-676)**, quem paga ao receber só leva o do plano, e quem paga antes tem
 * ainda de caber no que a loja já tem por entregar. Liga-o o recálculo da confiança, na `trust_level`.
 */

import { checkCeiling } from "@kamba/core-ts/ten";

import type { Modalidade } from "../entregas/index.ts";
import { type MeioDePagamento, meiosActivos } from "../meios/index.ts";
import { CHAVE_DO_TECTO_MANUAL } from "./contrato.ts";
import type { Encomendas } from "./transition.ts";

type Base = Pick<Encomendas, "ctx" | "repo" | "emitir">;

/** O que a loja pode vender. `$1` é a loja. */
export const SQL_LIMITES_DA_CONFIANCA = `
  SELECT tecto_pedido_minor, por_entregar_max_minor
    FROM platform.trust_level
   WHERE tenant_id = $1
`;

/**
 * Cabe no que a loja pode ter pago e por entregar? `$2` é a encomenda, que não conta duas vezes; `$3` é o cliente, que por pagar só
 * ocupa até ao valor de uma encomenda (sem ele, a base lê-o da encomenda); `$4` tranca a loja.
 */
export const SQL_CABE_POR_ENTREGAR = `SELECT platform.por_entregar_cabe($1::bigint, $2::uuid, $3::uuid, $4::boolean) AS cabe`;

export interface OQueCabe {
  /** O meio que o cliente escolheu. `null` se ninguém perguntou: aí paga antes. */
  readonly meio: MeioDePagamento | null;
  /** A encomenda de que se fala, se já existe. */
  readonly orderId?: string;
  /** Quem compra, quando a encomenda ainda não existe. */
  readonly contactId?: string;
  /** Segura a loja até ao fim da transacção. Só quem vai gravar a encomenda ou o meio dela. */
  readonly trancar?: boolean;
}

/** Só quem recebe o artigo é que paga: não arrisca nada. */
export const pagaAoReceber = (meio: MeioDePagamento | null): boolean => meio === "numerario_loja" || meio === "numerario_entrega";

/** O lado da confiança: o tecto, e o que a loja já tem por entregar. */
export async function cabeNaConfianca(e: Base, totalMinor: bigint, { meio, orderId, contactId, trancar = false }: OQueCabe): Promise<boolean> {
  const [loja] = await e.repo.noTenant(SQL_LIMITES_DA_CONFIANCA);
  if (loja === undefined) return false;
  if ((loja["por_entregar_max_minor"] ?? null) === null) return totalMinor <= BigInt(String(loja["tecto_pedido_minor"]));
  if (pagaAoReceber(meio)) return true;
  const { rows } = await e.emitir.query(SQL_CABE_POR_ENTREGAR, [totalMinor.toString(), orderId ?? null, contactId ?? null, trancar]);
  return rows[0]?.["cabe"] === "cabe";
}

/** Uma encomenda deste total pode ser cobrada? Um total acima do inteiro exacto do JavaScript não cabe em plano nenhum. */
export async function cabeNoTecto(e: Base, totalMinor: bigint, oQue: OQueCabe): Promise<boolean> {
  if (totalMinor > BigInt(Number.MAX_SAFE_INTEGER)) return false;
  const plano = await checkCeiling(e.emitir, e.ctx.tenantId, CHAVE_DO_TECTO_MANUAL, Number(totalMinor));
  return plano.cabe && (await cabeNaConfianca(e, totalMinor, oQue));
}

/**
 * Dos meios que se ofereciam, os que esta encomenda pode usar. Pagar antes sai da lista quando não cabe; pagar ao receber fica.
 *
 * Com o limite desligado devolve-os como vinham: o tecto confere-se ao criar, como antes do KAM-676.
 */
export async function meiosQueCabem(
  e: Base,
  totalMinor: bigint,
  meios: readonly MeioDePagamento[],
  oQue: Omit<OQueCabe, "meio"> = {},
): Promise<readonly MeioDePagamento[]> {
  if (meios.every(pagaAoReceber)) return meios;
  const [loja] = await e.repo.noTenant(SQL_LIMITES_DA_CONFIANCA);
  if ((loja?.["por_entregar_max_minor"] ?? null) === null) return meios;
  return (await cabeNaConfianca(e, totalMinor, { meio: null, ...oQue })) ? meios : meios.filter(pagaAoReceber);
}

/**
 * A outra maneira de receber, se nela a loja deixa pagar ao receber. `null` se não há nenhuma.
 *
 * Uma loja no limite, que só aceita numerário na entrega, recusava o carrinho de quem ainda não tinha dito como o queria
 * receber: por escolher, o rascunho vem como levantamento.
 */
export async function modalidadeAoReceber(
  e: Base,
  oferecidos: readonly MeioDePagamento[],
  modalidades: readonly Modalidade[],
  actual: string,
): Promise<Modalidade | null> {
  for (const outra of modalidades) {
    if (outra !== actual && (await meiosActivos(e, oferecidos, outra)).some(pagaAoReceber)) return outra;
  }
  return null;
}

export interface LimitesPorPedido {
  readonly plano: bigint;
  readonly confianca: bigint;
  /** Com o limite do por entregar ligado (KAM-676), quem paga ao receber só leva o do plano. */
  readonly aoReceberSoOPlano: boolean;
}

/** Os dois limites de uma encomenda, por extenso. `null` se um dos dois não se sabe. */
export async function limitesPorPedido(e: Base): Promise<LimitesPorPedido | null> {
  const { tecto } = await checkCeiling(e.emitir, e.ctx.tenantId, CHAVE_DO_TECTO_MANUAL, 0);
  const [loja] = await e.repo.noTenant(SQL_LIMITES_DA_CONFIANCA);
  if (tecto === null || loja === undefined) return null;
  return {
    plano: BigInt(tecto),
    confianca: BigInt(String(loja["tecto_pedido_minor"])),
    aoReceberSoOPlano: (loja["por_entregar_max_minor"] ?? null) !== null,
  };
}

/**
 * Até quanto pode ir uma encomenda nesta loja, para o dizer ao cliente com o carrinho (KAM-682). `null` se não se sabe: fica a
 * recusa da criação, que é quem decide.
 *
 * Com o limite do por entregar ligado (KAM-676), onde se paga ao receber vale só o do plano. O que a loja já tem por entregar não
 * entra: muda com as outras encomendas dela, e um valor dito aqui deixava de ser verdade.
 */
export async function maximoPorPedido(e: Base, aoReceber: boolean): Promise<bigint | null> {
  const limites = await limitesPorPedido(e);
  if (limites === null) return null;
  const { plano, confianca } = limites;
  if (aoReceber && limites.aoReceberSoOPlano) return plano;
  return confianca < plano ? confianca : plano;
}
