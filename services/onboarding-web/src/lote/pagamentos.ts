/**
 * O que a verificação dos pagamentos encontrou e ninguém viu, e há quanto tempo ela não corre (KAM-533).
 *
 * ```text
 * pay_anomalias_graves_por_ver              gauge   as de gravidade 3 ou mais que esperam por uma pessoa
 * pay_anomalias_por_ver_age_seconds         gauge   a idade da mais antiga por ver, de qualquer gravidade; 0 sem nenhuma
 * pay_registo_por_verificar_age_seconds     gauge   desde a última verificação do registo que correu bem
 * pay_anomalias_por_procurar_age_seconds    gauge   desde a última procura de anomalias que correu bem
 * com_reconciliacao_por_correr_age_seconds  gauge   desde a última reconciliação das encomendas que correu bem (KAM-044)
 * ```
 *
 * Lê-se da base e não das tarefas: se elas não correrem, também se vê. As três últimas ficam a zero onde a tarefa não
 * corre de propósito. Sem etiquetas: qual é a loja lê-se na consola (`OBS-I`).
 */

import { SEVERIDADE_QUE_ALERTA } from "@kamba/core-ts/pagamentos";

import { MetricaDaEspera } from "./retidos.ts";

const SQL_DESDE_A_ULTIMA = `
  SELECT CASE WHEN $2 THEN EXTRACT(EPOCH FROM (now() - v.ultima_ok_at)) ELSE 0 END::float8 AS valor
    FROM platform.payment_checks v
   WHERE v.verificacao = $1
`;

const corre = process.env["KAMBA_VERIFICACAO_DOS_PAGAMENTOS"] === "ligada";
const reconcilia = process.env["KAMBA_RECONCILIACAO_DAS_ENCOMENDAS"] === "ligada";

export const PAGAMENTOS: readonly MetricaDaEspera[] = [
  new MetricaDaEspera(
    "pay_anomalias_graves_por_ver", "Anomalias graves de pagamento que nenhuma pessoa viu.",
    "SELECT count(*)::float8 AS valor FROM platform.payment_anomalies a WHERE a.vista_at IS NULL AND a.gravidade >= $1",
    "anomalias_por_ler", [SEVERIDADE_QUE_ALERTA],
  ),
  new MetricaDaEspera(
    "pay_anomalias_por_ver_age_seconds", "Idade da anomalia de pagamento mais antiga por ver, em segundos.",
    `SELECT coalesce(max(EXTRACT(EPOCH FROM (now() - a.detectada_at))), 0)::float8 AS valor
       FROM platform.payment_anomalies a WHERE a.vista_at IS NULL`,
    "anomalias_por_ler",
  ),
  new MetricaDaEspera(
    "pay_registo_por_verificar_age_seconds", "Segundos desde a ultima verificacao do registo dos pagamentos que correu bem.",
    SQL_DESDE_A_ULTIMA, "voltas_dos_pagamentos_por_ler", ["registo", corre],
  ),
  new MetricaDaEspera(
    "pay_anomalias_por_procurar_age_seconds", "Segundos desde a ultima procura de anomalias de pagamento que correu bem.",
    SQL_DESDE_A_ULTIMA, "voltas_dos_pagamentos_por_ler", ["anomalias", corre],
  ),
  new MetricaDaEspera(
    "com_reconciliacao_por_correr_age_seconds", "Segundos desde a ultima reconciliacao das encomendas com o stock que correu bem.",
    SQL_DESDE_A_ULTIMA, "voltas_da_reconciliacao_por_ler", ["encomendas", reconcilia],
  ),
];
