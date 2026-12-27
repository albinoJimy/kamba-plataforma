/**
 * A volta dos documentos das lojas novas (KAM-531): o que ficou a meio, os avisos ao dono, a limpeza, e
 * há quanto tempo espera o mais antigo.
 *
 * O caminho normal decide na hora em que o dono manda o quarto documento. A volta existe para o que
 * falhou então, e para a pessoa da KAMBÁ, cujas decisões o ciclo da fila aplica.
 */

import type { AntivirusClamd, CasosMortos, ServicoKyc } from "@kamba/core-ts/kyc";
import type { Logger } from "@kamba/core-ts/logger";
import type { ConjuntoSql } from "@kamba/core-ts/revisao";

import { MetricaDaEspera } from "../retidos.ts";
import { darAvisos, type MandarAviso } from "./avisos.ts";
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

/** As chaves de abrir documentos gastas ou fora de prazo há mais de um dia. Quem viu está no `audit_log`. */
export const SQL_LIMPAR_CHAVES = `DELETE FROM platform.kyc_acesso WHERE expira_at < now() - interval '1 day'`;

export const METRICA_DO_REGISTO_PARADO = "registo_por_decidir_age_seconds";
export const METRICA_DAS_ASSINATURAS = "antivirus_assinaturas_age_seconds";
export const METRICA_DO_AVISO_POR_DAR = "registo_aviso_por_dar_age_seconds";

/**
 * O registo que espera há mais tempo pela KAMBÁ: um caso por decidir, ou os quatro documentos sem
 * decisão. **O que espera pelo dono não conta**, e depois de ele responder conta-se dessa hora.
 */
export const SQL_REGISTO_PARADO = `
  SELECT coalesce(max(extract(epoch FROM now() - x.desde)), 0)::float8 AS valor FROM (
    SELECT greatest(r.fila_at, CASE WHEN u.decisao = 'pedir_info' THEN d.em END) AS desde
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
     GROUP BY c.id HAVING count(DISTINCT k.doc_tipo) = 4 AND bool_or(k.resultado = 'pendente')
  ) x
`;

export const SQL_AVISO_POR_DAR = `
  SELECT coalesce(max(extract(epoch FROM now() - a.criado_at)), 0)::float8 AS valor
    FROM platform.onboarding_aviso a WHERE a.enviado_at IS NULL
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
      const falhados = await darAvisos(lote, this.#o.mandar);
      if (falhados > 0) log.error({ outcome: "documentos_avisar_falhou", error_code: "aviso_por_dar" });
    });
    await this.#passo("documentos_purgar_falhou", async () => {
      if ((await this.#o.kyc.purgar(this.#o.mortos)) > 0) log.info({ outcome: "documentos_apagados" });
      await lote.query(SQL_LIMPAR_CHAVES);
    });
    ASSINATURAS.idade = null;
    await this.#passo("antivirus_sem_resposta", async () => {
      ASSINATURAS.idade = Math.max(0, Math.round((Date.now() - (await this.#o.antivirus.assinaturas()).getTime()) / 1000));
    });
    await REGISTO_PARADO.ler(lote, log);
    await AVISO_POR_DAR.ler(lote, log);
  }

  async #passo(nome: string, fazer: () => Promise<void>): Promise<void> {
    try {
      await fazer();
    } catch (erro) {
      // O nome e o código, nunca a mensagem: pode levar o que a base disse da linha.
      const codigo = (erro as { code?: unknown }).code;
      this.#o.log.error({ outcome: nome, error_code: typeof codigo === "string" ? codigo : erro instanceof Error ? erro.name : "desconhecido" });
    }
  }

  agendar(intervaloMs: number): () => void {
    void this.correr();
    const t = setInterval(() => void this.correr(), intervaloMs);
    t.unref();
    return () => clearInterval(t);
  }
}
