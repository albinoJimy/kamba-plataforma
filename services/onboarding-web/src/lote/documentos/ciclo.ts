/**
 * A volta dos documentos das lojas novas (KAM-531): o que ficou a meio, os avisos ao dono, a limpeza, e
 * há quanto tempo espera o mais antigo.
 *
 * O caminho normal decide na hora em que o dono manda o quarto documento. A volta existe para o que
 * falhou então, e para a pessoa da KAMBÁ, cujas decisões o ciclo da fila aplica.
 */

import type { AntivirusClamd, CasosMortos, ServicoKyc } from "@kamba/core-ts/kyc";
import { codigoDaBase, type Logger } from "@kamba/core-ts/logger";
import type { ConjuntoSql } from "@kamba/core-ts/revisao";

import { MetricaDaEspera } from "../retidos.ts";
import { SQL_CALAR_AVISOS_DE_FECHO, abandonarParados } from "./abandono.ts";
import { SQL_AVISO_ULTRAPASSADO, darAvisos, type MandarAviso } from "./avisos.ts";
import type { DocumentosDoRegisto } from "./servico.ts";

/** Os registos com a categoria por avaliar, ou com os quatro documentos legíveis e algum por decidir. */
export const SQL_REGISTOS_POR_AVALIAR = `
  SELECT c.id::text AS id,
         (SELECT count(DISTINCT k.doc_tipo) = 4 AND bool_or(k.resultado = 'pendente') FROM platform.kyc_check k
           WHERE k.onboarding_id = c.id AND k.resultado <> 'ilegivel') AS completo
    FROM platform.onboarding_case c
   WHERE c.fase = 'kyc_pendente'
     AND (NOT EXISTS (SELECT 1 FROM platform.screening_decision s
                       WHERE s.onboarding_id = c.id AND s.sujeito_tipo = 'categoria')
       OR (EXISTS (SELECT 1 FROM platform.screening_decision s
                    WHERE s.onboarding_id = c.id AND s.sujeito_tipo = 'categoria' AND s.decisao <> 'permitida')
           AND NOT EXISTS (SELECT 1 FROM platform.review_case r
                            WHERE r.onboarding_id = c.id AND r.tipo = 'categoria'))
       OR (SELECT count(DISTINCT k.doc_tipo) = 4 AND bool_or(k.resultado = 'pendente') FROM platform.kyc_check k
            WHERE k.onboarding_id = c.id AND k.resultado <> 'ilegivel'))
   ORDER BY c.fase_at, c.id LIMIT $1
`;

/** Quantos dias sem mandar nada até um registo a meio se dar por abandonado. *Proposta*. */
export const DIAS_ATE_ABANDONAR = 30;

/**
 * Quem começou a mandar documentos e parou. Sem isto os documentos dele não se apagavam nunca: a limpeza só
 * olha para os recusados e os abandonados, e nada punha um registo em `abandonado` nesta fase. Fica de fora
 * quem espera por uma pessoa, e quem já só espera pelos contratos.
 *
 * É a regra de quem tem o `./abandono.ts` desligado. Com ele ligado não corre: fechava sem aviso quem o SMS não alcançou.
 */
export const SQL_ABANDONAR = `
  UPDATE platform.onboarding_case c SET fase = 'abandonado'
   WHERE c.fase = 'kyc_pendente' AND c.fase_at < now() - make_interval(days => $1)
     AND EXISTS (SELECT 1 FROM platform.kyc_check k WHERE k.onboarding_id = c.id AND k.extraido_enc IS NOT NULL)
     AND NOT EXISTS (SELECT 1 FROM platform.kyc_check k
                      WHERE k.onboarding_id = c.id AND k.criado_at >= now() - make_interval(days => $1))
     AND NOT EXISTS (SELECT 1 FROM platform.review_case r WHERE r.onboarding_id = c.id
                        AND r.estado IN ('em_triagem_automatica', 'aberto', 'em_analise', 'escalado', 'recurso_aberto'))
     AND 'kyc' = ANY(platform.aprovacao_em_falta(c.id))
`;

/** As chaves de abrir documentos gastas ou fora de prazo há mais de um dia. Quem viu está no `audit_log`. */
export const SQL_LIMPAR_CHAVES = `DELETE FROM platform.kyc_acesso WHERE expira_at < now() - interval '1 day'`;

export const METRICA_DO_REGISTO_PARADO = "registo_por_decidir_age_seconds";
export const METRICA_DAS_ASSINATURAS = "antivirus_assinaturas_age_seconds";
export const METRICA_DA_LIMPEZA = "registo_limpeza_age_seconds";
export const METRICA_DO_AVISO_POR_DAR = "registo_aviso_por_dar_age_seconds";

