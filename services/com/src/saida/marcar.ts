/**
 * Os passos da entrega que a loja marca (KAM-408), na transacção de quem chama.
 *
 * ```text
 * marcar(e, orderId, passo, version)     nada -> em_transito (entrega) | entregue (levantamento)
 *                                        em_transito -> entregue | falhada; falhada -> em_transito
 *                                        entregue -> falhada, só por pagar: a loja corrige-a
 * acompanharPagamento(e, orderId, v)     a encomenda paga-se com a entrega já em curso
 * ```
 *
 * O passo, o registo dele (o *trigger* da base), a transição da encomenda e os eventos entram
 * juntos ou não entram. As trancas são sempre pela mesma ordem: a da cobrança, a encomenda, a
 * entrega. É por isso que a saída e o cancelamento, ou a saída e o fim do prazo, não se cruzam.
 */

import { ENTREGAS_PRAZO, lerDefinicoes } from "@kamba/core-ts/definicoes";
import { SQL_TRANCAR_COBRANCA_DA_ENCOMENDA } from "@kamba/core-ts/pagamentos";

import { EMISSOES, emitir, payloadDeEntrega } from "../orders/eventos.ts";
import { type Encomendas, transition } from "../orders/transition.ts";
import type { OrderState } from "../port/index.ts";
import {
  SQL_AVANCAR_ENTREGA,
  SQL_ENCOMENDA_A_ENTREGAR,
  SQL_TRANCAR_ENCOMENDA,
  SQL_TRANCAR_ENTREGA,
  SUFIXO_DA_ENTREGA,
  TABELA_DAS_ENTREGAS,
} from "./consultas.ts";
import type { Entrega, EstadoDaEntrega, PassoDaEntrega, RecusaDaEntregaMarcada, RespostaDaEntrega } from "./contrato.ts";

type Linha = Readonly<Record<string, unknown>>;

/** O passo, ou `conflito` com a entrega relida: outro operador chegou primeiro. */
export type ResultadoDaEntrega =
  | { readonly tipo: "ok"; readonly valor: RespostaDaEntrega }
  | { readonly tipo: "conflito"; readonly valor: Entrega }
  | { readonly tipo: "desconhecida" };

/**
 * A bandeira da entrega, pelo nome que a revisão `0030` escreve na tabela.
 *
 * **O nome é o da base e não um inventado aqui**: o `order_state_graph` tem
 * `flag = 'COM_DELIVERY_ENABLED'` nas duas transições da entrega, e o
 * `transicaoPermitida` compara-o com esta lista. Um nome diferente dos dois
 * lados deixava a entrega desligada com a configuração ligada, em silêncio.
 *
 * A base confirma-a por si: o `order_transicao_valida` lê o `app.com_delivery_enabled` da
 * transacção, que o `transition` liga depois de olhar para esta.
 */
export const BANDEIRA_DA_ENTREGA = "COM_DELIVERY_ENABLED";

/** Levanta para desfazer a transacção: ou a entrega e a encomenda andam as duas, ou nenhuma. */
export class EntregaPorMarcar extends Error {
  constructor(orderId: string, porque: string) {
    super(`a encomenda ${orderId} nao acompanhou a entrega (${porque})`);
    this.name = "EntregaPorMarcar";
  }
}

const HORA_MS = 3_600_000;
const POR_PAGAR: readonly string[] = ["aguarda_pagamento", "pendente_confirmacao"];
const COBRANCA_VIVA: readonly unknown[] = ["emitida", "pendente_confirmacao"];

/** Os passos que se dão a partir de cada estado da entrega. A base recusa os mesmos. */
const PASSOS: Readonly<Record<EstadoDaEntrega, readonly EstadoDaEntrega[]>> = {
  em_transito: ["entregue", "falhada"],
  falhada: ["em_transito"],
  entregue: [],
};

