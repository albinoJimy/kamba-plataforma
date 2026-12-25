/**
 * O varrimento do prazo do dono: o *job* que o KAM-046 deixou sem quem o chame
 * (KAM-280).
 *
 * ```text
 * kamba_batch   SQL_PRAZOS_DO_DONO_VENCIDOS   as pendentes vencidas, de todos os tenants
 * kamba_app     expirarConfirmacao            uma a uma, no tenant dela: `expirada` + `cancelada`
 * ```
 *
 * A decisão continua a ser a `decidirPorSilencio` do `./owner_confirmation.ts`,
 * com os mesmos quinze minutos *proposta*; este ficheiro só lhe dá quem a corra.
 * Corre-o um `CronJob` de `staging` (`infra/k3s/staging/jobs.yaml`) de cinco em
 * cinco minutos, uma volta e sai — o de `prod` está descrito e por instalar
 * (`infra/k3s/prod/`, KAM-428).
 *
 * ## Idempotente, e seguro a dois
 *
 * A leitura não tranca: quem decide é o CAS do subestado (`pendente` →
 * `expirada`) e o da `version` na transição. Uma segunda volta não encontra a
 * encomenda (já não está `pendente`), e duas voltas ao mesmo tempo dão uma
 * escrita e um `conflito`. O `CronJob` proíbe a concorrência na mesma, porque
 * duas voltas só gastavam ligações.
 *
 * ## O que não faz
 *
 * **Não lembra o dono.** O `lembrar` dos cinco minutos é um aviso pelo canal, e
 * o aviso ao dono é do **KAM-115**; aqui conta-se e não se envia nada.
 */

import type { Ctx } from "../port/contrato.ts";
import { SQL_PRAZOS_DO_DONO_VENCIDOS } from "./consultas.ts";
import { ACTOR_DO_PAGAMENTO } from "./contrato.ts";
import {
  MINUTOS_PARA_O_DONO,
  decidirPorSilencio,
  expirarConfirmacao,
  type CancelamentoPeloDono,
} from "./owner_confirmation.ts";
import type { Encomendas } from "./transition.ts";

/** O nome do *job*, para o `comBatch` (contador `kamba_batch` por *job*). */
export const JOB_DO_PRAZO_DO_DONO = "prazo_do_dono";

/**
 * Quantas encomendas cabem numa volta. **100, *proposta*,** como o
 * `LOTE_DO_VARRIMENTO` das reservas: o critério não diz quantas, e o que sobrar
 * fica para a volta seguinte, por ordem de antiguidade.
 */
export const LOTE_DO_PRAZO_DO_DONO = 100;

/** Uma encomenda cujo prazo venceu, como a leitura a devolve. */
export interface PrazoVencido {
  readonly orderId: string;
  readonly tenantId: string;
  readonly version: number;
  readonly pedidoEm: Date;
}

/** O que o varrimento precisa da base: duas portas, com dois papéis. */
export interface PortaDoPrazo {
  /** Lê como `kamba_batch`, sem filtro de tenant. */
  readonly semTenant: (
    sql: string,
    params: readonly unknown[],
  ) => Promise<readonly Record<string, unknown>[]>;
  /** Abre uma transacção do `kamba_app` no tenant dela, e dá-lhe as `Encomendas`. */
  readonly noTenant: <T>(
    p: PrazoVencido,
    trabalho: (e: Encomendas) => Promise<T>,
  ) => Promise<T>;
  readonly agora: () => Date;
  /** Uma linha por encomenda tratada: o *logger* não leva contagens. */
  readonly observar?: (p: PrazoVencido, d: Desfecho) => void;
}

/** O que aconteceu a uma encomenda. */
export type Desfecho = "expirada" | "conflito" | "falhada";