/**
 * O registo que espera há mais tempo pela KAMBÁ: um caso por decidir, ou os quatro documentos sem
 * decisão. **O que espera pelo dono não conta**, e depois de ele responder conta-se dessa hora. Um recurso
 * guarda a hora da fila da primeira decisão: conta-se do prazo dele, que se escreve quando se abre.
 */
export const SQL_REGISTO_PARADO = `
  SELECT coalesce(max(extract(epoch FROM now() - x.desde)), 0)::float8 AS valor FROM (
    SELECT greatest(r.fila_at, CASE WHEN r.estado = 'recurso_aberto' THEN least(now(), r.sla_due_at - interval '1 day') END, CASE WHEN u.decisao = 'pedir_info' THEN d.em END) AS desde
      FROM platform.review_case r
      LEFT JOIN LATERAL (SELECT l.decisao, l.em FROM platform.review_decision_log l
                          WHERE l.case_id = r.id ORDER BY l.em DESC LIMIT 1) u ON true
      LEFT JOIN LATERAL (SELECT min(k.criado_at) AS em FROM platform.kyc_check k
                          WHERE k.onboarding_id = r.onboarding_id AND k.criado_at > u.em) d ON true
     WHERE r.onboarding_id IS NOT NULL AND r.tipo IN ('kyc', 'categoria', 'duplicado')
       AND r.estado IN ('em_triagem_automatica', 'aberto', 'em_analise', 'escalado', 'recurso_aberto')
       AND NOT (coalesce(u.decisao, '') = 'pedir_info' AND d.em IS NULL)
    UNION ALL
    SELECT max(k.criado_at) FROM platform.onboarding_case c
      JOIN platform.kyc_check k ON k.onboarding_id = c.id AND k.resultado <> 'ilegivel'
     WHERE c.fase = 'kyc_pendente'
       AND NOT EXISTS (SELECT 1 FROM platform.review_case r WHERE r.onboarding_id = c.id AND r.tipo = 'kyc')
     GROUP BY c.id HAVING count(DISTINCT k.doc_tipo) = 4 AND bool_or(k.resultado = 'pendente')
  ) x
`;

export const SQL_AVISO_POR_DAR = `
  SELECT coalesce(max(extract(epoch FROM now() - a.criado_at)), 0)::float8 AS valor
    FROM platform.onboarding_aviso a WHERE a.enviado_at IS NULL AND NOT ${SQL_AVISO_ULTRAPASSADO}
`;

/** Só se escrevem com a flag ligada: desligada, a série não existe, e a regra que dá pela falta dela também não toca. */
export const REGISTO_PARADO = new MetricaDaEspera(
  METRICA_DO_REGISTO_PARADO, "Idade do registo de loja mais antigo por decidir, em segundos.", SQL_REGISTO_PARADO, "registos_por_ler",
);
export const AVISO_POR_DAR = new MetricaDaEspera(
  METRICA_DO_AVISO_POR_DAR, "Idade do aviso mais antigo por dar ao dono de um registo, em segundos.", SQL_AVISO_POR_DAR, "avisos_do_registo_por_ler",
);

/** De quando são as assinaturas do antivírus. Sem resposta dele não há série: um número velho dizia que ele está bem. */
export const ASSINATURAS = {
  idade: null as number | null,
  exposicao(): string {
    return this.idade === null ? "" : `# HELP ${METRICA_DAS_ASSINATURAS} Idade das assinaturas do antivirus, em segundos.\n# TYPE ${METRICA_DAS_ASSINATURAS} gauge\n${METRICA_DAS_ASSINATURAS} ${this.idade}\n`;
  },
};

/** Há quanto tempo a limpeza não corre até ao fim. Um documento que não se apaga é um prazo que não se cumpre. */
export const LIMPEZA = {
  em: null as number | null,
  exposicao(): string {
    return this.em === null ? "" : `# HELP ${METRICA_DA_LIMPEZA} Ha quanto tempo a limpeza dos documentos nao acaba sem falhas, em segundos.\n# TYPE ${METRICA_DA_LIMPEZA} gauge\n${METRICA_DA_LIMPEZA} ${Math.round((Date.now() - this.em) / 1000)}\n`;
  },
};

/** A flag, dita como série: é o que deixa a regra distinguir «desligado» de «ligado e ninguém o mede». */
export const ENTREGA = {
  ligada: false,
  exposicao(): string {
    return `# HELP registo_documentos_ligado 1 com a entrega dos documentos ligada na configuracao.\n# TYPE registo_documentos_ligado gauge\nregisto_documentos_ligado ${this.ligada ? 1 : 0}\n`;
  },
};

