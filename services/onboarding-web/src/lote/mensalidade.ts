/**
 * A régua da mensalidade, do lado do lote (KAM-534): assinaturas, avisos ao dono, paragem e retoma do assistente.
 *
 * ```text
 * dunning_step_total{passo}                      counter  os passos dados
 * mensalidade_paragens_adiadas                   gauge    assistentes que deviam parar e esperam por nós
 * mensalidade_parada_age_seconds                 gauge    desde a última volta boa da tarefa mais atrasada
 * mensalidade_lojas_sem_preco                    gauge    lojas activas sem preço no próximo mês
 * mensalidade_aviso_por_entregar_age_seconds     gauge    a idade do aviso mais antigo que ninguém recebeu
 * mensalidade_declaracao_por_ver_age_seconds     gauge    a idade do «já transferi» mais antigo a que ninguém respondeu
 * mensalidade_paragens_do_dia                    gauge    assistentes parados hoje
 * ```
 *
 * O motor é o `@kamba/core-ts/pagamentos`, que corre como `kamba_batch`; os SMS saem pelo carteiro, com o `kamba_app`.
 * **Com a `KAMBA_MENSALIDADE` desligada nada disto corre, e nenhuma série se serve.**
 */

import { carteiroDaMensalidade, type OpcoesDaVolta } from "@kamba/core-ts/avisos";
import type { Logger } from "@kamba/core-ts/logger";
import {
  HA_DECLARACAO,
  INTERVALO_DA_REGUA_MS,
  MetricasDaRegua,
  type RelatorioDaRegua,
  agendar,
  correrRegua,
  mensalidadeLigada,
  paragemLigada,
} from "@kamba/core-ts/pagamentos";
import type { ConjuntoDoLote } from "@kamba/core-ts/qualidade";

import { MetricaDaEspera } from "./retidos.ts";

export const SQL_VOLTA_MAIS_ATRASADA = `
  SELECT max(EXTRACT(EPOCH FROM (now() - ultima_ok_at)))::float8 AS valor FROM platform.billing_checks
`;

export const SQL_LOJAS_SEM_PRECO = `
  SELECT count(*)::float8 AS valor
    FROM platform.subscriptions s
   CROSS JOIN (SELECT (now() AT TIME ZONE 'Africa/Luanda')::date AS dia) h
   WHERE s.estado IN ('ativa', 'em_atraso') AND s.assistente_parado_em IS NULL
     AND NOT EXISTS (SELECT 1 FROM platform.mensalidade_parcelas(s.tenant_id, platform.mensalidade_proximo_inicio(s.tenant_id, h.dia)) p
                      WHERE p.tipo = 'base')
`;

/** Só do que ainda se deve, de uma loja que ainda se cobra: de um mês pago já ninguém precisa do aviso. */
export const SQL_AVISO_POR_ENTREGAR = `
  SELECT coalesce(max(EXTRACT(EPOCH FROM (now() - d.executado_at))), 0)::float8 AS valor
    FROM platform.billing_dunning_steps d
    JOIN platform.billing_cycles c ON c.id = d.billing_cycle_id AND c.tenant_id = d.tenant_id
    JOIN platform.subscriptions s ON s.id = c.subscription_id AND s.estado IN ('ativa', 'em_atraso')
   WHERE d.entregue_at IS NULL AND c.estado IN ('cobranca_emitida', 'em_atraso') AND NOT ${HA_DECLARACAO}
`;

/** O «já transferi» mais antigo a que ninguém respondeu (KAM-605). Conta até o mês ficar pago: com uma só aprovação, quem espera continua a ser o dono. */
export const SQL_DECLARACAO_POR_VER = `
  SELECT coalesce(max(EXTRACT(EPOCH FROM (now() - k.declarado_at))), 0)::float8 AS valor
    FROM platform.billing_payment_claims k
    JOIN platform.billing_cycles c ON c.id = k.billing_cycle_id AND c.tenant_id = k.tenant_id
    JOIN platform.subscriptions s ON s.id = c.subscription_id AND s.estado <> 'cancelada'
   WHERE k.recusado_at IS NULL AND c.estado IN ('cobranca_emitida', 'em_atraso')
`;

