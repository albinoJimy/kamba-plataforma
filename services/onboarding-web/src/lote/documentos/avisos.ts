/**
 * O aviso ao dono de um registo, do lado do lote (KAM-531).
 *
 * O lote decide e não tem o telefone, nem a chave dele (decisão do fundador de 2026-11-20). Por isso
 * escreve o que há a dizer na `platform.onboarding_aviso`, só com códigos, e pede ao `onboarding-web`,
 * que tem a chave, que mande o SMS. Um pedido que falha repete-se, com espera cada vez maior. A chave do
 * envio é a linha, e o mesmo pedido repetido não é outro SMS **enquanto o `onboarding-web` não reiniciar**,
 * que guarda as chaves em memória: se o SMS sair, a resposta se perder e ele reiniciar, o dono recebe dois.
 */

import { SQL_CASO_QUE_BLOQUEIA, type Aviso, type AvisoAoDono, type ConjuntoSql, type MotivoPublico } from "@kamba/core-ts/revisao";

import { CABECALHO_DO_LOTE } from "../interno.ts";

/** A rota do `onboarding-web`, fora da borda pública. */
export const CAMINHO_DO_AVISO = "/interno/aviso-do-registo";

/**
 * Um aviso por decisão: o lote reaplica efeitos, e o mesmo aviso escrito depois da última decisão de uma
 * pessoa é o mesmo aviso.
 */
export const SQL_ESCREVER_AVISO = `
  INSERT INTO platform.onboarding_aviso (onboarding_id, tenant_id, aviso, motivo_publico)
  SELECT c.id, c.tenant_id, $2, $3 FROM platform.onboarding_case c
   WHERE c.id = $1 AND NOT EXISTS (
     SELECT 1 FROM platform.onboarding_aviso a
      WHERE a.onboarding_id = c.id AND a.aviso = $2
        AND a.criado_at >= coalesce((SELECT max(l.em) FROM platform.review_case r
                                       JOIN platform.review_decision_log l ON l.case_id = r.id
                                      WHERE r.onboarding_id = c.id), '-infinity'))
`;

/**
 * As respostas que ninguém escreveu: a aprovação, a recusa sem pessoa (o terceiro ilegível, a categoria
 * proibida), e os documentos certos à espera dos contratos, que é também onde fica quem uma pessoa aprovou.
 * Lê-se do estado, e por isso um processo que morra entre decidir e avisar não perde o aviso. **Só as de
 * sete dias, e só de quem já entregou aqui**: ligar a flag não avisa quem já lá estava.
 */
export const SQL_ESCREVER_AVISOS_AUTOMATICOS = `
  INSERT INTO platform.onboarding_aviso (onboarding_id, tenant_id, aviso, motivo_publico)
  SELECT c.id, c.tenant_id, x.aviso,
         CASE WHEN x.aviso <> 'rejeitado' THEN NULL
              WHEN EXISTS (SELECT 1 FROM platform.screening_decision s
                            WHERE s.onboarding_id = c.id AND s.sujeito_tipo = 'categoria' AND s.decisao = 'bloqueada')
                   AND NOT platform.revisao_aprovada(c.id, c.tenant_id, 'categoria')
              THEN 'categoria_nao_permitida' ELSE 'nao_foi_possivel_validar' END
    FROM platform.onboarding_case c
   CROSS JOIN LATERAL (SELECT CASE WHEN c.fase = 'rejeitado' THEN 'rejeitado'
                                   WHEN c.fase IN ('kyc_pendente', 'em_revisao') THEN 'falta_aceitar'
                                   ELSE 'aprovado' END AS aviso) x
   WHERE c.fase IN ('kyc_pendente', 'em_revisao', 'rejeitado',
                    'aprovado', 'provisionando', 'lista_espera', 'aguarda_es', 'aguarda_catalogo')
     AND (x.aviso = 'falta_aceitar' OR c.fase_at > now() - interval '7 days')
     AND (EXISTS (SELECT 1 FROM platform.kyc_check k WHERE k.onboarding_id = c.id)
       OR (x.aviso = 'rejeitado' AND EXISTS (SELECT 1 FROM platform.screening_decision s
             WHERE s.onboarding_id = c.id AND s.sujeito_tipo = 'categoria' AND s.decisao = 'bloqueada')))
     -- Uma recusa nova, depois de um recurso ganho, avisa-se outra vez.
     AND NOT EXISTS (SELECT 1 FROM platform.onboarding_aviso a
                      WHERE a.onboarding_id = c.id
                        AND (a.aviso = x.aviso OR (x.aviso = 'rejeitado' AND a.aviso = 'recurso_decidido'))
                        AND (x.aviso <> 'rejeitado' OR a.criado_at >= c.fase_at))
     AND (x.aviso <> 'falta_aceitar' OR (
           platform.aprovacao_em_falta(c.id) = ARRAY['aceite']
           AND NOT EXISTS (SELECT 1 FROM platform.review_case r WHERE r.onboarding_id = c.id AND ${SQL_CASO_QUE_BLOQUEIA})))
     -- O caso decidido por uma pessoa avisa-se pelo efeito da decisao dela, que corre a seguir.
     AND NOT EXISTS (SELECT 1 FROM platform.review_case r
                      WHERE r.onboarding_id = c.id AND r.efeito_pendente_at IS NOT NULL)
  RETURNING id
`;