export interface OpcoesDoCicloDosDocumentos {
  readonly lote: ConjuntoSql;
  readonly documentos: Pick<DocumentosDoRegisto, "avaliar" | "categoria">;
  readonly kyc: Pick<ServicoKyc, "purgar">;
  readonly mortos: CasosMortos;
  readonly mandar: MandarAviso;
  readonly antivirus: Pick<AntivirusClamd, "assinaturas">;
  readonly log: Pick<Logger, "info" | "error">;
  readonly limite?: number;
  /** Fechar os registos parados há 14 dias (KAM-537). Sem ele, só a regra dos 30. */
  readonly abandono?: boolean;
}

export class CicloDosDocumentos {
  readonly #o: OpcoesDoCicloDosDocumentos;
  #aCorrer: Promise<void> | null = null;

  constructor(opcoes: OpcoesDoCicloDosDocumentos) {
    this.#o = opcoes;
  }

  /** Uma volta. Duas não se sobrepõem, e um passo que falha não pára os outros. */
  correr(): Promise<void> {
    return (this.#aCorrer ??= this.#volta().finally(() => (this.#aCorrer = null)));
  }

  async #volta(): Promise<void> {
    const { lote, log, documentos } = this.#o;
    await this.#passo("documentos_avaliar_falhou", async () => {
      const porAvaliar = (await lote.query<{ id: string; completo: boolean | null }>(SQL_REGISTOS_POR_AVALIAR, [this.#o.limite ?? 200])).rows;
      for (const r of porAvaliar) {
        await this.#passo("documentos_avaliar_falhou", () =>
          r.completo === true ? documentos.avaliar(r.id) : documentos.categoria(r.id),
        );
      }
    });
    await this.#passo("documentos_avisar_falhou", async () => {
      if (this.#o.abandono !== true) await lote.query(SQL_CALAR_AVISOS_DE_FECHO);
      const falhados = await darAvisos(lote, this.#o.mandar);
      if (falhados > 0) log.error({ outcome: "documentos_avisar_falhou", error_code: "aviso_por_dar" });
    });
    LIMPEZA.em ??= Date.now();
    // Antes da limpeza, e com ela: um registo que não fecha é um documento que não se apaga.
    let porFechar = false;
    if (this.#o.abandono === true) {
      porFechar = true;
      await this.#passo("registos_abandonar_falhou", async () => {
        const { avisados, abandonados, falhados } = await abandonarParados(lote);
        for (let i = 0; i < abandonados; i++) log.info({ outcome: "registo_abandonado" });
        if (avisados > 0) log.info({ outcome: "registos_por_fechar_avisados" });
        if (falhados > 0) log.error({ outcome: "registos_abandonar_falhou", error_code: "registo_por_fechar" });
        porFechar = falhados > 0;
      });
    }
    await this.#passo("documentos_purgar_falhou", async () => {
      if (this.#o.abandono !== true) await lote.query(SQL_ABANDONAR, [DIAS_ATE_ABANDONAR]);
      if ((await this.#o.kyc.purgar(this.#o.mortos)) > 0) log.info({ outcome: "documentos_apagados" });
      await lote.query(SQL_LIMPAR_CHAVES);
      if (!porFechar) LIMPEZA.em = Date.now();
    });
    // So depois da resposta: posta a nulo antes, a serie desaparecia de quem lesse as metricas a meio da volta.
    let idade: number | null = null;
    await this.#passo("antivirus_sem_resposta", async () => {
      idade = Math.max(0, Math.round((Date.now() - (await this.#o.antivirus.assinaturas()).getTime()) / 1000));
    });
    ASSINATURAS.idade = idade;
    await REGISTO_PARADO.ler(lote, log);
    await AVISO_POR_DAR.ler(lote, log);
  }

  async #passo(nome: string, fazer: () => Promise<void>): Promise<void> {
    try {
      await fazer();
    } catch (erro) {
      // O nome e o código, nunca a mensagem: pode levar o que a base disse da linha.
      const codigo = (erro as { code?: unknown }).code;
      this.#o.log.error({ outcome: nome, error_code: typeof codigo === "string" ? codigoDaBase(codigo) : erro instanceof Error ? erro.name : "desconhecido" });
    }
  }

  agendar(intervaloMs: number): () => void {
    void this.correr();
    const t = setInterval(() => void this.correr(), intervaloMs);
    t.unref();
    return () => clearInterval(t);
  }
}