export const SQL_PARAGENS_DO_DIA = `
  SELECT count(*)::float8 AS valor FROM platform.billing_dunning_steps d
   WHERE d.passo = 'paragem'
     AND (d.executado_at AT TIME ZONE 'Africa/Luanda')::date = (now() AT TIME ZONE 'Africa/Luanda')::date
`;

/** O que o `/metrics` serve. Vazio enquanto ninguém a liga. */
export class Mensalidade {
  readonly regua = new MetricasDaRegua();
  readonly #esperas = [
    new MetricaDaEspera(
      "mensalidade_parada_age_seconds", "Segundos desde a ultima volta boa da tarefa da mensalidade mais atrasada.",
      SQL_VOLTA_MAIS_ATRASADA, "mensalidade_por_ler",
    ),
    new MetricaDaEspera(
      "mensalidade_lojas_sem_preco", "Lojas activas sem preco para o proximo mes.", SQL_LOJAS_SEM_PRECO, "mensalidade_por_ler",
    ),
    new MetricaDaEspera(
      "mensalidade_aviso_por_entregar_age_seconds", "Idade do aviso da mensalidade mais antigo por entregar, em segundos.",
      SQL_AVISO_POR_ENTREGAR, "mensalidade_por_ler",
    ),
    new MetricaDaEspera(
      "mensalidade_declaracao_por_ver_age_seconds", "Idade da transferencia declarada mais antiga por responder, em segundos.",
      SQL_DECLARACAO_POR_VER, "mensalidade_por_ler",
    ),
    new MetricaDaEspera(
      "mensalidade_paragens_do_dia", "Assistentes parados hoje por falta de pagamento.", SQL_PARAGENS_DO_DIA, "mensalidade_por_ler",
    ),
  ];
  #ligada = false;

  ligar(): void {
    this.#ligada = true;
  }

  async ler(lote: Pick<ConjuntoDoLote, "query">, log: Pick<Logger, "error">): Promise<void> {
    for (const m of this.#esperas) await m.ler(lote, log);
  }

  exposicao(): string {
    return this.#ligada ? this.regua.exposicao() + this.#esperas.map((m) => m.exposicao()).join("") : "";
  }
}

/** A do processo: a volta escreve-a e o `/metrics` serve-a. */
export const MENSALIDADE = new Mensalidade();

/** O que uma volta tem para dizer, em números e nunca pela loja. */
export function registarVoltaDaRegua(log: Pick<Logger, "info" | "warn" | "error">, r: RelatorioDaRegua): void {
  if (r.criadas > 0) log.info({ outcome: "mensalidade_assinaturas_criadas" });
  for (const passo of new Set(r.passos.map((p) => p.passo))) log.info({ outcome: `mensalidade_${passo}` });
  if (r.retomados.length > 0) log.info({ outcome: "mensalidade_assistente_retomado" });
  if (r.adiadas.length > 0) log.warn({ outcome: "mensalidade_paragem_adiada" });
  if (r.falhas.length > 0) log.error({ outcome: "mensalidade_com_falhas", error_code: "regua_falhou" });
}

/**
 * Liga a régua, ou devolve `null` com a flag desligada. `sms` a `null` quer dizer que os SMS ao dono estão desligados:
 * cada aviso fica então como tarefa para uma pessoa, e ninguém pára sem os ter recebido.
 */
export function ligarRegua(o: {
  readonly lote: ConjuntoDoLote;
  readonly sms: OpcoesDaVolta | null;
  readonly env: Readonly<Record<string, string | undefined>>;
  readonly log: Pick<Logger, "info" | "warn" | "error">;
}): (() => Promise<void>) | null {
  if (!mensalidadeLigada(o.env)) return null;
  MENSALIDADE.ligar();
  const carteiro = o.sms === null ? null : carteiroDaMensalidade(o.sms);
  const paragem = paragemLigada(o.env);
  return agendar(
    async () => {
      const bd = await o.lote.connect();
      try {
        registarVoltaDaRegua(o.log, await correrRegua(bd as never, { agora: new Date(), carteiro, paragem, metricas: MENSALIDADE.regua }));
      } finally {
        bd.release();
      }
      await MENSALIDADE.ler(o.lote, o.log);
    },
    INTERVALO_DA_REGUA_MS,
    () => o.log.error({ outcome: "mensalidade_falhou", error_code: "regua_falhou" }),
  );
}