/** O desfecho de uma volta. `falhadas > 0` faz o processo sair com 1. */
export interface ResultadoDoPrazo {
  readonly lidas: number;
  readonly expiradas: number;
  /** Outra volta (ou o dono) chegou primeiro: não é falha. */
  readonly conflitos: number;
  readonly falhadas: number;
}

/** O actor do registo: o sistema, como o pagamento. */
export function ctxDoPrazo(p: PrazoVencido): Ctx {
  return {
    tenantId: p.tenantId,
    actor: { kind: ACTOR_DO_PAGAMENTO, id: JOB_DO_PRAZO_DO_DONO },
    traceId: `${JOB_DO_PRAZO_DO_DONO}:${p.orderId}`,
  };
}

function lida(linha: Record<string, unknown>): PrazoVencido {
  return {
    orderId: String(linha["id"]),
    tenantId: String(linha["tenant_id"]),
    version: Number(linha["version"]),
    pedidoEm: new Date(String(linha["atualizado_at"])),
  };
}

/** A coluna mudou e a transicao nao: desfaz-se tudo, e a volta seguinte tenta outra vez. */
export class TransicaoDoPrazoFalhou extends Error {
  constructor(orderId: string) {
    super(`a encomenda ${orderId} nao transitou depois de a coluna mudar`);
    this.name = "TransicaoDoPrazoFalhou";
  }
}

/**
 * Classifica o que o `expirarConfirmacao` devolveu.
 *
 * So o conflito **da coluna** e benigno (outra volta, ou o dono, chegou primeiro).
 * Depois de o CAS da coluna ganhar, um conflito ou um erro da transicao e uma
 * anomalia, e conta como falha.
 */
export function desfecho(c: CancelamentoPeloDono): Desfecho {
  if (c.confirmacao.tipo === "conflito") return "conflito";
  if (c.confirmacao.tipo !== "ok" || c.transicao === null) return "falhada";
  return c.transicao.tipo === "ok" ? "expirada" : "falhada";
}

/**
 * Uma volta: lê as vencidas e expira cada uma no seu tenant.
 *
 * Uma encomenda que falha não pára a volta — as outras não têm culpa —, mas
 * conta, e o processo sai com 1: a falha fica no estado do `Job`.
 */
export async function varrerPrazosDoDono(
  porta: PortaDoPrazo,
  lote: number = LOTE_DO_PRAZO_DO_DONO,
): Promise<ResultadoDoPrazo> {
  const agora = porta.agora();
  const limite = new Date(agora.getTime() - MINUTOS_PARA_O_DONO * 60_000);
  const linhas = (
    await porta.semTenant(SQL_PRAZOS_DO_DONO_VENCIDOS, [
      limite.toISOString(),
      lote,
    ])
  ).map(lida);
  let expiradas = 0;
  let conflitos = 0;
  let falhadas = 0;
  for (const p of linhas) {
    // A leitura já filtrou pelo prazo; a decisão pura é a mesma regra, e é ela
    // que manda. Com o lembrete dado por enviado, o que sobra é «expirar».
    if (decidirPorSilencio(p.pedidoEm, agora, true) !== "expirar") continue;
    let d: Desfecho;
    try {
      d = desfecho(
        await porta.noTenant(p, async (e) => {
          const c = await expirarConfirmacao(e, p.orderId, p.version);
          // A coluna escreveu-se e a transicao nao: lanca, para a transacao
          // desfazer a coluna. Sem isto a encomenda ficava `criada` com
          // `expirada`, fora da leitura para sempre e sem ninguem a cancelar.
          if (c.confirmacao.tipo === "ok" && c.transicao?.tipo !== "ok") {
            throw new TransicaoDoPrazoFalhou(p.orderId);
          }
          return c;
        }),
      );
    } catch {
      d = "falhada";
    }
    if (d === "expirada") expiradas += 1;
    else if (d === "conflito") conflitos += 1;
    else falhadas += 1;
    porta.observar?.(p, d);
  }
  return { lidas: linhas.length, expiradas, conflitos, falhadas };
}
