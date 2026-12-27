/**
 * A loja aceita ou recusa uma encomenda (KAM-432), na transacção de quem chama.
 *
 * ```text
 * aceita    confirmada + reserva provisória + order.owner_confirmed   o serviço de pagamentos cobra
 *           sem stock: cancelada (aceite_sem_stock), sem cobrança
 * recusa    recusada + cancelada, com a causa que o cliente ouve
 * ```
 *
 * **A cobrança não se pede aqui.** Sai do evento, que está na mesma transacção: se a emissão falhar,
 * o evento repete-se, e a loja não responde outra vez.
 *
 * A primeira tranca é a da cobrança, a mesma da emissão, do cancelamento e da gestão: um
 * `order.created` atrasado no serviço de pagamentos podia estar a ler a encomenda neste instante.
 */

import { PRAZO_DE_OMISSAO_MIN, SQL_TRANCAR_COBRANCA_DA_ENCOMENDA } from "@kamba/core-ts/pagamentos";

import { auditar } from "../gestao/encomenda.ts";
import { prazoProvisorioMs } from "../meios/prazos.ts";
import { SQL_ABRIR_CRIACAO, SQL_DESFAZER_CRIACAO, SQL_FECHAR_CRIACAO } from "../orders/consultas.ts";
import { EMISSOES, emitir, payloadDeAceitePelaLoja } from "../orders/eventos.ts";
import { fecharECancelar } from "../orders/owner_confirmation.ts";
import { transition, type Encomendas } from "../orders/transition.ts";
import { emitirStockBaixo } from "../produtos/index.ts";
import { TTL_OMISSAO_MS } from "../reservations/contrato.ts";
import { reserveStock } from "../reservations/reserve.ts";
import { SQL_ACEITAR, SQL_ENCOMENDA_A_APROVAR } from "./consultas.ts";
import {
  AprovacaoPorFazer,
  CAUSA_ACEITE_SEM_STOCK,
  CAUSA_POR_MOTIVO,
  type DesfechoDaAprovacao,
  type MotivoDaRecusa,
  type RespostaDaAprovacao,
} from "./contrato.ts";

type Linha = Readonly<Record<string, unknown>>;

/** A resposta: `null` é aceitar. */
export type Decisao = { readonly recusa: MotivoDaRecusa | null };

/** O que já ficou decidido. `null` se nunca esperou pela loja. */
function jaDecidida(linha: Linha): DesfechoDaAprovacao | null {
  switch (String(linha["confirmacao_dono"])) {
    case "confirmada":
      if (linha["causa"] === CAUSA_ACEITE_SEM_STOCK) return "sem_stock";
      // Aceite, e depois desistiu o cliente ou acabou o prazo para pagar.
      return ["cancelada", "expirada"].includes(String(linha["estado"])) ? "cancelada" : "aceite";
    case "recusada":
      return "recusada";
    case "expirada":
      return "expirada";
    case "pendente":
      return "cancelada";
    default:
      return null;
  }
}

/** `null` quando a encomenda não existe nesta loja, ou nunca esperou por ela. */
export async function decidir(
  e: Encomendas,
  orderId: string,
  { recusa }: Decisao,
  reservar: boolean,
): Promise<RespostaDaAprovacao | null> {
  await e.emitir.query(SQL_TRANCAR_COBRANCA_DA_ENCOMENDA, [orderId]);
  const [linha] = await e.repo.noTenant(SQL_ENCOMENDA_A_APROVAR, [orderId]);
  if (linha === undefined) return null;
  const numeroPublico = String(linha["numero_publico"]);
  const espera = linha["estado"] === "criada" && linha["confirmacao_dono"] === "pendente";
  if (!espera) {
    const desfecho = jaDecidida(linha);
    return desfecho === null ? null : { numeroPublico, desfecho, mudou: false };
  }
  if (recusa !== null) {
    const { transicao } = await fecharECancelar(e, orderId, "recusada", Number(linha["version"]), CAUSA_POR_MOTIVO[recusa]);
    if (transicao?.tipo !== "ok") throw new AprovacaoPorFazer(orderId, "a recusa nao cancelou");
    await auditar(e, "order.owner_decide", orderId, ["recusada", recusa]);
    return { numeroPublico, desfecho: "recusada", mudou: true };
  }
  const [aceite] = await e.repo.noTenant(SQL_ACEITAR, [orderId]);
  if (aceite === undefined) throw new AprovacaoPorFazer(orderId, "ja nao estava pendente");
  await auditar(e, "order.owner_decide", orderId, ["aceite"]);
  if (reservar && !(await reservou(e, orderId, linha))) {
    const t = await transition(e, {
      orderId,
      para: "cancelada",
      expectedVersion: Number(linha["version"]),
      causa: { causa: CAUSA_ACEITE_SEM_STOCK },
    });
    if (t.tipo !== "ok") throw new AprovacaoPorFazer(orderId, "sem stock e nao cancelou");
    return { numeroPublico, desfecho: "sem_stock", mudou: true };
  }
  await emitir(e.emitir, e.ctx.tenantId, { ...EMISSOES.aceite, orderId, payload: payloadDeAceitePelaLoja(orderId) });
  return { numeroPublico, desfecho: "aceite", mudou: true };
}

/** `false` só sem stock, com as linhas já reservadas desfeitas. Outra recusa levanta, e nada fica. */
async function reservou(e: Encomendas, orderId: string, linha: Linha): Promise<boolean> {
  const linhas = linha["lines_snapshot"] as readonly { readonly sku: string; readonly qty: number }[];
  await e.emitir.query(SQL_ABRIR_CRIACAO);
  const reservada = await reserveStock(
    {
      repo: e.repo,
      ...(e.agora === undefined ? {} : { agora: e.agora }),
      aoBaixar: (sku, disponivel) => emitirStockBaixo(e.emitir, e.ctx.tenantId, sku, disponivel),
    },
    {
      orderId,
      linhas: linhas.map(({ sku, qty }, lineNo) => ({ lineNo, sku, qty })),
      ttlMs: TTL_OMISSAO_MS,
      provisoria: true,
      prazoProvisorioMs: prazoProvisorioMs(Number(linha["prazo_reserva_min"] ?? PRAZO_DE_OMISSAO_MIN)),
    },
  );
  if (reservada.tipo === "erro") {
    if (reservada.erro !== "OUT_OF_STOCK") throw new AprovacaoPorFazer(orderId, reservada.erro);
    await e.emitir.query(SQL_DESFAZER_CRIACAO);
  }
  await e.emitir.query(SQL_FECHAR_CRIACAO);
  return reservada.tipo !== "erro";
}
