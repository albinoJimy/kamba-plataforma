/**
 * O cancelamento da encomenda que ficou sem referência (KAM-289, decisão 2A do
 * fundador, 2026-12-03).
 *
 * ```text
 * kamba_batch   SQL_ENCOMENDAS_SEM_REFERENCIA   as `criada` sem cobrança depois do prazo delas
 * kamba_app     cancelarSemReferencia           uma a uma, no tenant dela: tranca,
 *                                               relê, `cancelada` e liberta a reserva
 * ```
 *
 * Substitui a regra dos dois minutos do `03` §6.2. Com a referência a nascer
 * por evento (1A do KAM-277), dois minutos libertavam o stock de um pedido cuja
 * referência ainda podia nascer; o prazo da encomenda (24 h por omissão, KAM-398) mais
 * 15 min é a validade que ela teria. Apanha
 * também as recusas definitivas do serviço de pagamentos (sem conta, tecto), que
 * deixavam o stock preso.
 *
 * ## A barreira
 *
 * O serviço de pagamentos insere a cobrança numa transacção sua, e este módulo
 * cancela numa transacção sua: as duas lêem «nada do outro», e sem tranca
 * confirmavam as duas. As duas tomam a tranca consultiva da encomenda
 * (`SQL_TRANCAR_COBRANCA_DA_ENCOMENDA`, do `@kamba/core-ts/pagamentos`) antes de
 * ler o que decide: aqui, «há cobrança?»; lá, «a encomenda está `criada`?».
 *
 * ## O que não faz
 *
 * Não toca na encomenda que espera pelo dono (tem o prazo dela, do KAM-280) nem
 * na que tem cobrança (essa expira pelo serviço de pagamentos, com o
 * `payment.expired`). O `CronJob` de `prod` está descrito e por
 * instalar (`infra/k3s/prod/`, KAM-428).
 */

import {
  FOLGA_DA_EXPIRACAO_MS,
  prazoDaLinhaMs,
  MOTIVO_SEM_REFERENCIA,
  SQL_TRANCAR_COBRANCA_DA_ENCOMENDA,
} from "@kamba/core-ts/pagamentos";

import type { Ctx } from "../port/contrato.ts";
import { releaseReservation } from "../reservations/reserve.ts";
import {
  SQL_COBRANCA_DA_ENCOMENDA_EXISTE,
  SQL_ENCOMENDAS_SEM_REFERENCIA,
} from "./consultas.ts";
import { ACTOR_DO_PAGAMENTO } from "./contrato.ts";
import { lerEncomenda, transition, type Encomendas } from "./transition.ts";

/** O nome do *job*, para o `comBatch`. */
export const JOB_SEM_REFERENCIA = "sem_referencia";

/** Quantas encomendas cabem numa volta (*proposta*, como o do prazo do dono). */
export const LOTE_SEM_REFERENCIA = 100;

/** Uma encomenda candidata, como a leitura a devolve. */
export interface SemReferencia {
  readonly orderId: string;
  readonly tenantId: string;
}

/** O que a volta precisa da base: duas portas, com dois papéis. */
export interface PortaSemReferencia {
  /** Lê como `kamba_batch`, sem filtro de tenant. */
  readonly semTenant: (
    sql: string,
    params: readonly unknown[],
  ) => Promise<readonly Record<string, unknown>[]>;
  /** Abre uma transacção do `kamba_app` no tenant dela, e dá-lhe as `Encomendas`. */
  readonly noTenant: <T>(
    p: SemReferencia,
    trabalho: (e: Encomendas) => Promise<T>,
  ) => Promise<T>;
  readonly agora: () => Date;
  readonly observar?: (p: SemReferencia, d: DesfechoSemReferencia) => void;
}

/**
 * O que aconteceu a uma encomenda.
 *
 * ```text
 * cancelada      cancelada e a reserva libertada
 * com_cobranca   a cobrança entrou antes (a tranca deu-lhe a vez): não se toca
 * fora           já não está `criada` sem dono (outra via chegou primeiro)
 * conflito       o CAS da versão perdeu: a volta seguinte relê
 * falhada        levantou; a transacção desfez-se
 * ```
 */
export type DesfechoSemReferencia =
  | "cancelada"
  | "com_cobranca"
  | "fora"
  | "conflito"
  | "falhada";

export interface ResultadoSemReferencia {
  readonly lidas: number;
  readonly canceladas: number;
  readonly falhadas: number;
}