/** Para onde vai a encomenda com cada passo. Uma por pagar não muda: só o dinheiro a passa a `paga`. */
const DESTINO: Readonly<Record<EstadoDaEntrega, { readonly de: readonly OrderState[]; readonly para: OrderState; readonly causa: string }>> = {
  em_transito: { de: ["paga", "entrega_falhada"], para: "em_entrega", causa: "saiu_para_entrega" },
  falhada: { de: ["em_entrega"], para: "entrega_falhada", causa: "nao_se_entregou" },
  entregue: { de: ["paga", "em_entrega"], para: "entregue", causa: "entregue_pela_loja" },
};

const comoEntrega = (l: Linha): Entrega => ({
  orderId: String(l["order_id"]),
  estado: String(l["estado"]) as EstadoDaEntrega,
  version: Number(l["version"]),
});

const feito = (valor: RespostaDaEntrega): ResultadoDaEntrega => ({ tipo: "ok", valor });

function recusaDoPasso(
  e: Encomendas,
  o: Linha,
  antes: Entrega | null,
  para: EstadoDaEntrega,
): RecusaDaEntregaMarcada | null {
  const levanta = o["entrega_modo"] === "levantamento";
  if (o["preparacao"] !== "pronta") return "ainda_nao_pronta";
  const porPagar = POR_PAGAR.includes(String(o["estado"]));
  const corrige = antes?.estado === "entregue" && para === "falhada" && porPagar;
  const primeiro = levanta ? "entregue" : "em_transito";
  if (antes === null ? para !== primeiro : !corrige && !PASSOS[antes.estado].includes(para)) {
    return antes === null && !levanta ? "sem_entrega" : "passo_errado";
  }
  if (!levanta && !(e.bandeiras ?? []).includes(BANDEIRA_DA_ENTREGA)) return "entrega_desligada";
  const estado = String(o["estado"]);
  const sai = antes === null || para === "em_transito";
  if (sai && (o["cancelamento_pedido"] ?? null) !== null) return "cancelamento_pedido";
  if (porPagar) {
    if (levanta || o["meio_pagamento"] !== "numerario_entrega") return "por_pagar";
    // Com a cobrança fechada, o dono já não a conseguia confirmar quando recebesse o dinheiro.
    return sai && !COBRANCA_VIVA.includes(o["cobranca_estado"]) ? "cobranca_fechada" : null;
  }
  // `paga` com a entrega já em curso: o pagamento chegou, e a encomenda não a pôde acompanhar.
  return estado === "paga" || (antes !== null && ["em_entrega", "entrega_falhada"].includes(estado))
    ? null
    : "encomenda_nao_sai";
}

