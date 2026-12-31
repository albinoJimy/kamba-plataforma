/**
 * Há quanto tempo espera o que a KAMBÁ tem de decidir: o pagamento retido mais antigo (KAM-433), e a
 * loja ou a pessoa com as confirmações paradas há mais tempo (KAM-495).
 *
 * ```text
 * manual_retido_age_seconds                    gauge   a idade do mais antigo; 0 sem nenhum
 * manual_confirmacoes_suspensas_age_seconds    gauge   o mesmo, das suspensões por levantar
 * guia_numero_por_confirmar_age_seconds        gauge   o mesmo, dos números ligados e por conferir (KAM-541)
 * onboarding_activacao_parada_age_seconds      gauge   o mesmo, das lojas com o teste passado e por activar (KAM-547)
 * com_divergencias_abertas_age_seconds         gauge   o mesmo, das encomendas que não batem com o stock (KAM-044)
 * ```
 *
 * Um limite da loja reteve-o, o dono leu que a KAMBÁ verifica, e a encomenda fica por pagar até alguém
 * decidir pelo acesso de excepção (KAM-484). Lê-se da `platform.pagamentos_retidos()` (revisão `0129`), que é também
 * o que a lista mostra. A suspensão levanta-se pelo mesmo caminho. Sem etiquetas: qual é a loja lê-se na lista (`OBS-I`).
 *
 * **Uma leitura que falha tira a série**, em vez de deixar o último valor: um zero velho dizia que não
 * havia nada à espera. As regras `pagamentos_retidos_por_ler` e `confirmacoes_suspensas_por_ler` vêem a
 * falta delas.
 */

import { SQL_ACTIVACAO_PARADA } from "@kamba/core-ts/activacao";
import { SQL_NUMERO_POR_CONFIRMAR, SQL_PAGAMENTO_POR_FECHAR, SQL_SINCRONIZACAO_POR_ACABAR, SQL_SINCRONIZACAO_POR_PEDIR } from "@kamba/core-ts/guia";
import { SQL_NUMERO_POR_REGISTAR } from "@kamba/core-ts/onboarding";
import { codigoDaBase, type Logger } from "@kamba/core-ts/logger";
import type { ConjuntoDoLote } from "@kamba/core-ts/qualidade";

export const METRICA_DOS_RETIDOS = "manual_retido_age_seconds";
export const METRICA_DAS_SUSPENSAS = "manual_confirmacoes_suspensas_age_seconds";
export const SQL_IDADE_DOS_RETIDOS = `
  SELECT coalesce(max(EXTRACT(EPOCH FROM (now() - r.retido_at))), 0)::float8 AS valor
    FROM platform.pagamentos_retidos() r
`;

/** De todas as lojas, pelo papel do lote. */
export const SQL_IDADE_DAS_SUSPENSAS = `
  SELECT coalesce(max(EXTRACT(EPOCH FROM (now() - s.criado_at))), 0)::float8 AS valor
    FROM platform.payment_confirmation_suspensions s
   WHERE s.levantado_at IS NULL
`;

/** Um *gauge* que uma consulta dá numa linha, na coluna `valor`. */
export class MetricaDaEspera {
  readonly #nome: string;
  readonly #ajuda: string;
  readonly #sql: string;
  readonly #falhou: string;
  readonly #valores: readonly unknown[];
  #valor: number | null = null;

  constructor(nome: string, ajuda: string, sql: string, falhou: string, valores: readonly unknown[] = []) {
    this.#nome = nome;
    this.#ajuda = ajuda;
    this.#sql = sql;
    this.#falhou = falhou;
    this.#valores = valores;
  }

  async ler(lote: Pick<ConjuntoDoLote, "query">, log: Pick<Logger, "error">): Promise<void> {
    try {
      this.#valor = Number((await lote.query(this.#sql, [...this.#valores])).rows[0]?.["valor"]);
    } catch (erro) {
      this.#valor = null;
      log.error({ outcome: this.#falhou, error_code: codigoDaBase((erro as { code?: string }).code ?? "leitura_falhou") });
    }
  }

  exposicao(): string {
    const cabeca = `# HELP ${this.#nome} ${this.#ajuda}\n# TYPE ${this.#nome} gauge\n`;
    return this.#valor === null ? cabeca : `${cabeca}${this.#nome} ${this.#valor}\n`;
  }
}

/** As do processo: a volta escreve-as e o `/metrics` serve-as. */
export const RETIDOS = new MetricaDaEspera(
  METRICA_DOS_RETIDOS, "Idade do pagamento retido mais antigo, em segundos.", SQL_IDADE_DOS_RETIDOS, "retidos_por_ler",
);
export const NUMERO_POR_CONFIRMAR = new MetricaDaEspera(
  "guia_numero_por_confirmar_age_seconds", "Idade do numero de loja ligado ha mais tempo e por confirmar, em segundos.", SQL_NUMERO_POR_CONFIRMAR, "numeros_por_ler",
);
export const SINCRONIZACAO_POR_PEDIR = new MetricaDaEspera(
  "guia_sincronizacao_por_pedir_age_seconds", "Idade da ligacao mais antiga com a sincronizacao por aceitar pela Meta, em segundos.", SQL_SINCRONIZACAO_POR_PEDIR, "sincronizacoes_por_ler",
);
export const SINCRONIZACAO_POR_ACABAR = new MetricaDaEspera(
  "guia_sincronizacao_por_acabar_age_seconds", "Idade da ligacao mais antiga com a sincronizacao por acabar, em segundos.", SQL_SINCRONIZACAO_POR_ACABAR, "sincronizacoes_por_ler",
);
export const NUMERO_POR_REGISTAR = new MetricaDaEspera(
  "guia_numero_por_registar_age_seconds", "Idade do numero novo ligado ha mais tempo e por registar na Meta, em segundos.", SQL_NUMERO_POR_REGISTAR, "numeros_por_registar_por_ler",
);
export const PAGAMENTO_POR_FECHAR = new MetricaDaEspera(
  "guia_pagamento_por_fechar_age_seconds", "Idade da loja mais antiga a que so falta o pagamento a Meta, em segundos.", SQL_PAGAMENTO_POR_FECHAR, "pagamentos_por_fechar_por_ler",
);
export const ACTIVACAO_PARADA = new MetricaDaEspera(
  "onboarding_activacao_parada_age_seconds", "Idade do teste passado mais antigo de uma loja por activar, em segundos.", SQL_ACTIVACAO_PARADA, "activacao_parada_por_ler",
);
export const SUSPENSAS = new MetricaDaEspera(
  METRICA_DAS_SUSPENSAS, "Idade da suspensao de confirmacoes mais antiga por levantar, em segundos.", SQL_IDADE_DAS_SUSPENSAS, "suspensas_por_ler",
);
/** As lojas são as que a reconciliação visita: numa encerrada, ninguém a fechava (`SQL_LOJAS_A_RECONCILIAR` do COM). */
export const DIVERGENCIAS_ABERTAS = new MetricaDaEspera(
  "com_divergencias_abertas_age_seconds", "Idade da divergencia mais antiga por resolver entre as encomendas e o stock, em segundos.",
  `SELECT coalesce(max(EXTRACT(EPOCH FROM (now() - d.aberta_at))), 0)::float8 AS valor
     FROM platform.order_reconciliation_issues d JOIN platform.tenants t ON t.id = d.tenant_id
    WHERE d.estado = 'aberta' AND t.estado <> 'encerrado' AND t.deleted_at IS NULL`,
  "divergencias_por_ler",
);