/** Os que faltam mandar, com espera a dobrar entre tentativas, até uma hora. */
export const SQL_AVISOS_POR_DAR = `
  SELECT a.id::text AS id, a.onboarding_id::text AS onboarding_id, a.aviso, a.motivo_publico
    FROM platform.onboarding_aviso a
   WHERE a.enviado_at IS NULL
     AND (a.tentado_at IS NULL OR a.tentado_at < now() - make_interval(mins => least(60, 2 ^ least(a.tentativas, 6))::int))
   ORDER BY a.criado_at LIMIT $1
`;

export const SQL_AVISO_TENTADO = `
  UPDATE platform.onboarding_aviso
     SET tentativas = tentativas + 1, tentado_at = clock_timestamp(),
         enviado_at = CASE WHEN $2 THEN clock_timestamp() END
   WHERE id = $1 AND enviado_at IS NULL
`;

/** A porta do aviso da fila de revisão: escreve a linha, e quem a manda é a volta. */
export class AvisoPelaBase implements AvisoAoDono {
  readonly #lote: ConjuntoSql;
  constructor(lote: ConjuntoSql) {
    this.#lote = lote;
  }

  async avisar(p: { readonly onboardingId: string; readonly aviso: Aviso; readonly motivoPublico: MotivoPublico | null }): Promise<void> {
    await this.#lote.query(SQL_ESCREVER_AVISO, [p.onboardingId, p.aviso, p.motivoPublico]);
  }
}

/** Manda um aviso. `true` só se o SMS saiu. */
export type MandarAviso = (a: { readonly id: string; readonly onboardingId: string; readonly aviso: string; readonly motivo: string | null }) => Promise<boolean>;

export function avisoPeloWeb(o: { readonly base: string; readonly credencial: string; readonly buscar?: typeof fetch }): MandarAviso {
  return async (a) => {
    const r = await (o.buscar ?? fetch)(`${o.base}${CAMINHO_DO_AVISO}`, {
      method: "POST",
      headers: { "content-type": "application/json", [CABECALHO_DO_LOTE]: o.credencial },
      body: JSON.stringify({ id: a.id, onboarding_id: a.onboardingId, aviso: a.aviso, motivo: a.motivo }),
      redirect: "error",
      signal: AbortSignal.timeout(20_000),
    });
    return r.status === 200;
  };
}

/** Escreve os automáticos e manda os que faltam. Devolve quantos ficaram por mandar. */
export async function darAvisos(lote: ConjuntoSql, mandar: MandarAviso, limite = 20): Promise<number> {
  await lote.query(SQL_ESCREVER_AVISOS_AUTOMATICOS);
  let falhados = 0;
  for (const l of (await lote.query<Record<string, string | null>>(SQL_AVISOS_POR_DAR, [limite])).rows) {
    const id = String(l["id"]);
    const saiu = await mandar({
      id, onboardingId: String(l["onboarding_id"]), aviso: String(l["aviso"]), motivo: l["motivo_publico"] ?? null,
    }).catch(() => false);
    await lote.query(SQL_AVISO_TENTADO, [id, saiu]);
    if (!saiu) falhados++;
  }
  return falhados;
}
