/**
 * O que a releitura dos conteúdos deixou por fazer (KAM-499), lido da base e não da tarefa: se ela não correr,
 * também se vê.
 *
 * ```text
 * screening_por_ler_age_seconds   gauge   há quanto tempo espera o conteúdo mais antigo; 0 sem nenhum
 * screening_gasto_usd             gauge   o que o classificador custou em 30 dias, de tudo o que lê
 * screening_ilegiveis             gauge   os textos de que a releitura desistiu em 24 horas
 * screening_releitura_ligada      gauge   1 se a tarefa corre neste ambiente; sem ela, esperar é o esperado
 * ```
 *
 * Sem etiquetas: qual é a loja lê-se na `screening_decision` (`OBS-I`).
 */

import {
  politicaCorrente,
  SQL_GASTO_DO_SCREENING,
  SQL_IDADE_POR_LER,
  SQL_ILEGIVEIS,
} from "@kamba/core-ts/screening";

import { MetricaDaEspera } from "./retidos.ts";

/** De quanto em quanto tempo se lê: percorre o catálogo todo, e os alertas contam em horas. */
export const INTERVALO_DA_RELEITURA_MS = 300_000;

export const RELEITURA: readonly MetricaDaEspera[] = [
  new MetricaDaEspera(
    "screening_por_ler_age_seconds", "Idade do conteudo mais antigo por ler na politica corrente, em segundos.",
    SQL_IDADE_POR_LER, "conteudos_por_ler", [politicaCorrente().versao],
  ),
  new MetricaDaEspera(
    "screening_gasto_usd", "Custo do classificador do screening nos ultimos 30 dias, em USD.",
    SQL_GASTO_DO_SCREENING, "gasto_do_screening_por_ler",
  ),
  new MetricaDaEspera(
    "screening_ilegiveis", "Textos de que a releitura desistiu nas ultimas 24 horas.",
    SQL_ILEGIVEIS, "ilegiveis_por_ler",
  ),
  // Pela base, como as outras: faltam todas juntas, e o `conteudos_por_medir` vê-o.
  new MetricaDaEspera(
    "screening_releitura_ligada", "1 se a tarefa que rele os conteudos corre neste ambiente.",
    "SELECT $1::float8 AS valor", "releitura_por_medir", [process.env["KAMBA_RELEITURA_DOS_CONTEUDOS"] === "ligada" ? 1 : 0],
  ),
];