/** O actor do registo: o sistema. */
export function ctxSemReferencia(p: SemReferencia): Ctx {
  return {
    tenantId: p.tenantId,
    actor: { kind: ACTOR_DO_PAGAMENTO, id: JOB_SEM_REFERENCIA },
    traceId: `${JOB_SEM_REFERENCIA}:${p.orderId}`,
  };
}

/** A reserva não voltou: a transacção desfaz o cancelamento, e a volta seguinte tenta outra vez. */
export class LibertacaoSemReferenciaFalhou extends Error {
  constructor(orderId: string, erro: string) {
    super(`a reserva da encomenda ${orderId} nao se libertou (${erro})`);
    this.name = "LibertacaoSemReferenciaFalhou";
  }
}

/**
 * Cancela **uma** encomenda sem referência, na transacção de quem chama.
 *
 * A tranca primeiro, e só depois as leituras que decidem: uma cobrança que o
 * serviço de pagamentos tenha inserido e confirmado antes de esta tranca ser
 * dada vê-se aqui, e uma que ele tente inserir depois espera por este `COMMIT`
 * e encontra a encomenda `cancelada`.
 */
export async function cancelarSemReferencia(
  e: Encomendas,
  orderId: string,
): Promise<Exclude<DesfechoSemReferencia, "falhada">> {
  await e.emitir.query(SQL_TRANCAR_COBRANCA_DA_ENCOMENDA, [orderId]);
  const cobrancas = await e.repo.noTenant(SQL_COBRANCA_DA_ENCOMENDA_EXISTE, [orderId]);
  if (cobrancas.length > 0) return "com_cobranca";
  const antes = await lerEncomenda(e, orderId);
  if (
    antes === null ||
    String(antes["estado"]) !== "criada" ||
    !["nao_aplicavel", "confirmada"].includes(String(antes["confirmacao_dono"]))
  ) {
    return "fora";
  }
  // Mudar de meio estica o prazo sem subir a `version` (KAM-398): quem o fez entre a leitura do
  // lote e esta tranca ainda tem tempo de pagar.
  const agora = (e.agora?.() ?? new Date()).getTime();
  // KAM-432: a que a loja aceitou conta de quando ela aceitou.
  const desde = antes["confirmacao_dono_at"] ?? antes["criado_at"];
  const fim = new Date(desde as string | Date).getTime() + prazoDaLinhaMs(antes["prazo_reserva_min"]) + FOLGA_DA_EXPIRACAO_MS;
  if (fim > agora) return "fora";
  const t = await transition(e, {
    orderId,
    para: "cancelada",
    expectedVersion: Number(antes["version"]),
    // A causa da coluna é o `motivo` do `order.cancelled` (dicionário §3.5).
    causa: { causa: MOTIVO_SEM_REFERENCIA },
  });
  if (t.tipo === "conflito") return "conflito";
  if (t.tipo === "erro") throw new Error(`a encomenda ${orderId} nao transitou: ${t.erro}`);
  // `cancelada`, que é o que a encomenda fica, e não `expirada`: o motivo da
  // libertação é o que a reconciliação e o atraso da expiração das reservas leem.
  const libertadas = await releaseReservation(
    { repo: e.repo, ...(e.agora === undefined ? {} : { agora: e.agora }) },
    orderId,
    "cancelada",
  );
  if (libertadas.tipo === "erro") throw new LibertacaoSemReferenciaFalhou(orderId, libertadas.erro);
  return "cancelada";
}

/**
 * Uma volta: lê as candidatas e cancela cada uma no seu tenant. Uma encomenda que
 * falha não pára a volta, mas conta, e o processo sai com 1.
 */
export async function varrerSemReferencia(
  porta: PortaSemReferencia,
  lote: number = LOTE_SEM_REFERENCIA,
): Promise<ResultadoSemReferencia> {
  const limite = new Date(porta.agora().getTime() - FOLGA_DA_EXPIRACAO_MS);
  const linhas = await porta.semTenant(SQL_ENCOMENDAS_SEM_REFERENCIA, [limite.toISOString(), lote]);
  let canceladas = 0;
  let falhadas = 0;
  for (const linha of linhas) {
    const p: SemReferencia = { orderId: String(linha["id"]), tenantId: String(linha["tenant_id"]) };
    let d: DesfechoSemReferencia;
    try {
      d = await porta.noTenant(p, (e) => cancelarSemReferencia(e, p.orderId));
    } catch {
      d = "falhada";
    }
    if (d === "cancelada") canceladas += 1;
    if (d === "falhada") falhadas += 1;
    porta.observar?.(p, d);
  }
  return { lidas: linhas.length, canceladas, falhadas };
}