/** Um passo da loja. `version` é a que o operador viu; `0` para o primeiro. */
export async function marcar(
  e: Encomendas,
  orderId: string,
  passo: PassoDaEntrega,
  version: number,
): Promise<ResultadoDaEntrega> {
  await e.emitir.query(SQL_TRANCAR_COBRANCA_DA_ENCOMENDA, [orderId]);
  await e.repo.noTenant(SQL_TRANCAR_ENCOMENDA, [orderId]);
  const [o] = await e.repo.noTenant(SQL_ENCOMENDA_A_ENTREGAR, [orderId]);
  if (o === undefined) return { tipo: "desconhecida" };
  const [linha] = await e.repo.noTenant(SQL_TRANCAR_ENTREGA, [orderId]);
  const antes = linha === undefined ? null : comoEntrega(linha);
  if ((antes?.version ?? 0) !== version) {
    return antes === null ? feito({ feito: false, motivo: "sem_entrega" }) : { tipo: "conflito", valor: antes };
  }
  if (antes?.estado === "entregue" && passo.entrega === "entregue" && o["estado"] === "paga") {
    // Pagou-se e a encomenda não a acompanhou (`acompanharPagamento`): fecha-se agora, sem outro passo.
    await acompanhar(e, orderId, "paga", Number(o["version"]), "entregue");
    return feito({ feito: true, entrega: antes });
  }
  const motivo = recusaDoPasso(e, o, antes, passo.entrega);
  if (motivo !== null) return feito({ feito: false, motivo });

  const prazo = passo.entrega === "em_transito" ? await prazoDaEntrega(e) : null;
  const recebidoPor = passo.entrega === "entregue" ? passo.recebidoPor : null;
  const { kind, id } = e.ctx.actor;
  const [escrita] =
    antes === null
      ? await e.repo.inserirNoTenant({
          tabela: TABELA_DAS_ENTREGAS,
          valores: {
            order_id: orderId,
            estado: passo.entrega,
            prazo_at: prazo,
            recebido_por: recebidoPor,
            actor_kind: kind,
            actor_id: id,
          },
          sufixo: SUFIXO_DA_ENTREGA,
        })
      : await e.repo.noTenant(SQL_AVANCAR_ENTREGA, [
          orderId,
          version,
          passo.entrega,
          prazo,
          passo.entrega === "falhada" ? passo.motivo : null,
          recebidoPor,
          kind,
          id,
        ]);
  if (escrita === undefined) throw new EntregaPorMarcar(orderId, "a entrega mudou com a encomenda trancada");
  const depois = comoEntrega(escrita);
  await acompanhar(e, orderId, String(o["estado"]), Number(o["version"]), passo.entrega);
  // Uma correcção não é uma ida falhada: dizer ao cliente que não estava ninguém podia ser falso.
  // Quem fala com ele é a loja, e o painel diz-lho.
  if (antes?.estado !== "entregue") {
    await emitir(e.emitir, e.ctx.tenantId, {
      ...EMISSOES.entrega,
      orderId,
      payload: payloadDeEntrega(orderId, depois.estado, depois.version),
    });
  }
  return feito({ feito: true, entrega: depois });
}

async function prazoDaEntrega(e: Encomendas): Promise<Date> {
  const [prazo] = await lerDefinicoes(e.emitir, e.ctx.tenantId, [ENTREGAS_PRAZO]);
  const agora = (e.agora ?? (() => new Date()))();
  return new Date(agora.getTime() + Number(prazo?.valor ?? ENTREGAS_PRAZO.omissao) * HORA_MS);
}

/** Leva a encomenda para o estado que corresponde à entrega, se ela estiver paga. */
async function acompanhar(
  e: Encomendas,
  orderId: string,
  estado: string,
  version: number,
  entrega: EstadoDaEntrega,
): Promise<void> {
  const destino = DESTINO[entrega];
  if (!(destino.de as readonly string[]).includes(estado)) return;
  const t = await transition(e, {
    orderId,
    para: destino.para,
    expectedVersion: version,
    causa: { causa: destino.causa },
  });
  if (t.tipo !== "ok") throw new EntregaPorMarcar(orderId, t.tipo === "erro" ? t.erro : t.tipo);
}

/**
 * A encomenda acabou de se pagar com a entrega já em curso: o dinheiro à porta. Entregue, passa a
 * `entregue` **em nome de quem a entregou**, que é quem o registo tem de dizer (KAM-204). Uma que
 * falhou fica paga: volta a sair quando a loja a marcar.
 */
export async function acompanharPagamento(e: Encomendas, orderId: string, version: number): Promise<void> {
  const [linha] = await e.repo.noTenant(SQL_TRANCAR_ENTREGA, [orderId]);
  if (linha === undefined) return;
  const { estado } = comoEntrega(linha);
  if (estado === "falhada") return;
  const quem = { kind: "dono" as const, id: String(linha["actor_id"]) };
  await acompanhar(
    { ...e, bandeiras: [BANDEIRA_DA_ENTREGA], ctx: estado === "entregue" ? { ...e.ctx, actor: quem } : e.ctx },
    orderId,
    "paga",
    version,
    estado,
  );
}
