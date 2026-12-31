/**
 * Os meses seguintes das tabelas partidas por mês (KAM-582), no `onboarding-lote`.
 *
 * ```text
 * base_particao_existe{tabela,mes}      gauge   1 se o mês tem partição: `corrente`, `seguinte` e `segundo`
 * base_particao_omissao_bytes{tabela}   gauge   o que a partição por omissão ocupa; acima de zero, recebeu linhas
 * ```
 *
 * Lê-se do catálogo da base, e não do resultado da tarefa que cria os meses: uma tarefa que nem arrancou também se
 * vê. As tabelas também saem de lá, e por isso uma nova entra sem ninguém a escrever. O catálogo lê-se com qualquer
 * papel; as linhas da partição por omissão não, e daí os bytes. Depois de se apagarem linhas podem não descer.
 *
 * Ficam de fora, sem erro, as partidas por mais de uma coluna, por uma expressão, ou por mês só no segundo nível.
 *
 * O `corrente` a 0 é normal no primeiro mês de uma base: as linhas dele já estavam na partição por omissão.
 *
 * Uma leitura que falha tira as séries, e a regra `particoes_por_medir` vê a falta.
 */

import { codigoDaBase, type Logger } from "@kamba/core-ts/logger";
import type { ConjuntoDoLote } from "@kamba/core-ts/qualidade";

export const METRICA_DAS_PARTICOES = "base_particao_existe";
export const METRICA_DA_OMISSAO = "base_particao_omissao_bytes";

export const MESES_DAS_PARTICOES = ["corrente", "seguinte", "segundo"] as const;
type MesDaParticao = (typeof MESES_DAS_PARTICOES)[number];

/**
 * Só as tabelas partidas por intervalos de uma data. Um mês conta quando as partições o cobrem todo, seja qual for
 * o nome delas; os limites `MINVALUE` e `MAXVALUE` são sem fim. Os meses são os de UTC, como no `db/particoes.py`.
 */
export const SQL_DAS_PARTICOES = `
  WITH pais AS (
    SELECT p.partrelid, p.partdefid, n.nspname || '.' || c.relname AS tabela, a.atttypid = 'timestamptz'::regtype AS com_fuso
      FROM pg_partitioned_table p
      JOIN pg_class c ON c.oid = p.partrelid
      JOIN pg_namespace n ON n.oid = c.relnamespace
      JOIN pg_attribute a ON a.attrelid = p.partrelid AND a.attnum = p.partattrs[0]
     WHERE p.partstrat = 'r' AND p.partnatts = 1 AND NOT c.relispartition
       AND a.atttypid IN ('timestamptz'::regtype, 'timestamp'::regtype, 'date'::regtype)
  ), limites AS (
    SELECT pais.partrelid, pais.com_fuso,
           regexp_match(pg_get_expr(f.relpartbound, f.oid),
                        '^FOR VALUES FROM \\((?:''([^'']+)''|MINVALUE)\\) TO \\((?:''([^'']+)''|MAXVALUE)\\)$') AS l
      FROM pais
      JOIN pg_inherits i ON i.inhparent = pais.partrelid
      JOIN pg_class f ON f.oid = i.inhrelid
     WHERE f.oid <> pais.partdefid
  ), cobertos AS (
    SELECT partrelid,
           range_agg(tstzrange(CASE WHEN com_fuso THEN l[1]::timestamptz ELSE l[1]::timestamp AT TIME ZONE 'UTC' END,
                               CASE WHEN com_fuso THEN l[2]::timestamptz ELSE l[2]::timestamp AT TIME ZONE 'UTC' END)) AS meses
      FROM limites WHERE l IS NOT NULL GROUP BY partrelid
  ), inicio AS (
    SELECT date_trunc('month', now() AT TIME ZONE 'UTC') AS mes
  )
  SELECT pais.tabela, m.mes,
         coalesce(cobertos.meses @> tstzrange((inicio.mes + make_interval(months => m.n)) AT TIME ZONE 'UTC',
                                              (inicio.mes + make_interval(months => m.n + 1)) AT TIME ZONE 'UTC'), false) AS existe,
         coalesce(pg_relation_size(pais.partdefid), 0)::float8 AS omissao
    FROM pais
   CROSS JOIN inicio
   CROSS JOIN (VALUES ('corrente', 0), ('seguinte', 1), ('segundo', 2)) AS m(mes, n)
    LEFT JOIN cobertos USING (partrelid)
   ORDER BY pais.tabela, m.n
`;

interface MesLido {
  readonly tabela: string;
  readonly mes: MesDaParticao;
  readonly existe: boolean;
  readonly omissao: number;
}

export class ParticoesDaBase {
  #lidos: readonly MesLido[] = [];

  async ler(lote: Pick<ConjuntoDoLote, "query">, log: Pick<Logger, "error">): Promise<void> {
    try {
      this.#lidos = (await lote.query(SQL_DAS_PARTICOES, [])).rows as unknown as readonly MesLido[];
    } catch (erro) {
      this.#lidos = [];
      log.error({ outcome: "particoes_por_ler", error_code: codigoDaBase((erro as { code?: string }).code ?? "leitura_falhou") });
    }
  }

  exposicao(): string {
    const existe = this.#lidos.map((l) => `${METRICA_DAS_PARTICOES}{tabela="${l.tabela}",mes="${l.mes}"} ${l.existe ? 1 : 0}\n`);
    const omissao = this.#lidos
      .filter((l) => l.mes === "corrente")
      .map((l) => `${METRICA_DA_OMISSAO}{tabela="${l.tabela}"} ${l.omissao}\n`);
    return (
      `# HELP ${METRICA_DAS_PARTICOES} 1 se o mes tem particao, por tabela partida.\n# TYPE ${METRICA_DAS_PARTICOES} gauge\n` +
      existe.join("") +
      `# HELP ${METRICA_DA_OMISSAO} O que a particao por omissao ocupa; acima de zero, recebeu linhas.\n# TYPE ${METRICA_DA_OMISSAO} gauge\n` +
      omissao.join("")
    );
  }
}

/** A do processo, como as `RETIDOS`. */
export const PARTICOES = new ParticoesDaBase();
