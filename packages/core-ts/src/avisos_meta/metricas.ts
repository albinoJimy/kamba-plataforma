/** As métricas dos avisos da Meta (KAM-441). Em memória, sem loja nem número em etiqueta nenhuma (`OBS-I`). */

import { KINDS_DE_GESTAO, type KindDeGestao } from "./leitura.ts";

export const METRICA_AVISOS = "meta_avisos_total";
export const METRICA_CANAIS_COM_AVISO = "canal_com_aviso_da_meta";
export const METRICA_LEITURAS_DA_QUALIDADE = "meta_leitura_da_qualidade_total";

/**
 * `aplicado`: mudou o que está guardado. `registado`: a Meta disse uma coisa que não muda nada. `repetido` e
 * `atrasado`: já se sabia, ou já se sabia mais. `sem_canal`: não é de um número nosso, ou é de uma conta que a loja deixou. `por_tratar`: o trabalho
 * esgotou as tentativas, e fica na fila à espera de alguém.
 */
export const DESFECHOS_DO_AVISO = ["aplicado", "registado", "repetido", "atrasado", "sem_canal", "por_tratar"] as const;
export type DesfechoDoAviso = (typeof DESFECHOS_DO_AVISO)[number];

/** Os da função `canais_com_aviso` da revisão `0168`. */
export const TIPOS_DE_AVISO_EM_VIGOR = [
  "conta_desactivada",
  "respostas_bloqueadas",
  "inicio_bloqueado",
  "conta_em_risco",
  "desligado",
  "qualidade_vermelha",
  "qualidade_amarela",
] as const;

export const DESFECHOS_DA_LEITURA = ["mudou", "igual", "sem_valor", "falhou"] as const;
export type DesfechoDaLeitura = (typeof DESFECHOS_DA_LEITURA)[number];

export class MetricasDosAvisosDaMeta {
  readonly #avisos = new Map<string, number>();
  readonly #leituras = new Map<DesfechoDaLeitura, number>(DESFECHOS_DA_LEITURA.map((d) => [d, 0]));
  #emVigor: ReadonlyMap<string, number> | null = null;

  contarAviso(kind: KindDeGestao, desfecho: DesfechoDoAviso): void {
    const chave = `${kind}:${desfecho}`;
    this.#avisos.set(chave, (this.#avisos.get(chave) ?? 0) + 1);
  }

  contarLeitura(d: DesfechoDaLeitura): void {
    this.#leituras.set(d, (this.#leituras.get(d) ?? 0) + 1);
  }

  /** `null` tira a série: um valor velho a fingir-se de novo cala um alerta. */
  observarEmVigor(contagens: ReadonlyMap<string, number> | null): void {
    this.#emVigor = contagens;
  }

  /** Quantos avisos com este desfecho, para os ensaios. */
  avisos(kind: KindDeGestao, desfecho: DesfechoDoAviso): number {
    return this.#avisos.get(`${kind}:${desfecho}`) ?? 0;
  }

  exposicao(): string {
    const linhas = [
      `# HELP ${METRICA_AVISOS} Avisos da Meta sobre os numeros das lojas, por evento e desfecho.`,
      `# TYPE ${METRICA_AVISOS} counter`,
      ...KINDS_DE_GESTAO.flatMap((k) =>
        DESFECHOS_DO_AVISO.map((d) => `${METRICA_AVISOS}{evento="${k}",desfecho="${d}"} ${this.avisos(k, d)}`),
      ),
      `# HELP ${METRICA_LEITURAS_DA_QUALIDADE} Leituras da qualidade de um numero na Graph, por desfecho.`,
      `# TYPE ${METRICA_LEITURAS_DA_QUALIDADE} counter`,
      ...DESFECHOS_DA_LEITURA.map((d) => `${METRICA_LEITURAS_DA_QUALIDADE}{desfecho="${d}"} ${this.#leituras.get(d) ?? 0}`),
    ];
    const emVigor = this.#emVigor;
    if (emVigor !== null) {
      linhas.push(
        `# HELP ${METRICA_CANAIS_COM_AVISO} Numeros com um aviso da Meta em vigor, por tipo, lidos da base.`,
        `# TYPE ${METRICA_CANAIS_COM_AVISO} gauge`,
        ...TIPOS_DE_AVISO_EM_VIGOR.map((t) => `${METRICA_CANAIS_COM_AVISO}{tipo="${t}"} ${emVigor.get(t) ?? 0}`),
      );
    }
    return `${linhas.join("\n")}\n`;
  }
}

export const METRICAS_DOS_AVISOS_DA_META = new MetricasDosAvisosDaMeta();
