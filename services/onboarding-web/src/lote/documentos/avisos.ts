/**
 * O aviso ao dono de um registo, do lado do lote (KAM-531).
 *
 * O lote decide e não tem o telefone, nem a chave dele (decisão do fundador de 2026-11-20). Por isso
 * escreve o que há a dizer na `platform.onboarding_aviso`, só com códigos, e pede ao `onboarding-web`,
 * que tem a chave, que mande o SMS. Um pedido que falha repete-se, com espera cada vez maior. A chave do
 * envio é a linha: quem manda o SMS escreve logo nela que saiu (KAM-538), e o lote só pede as que não o dizem.
 * Fica um caso: o `onboarding-web` morrer entre o SMS sair e a escrita, e aí o dono recebe dois.
 */

import { SQL_CASO_QUE_BLOQUEIA, type Aviso, type AvisoAoDono, type ConjuntoSql, type MotivoPublico } from "@kamba/core-ts/revisao";
import { AvisoDeSancaoSemDestinoError, type AvisoDeSancao, type MotivoPublicoDaSancao } from "@kamba/core-ts/trust";

import { CABECALHO_DO_LOTE } from "../interno.ts";
import { SQL_AVISO_DE_FECHO_VALE } from "./abandono.ts";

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
 * proibida), os documentos certos à espera dos contratos, que é também onde fica quem uma pessoa aprovou, a
 * loja criada a que falta o número, e o registo cancelado ou abandonado (KAM-538). A criação e o cancelamento são da saga
 * (KAM-530), que só muda a fase: por isso o aviso não depende de ela o pedir.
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
                                   WHEN c.fase = 'aguarda_es' THEN 'ligar_numero'
                                   WHEN c.fase = 'cancelado' THEN 'cancelado'
                                   WHEN c.fase = 'abandonado' THEN 'abandonado'
                                   ELSE 'aprovado' END AS aviso) x
    -- Quem espera vez na fila da Meta so se avisa quando ela chega (KAM-095), e essa hora vale pela da fase.
    LEFT JOIN platform.waitlist_entry w ON w.onboarding_id = c.id AND c.fase = 'aguarda_es'
   WHERE c.fase IN ('kyc_pendente', 'em_revisao', 'rejeitado', 'aprovado', 'provisionando', 'aguarda_es', 'cancelado', 'abandonado')
     AND (w.estado IS NULL OR w.estado <> 'aguardando')
     AND (x.aviso = 'falta_aceitar' OR greatest(c.fase_at, w.convidado_em) > now() - interval '7 days')
     AND (EXISTS (SELECT 1 FROM platform.kyc_check k WHERE k.onboarding_id = c.id)
       OR (x.aviso = 'rejeitado' AND EXISTS (SELECT 1 FROM platform.screening_decision s
             WHERE s.onboarding_id = c.id AND s.sujeito_tipo = 'categoria' AND s.decisao = 'bloqueada')))
     -- Uma recusa nova, depois de um recurso ganho, avisa-se outra vez.
     AND NOT EXISTS (SELECT 1 FROM platform.onboarding_aviso a
                      WHERE a.onboarding_id = c.id
                        AND (a.aviso = x.aviso OR (x.aviso = 'rejeitado' AND a.aviso = 'recurso_decidido'))
                        AND (x.aviso <> 'rejeitado' OR a.criado_at >= c.fase_at)
                        AND a.criado_at >= coalesce(w.convidado_em, '-infinity'))
     AND (x.aviso <> 'falta_aceitar' OR (
           platform.aprovacao_em_falta(c.id) = ARRAY['aceite']
           AND NOT EXISTS (SELECT 1 FROM platform.review_case r WHERE r.onboarding_id = c.id AND ${SQL_CASO_QUE_BLOQUEIA})))
     -- O caso decidido por uma pessoa avisa-se pelo efeito da decisao dela, que corre a seguir.
     AND NOT EXISTS (SELECT 1 FROM platform.review_case r
                      WHERE r.onboarding_id = c.id AND r.efeito_pendente_at IS NOT NULL)
  RETURNING id
`;

/** As horas a que o KAM-017 manda lembrar uma sincronização por acabar. A falha, às 24, é ele que a escreve no guia. */
const HORAS_DO_LEMBRETE = 12;

/** O que o guia de ligação do número (`g`) tem a dizer ao dono agora, ou nulo. */
const AVISO_DO_GUIA = `CASE WHEN g.estado = 'desligado' THEN 'reconectar'
       WHEN g.estado = 'falhado' AND g.motivo = 'sincronizacao_vencida' THEN 'sincronizacao_falhou'
       WHEN g.estado = 'a_sincronizar' AND greatest(g.numero_ligado_at, g.iniciado_at) <= now() - interval '${HORAS_DO_LEMBRETE} hours'
         THEN 'sincronizacao_lembrete' END`;

/**
 * As fases em que o guia ainda fala com o dono. São três, porque o registo passa a `aguarda_catalogo` na volta a seguir a
 * nascer o canal, muito antes das doze horas.
 */
const FASES_DO_GUIA = "('aguarda_es', 'aguarda_catalogo', 'aguarda_teste')";

/**
 * Os três avisos do guia (KAM-550), lidos do estado dele: quem o muda não precisa de os pedir, e um processo que morra
 * não os perde. **Um por tentativa de ligação**, que começa no `iniciado_at`.
 *
 * Só até a loja abrir. A uma loja aberta que perca o número avisa o KAM-441 (`numero_parado`), e dois SMS sobre o mesmo
 * eram um a mais. Nas três a página do registo deixa ligar outra vez (KAM-543), e é para lá que os textos mandam o dono.
 */
export const SQL_ESCREVER_AVISOS_DO_GUIA = `
  INSERT INTO platform.onboarding_aviso (onboarding_id, tenant_id, aviso)
  SELECT c.id, c.tenant_id, x.aviso
    FROM platform.onboarding_guia g JOIN platform.onboarding_case c ON c.id = g.onboarding_id
   CROSS JOIN LATERAL (SELECT ${AVISO_DO_GUIA} AS aviso) x
   WHERE x.aviso IS NOT NULL AND c.fase IN ${FASES_DO_GUIA} AND g.actualizado_at > now() - interval '7 days'
     AND NOT EXISTS (SELECT 1 FROM platform.onboarding_aviso a
                      WHERE a.onboarding_id = c.id AND a.aviso = x.aviso AND a.criado_at >= coalesce(g.iniciado_at, '-infinity'))
  RETURNING id
`;

/**
 * Um aviso que já não é verdade, e por isso não sai nem conta como por dar. São dois casos: falhou e há um mais
 * novo do mesmo registo, ou o registo já não está onde o aviso diz. Sem isto, com o SMS em baixo, o «foi
 * aprovado» de ontem chegava depois do «foi cancelado» de hoje, e o «falta ligar o número» a quem já o ligou.
 */
export const SQL_AVISO_ULTRAPASSADO = `((a.tentativas > 0 AND EXISTS (
  SELECT 1 FROM platform.onboarding_aviso n WHERE n.onboarding_id = a.onboarding_id AND n.criado_at > a.criado_at))
  -- Suspensa e reposta desmentem-se uma à outra: só a última vale, e só enquanto é notícia (KAM-540).
  OR (a.aviso IN ('loja_suspensa', 'loja_reposta') AND (a.criado_at < now() - interval '7 days' OR EXISTS (
       SELECT 1 FROM platform.onboarding_aviso n WHERE n.onboarding_id = a.onboarding_id
          AND n.aviso IN ('loja_suspensa', 'loja_reposta') AND n.criado_at > a.criado_at)))
  OR NOT EXISTS (SELECT 1 FROM platform.onboarding_case f WHERE f.id = a.onboarding_id AND CASE a.aviso
       WHEN 'aprovado' THEN f.fase IN ('aprovado', 'provisionando')
       WHEN 'falta_aceitar' THEN f.fase IN ('kyc_pendente', 'em_revisao')
       WHEN 'ligar_numero' THEN (f.fase = 'aguarda_es' AND NOT EXISTS (
         SELECT 1 FROM platform.waitlist_entry w WHERE w.onboarding_id = f.id AND w.estado = 'aguardando'))
         -- Depois desse passo só falta o número a quem uma pessoa o soltou ou está a meio de ligar outro: o guia fica sem ele (KAM-540).
         OR (f.fase IN ('aguarda_catalogo', 'aguarda_teste') AND EXISTS (
         SELECT 1 FROM platform.onboarding_guia g WHERE g.onboarding_id = f.id AND g.phone_number_id IS NULL))
       WHEN 'rejeitado' THEN f.fase = 'rejeitado' AND NOT EXISTS (
         SELECT 1 FROM platform.review_case r WHERE r.onboarding_id = f.id AND r.estado = 'recurso_aberto')
       WHEN 'pedir_info' THEN f.fase = 'kyc_pendente' AND NOT EXISTS (
         SELECT 1 FROM platform.kyc_check k WHERE k.onboarding_id = f.id AND k.criado_at > a.criado_at AND k.resultado <> 'ilegivel')
       WHEN 'cancelado' THEN f.fase = 'cancelado'
       WHEN 'abandonado' THEN f.fase = 'abandonado'
       WHEN 'vai_fechar' THEN ${SQL_AVISO_DE_FECHO_VALE}
       WHEN 'loja_suspensa' THEN EXISTS (SELECT 1 FROM platform.tenants t WHERE t.id = f.tenant_id AND t.estado = 'suspenso')
         AND EXISTS (SELECT 1 FROM platform.ts_sanction s WHERE s.tenant_id = f.tenant_id AND s.passo = 'suspensao' AND s.recurso_de IS NULL
           AND NOT EXISTS (SELECT 1 FROM platform.ts_sanction d
                            WHERE d.tenant_id = s.tenant_id AND d.recurso_de = s.id AND d.recurso_estado = 'provido'))
       WHEN 'loja_reposta' THEN EXISTS (SELECT 1 FROM platform.tenants t WHERE t.id = f.tenant_id AND t.estado = 'ativo')
       WHEN 'recurso_decidido' THEN true
       ELSE f.fase IN ${FASES_DO_GUIA} AND EXISTS (SELECT 1 FROM platform.onboarding_guia g
              WHERE g.onboarding_id = f.id AND a.criado_at >= coalesce(g.iniciado_at, '-infinity') AND ${AVISO_DO_GUIA} = a.aviso) END))`;

/** Os que faltam mandar, com espera a dobrar entre tentativas, até uma hora. */
export const SQL_AVISOS_POR_DAR = `
  SELECT a.id::text AS id, a.onboarding_id::text AS onboarding_id, a.aviso, a.motivo_publico
    FROM platform.onboarding_aviso a
   WHERE a.enviado_at IS NULL AND NOT ${SQL_AVISO_ULTRAPASSADO}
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

/**
 * O aviso da suspensão de uma loja, e do fim dela, por uma pessoa (KAM-540). **Alternam**: o lote reaplica efeitos, e o que
 * repete o último não se escreve outra vez. A `loja_reposta` só responde a uma `loja_suspensa`, e só com a loja a vender: o
 * recurso aceite de uma limitação, ou uma loja que a mensalidade ainda pára, não dizem «voltou». Uma loja sem registo não tem
 * para onde se avisar.
 */
export const SQL_ESCREVER_AVISO_DA_SANCAO = `
  INSERT INTO platform.onboarding_aviso (onboarding_id, tenant_id, aviso)
  SELECT c.id, c.tenant_id, $2::text FROM platform.onboarding_case c
   CROSS JOIN LATERAL (SELECT (SELECT a.aviso FROM platform.onboarding_aviso a
                                WHERE a.onboarding_id = c.id AND a.aviso IN ('loja_suspensa', 'loja_reposta')
                                ORDER BY a.criado_at DESC, a.id DESC LIMIT 1) AS aviso) ultimo
   WHERE c.tenant_id = $1 AND CASE $2::text
     WHEN 'loja_suspensa' THEN ultimo.aviso IS DISTINCT FROM 'loja_suspensa'
     ELSE ultimo.aviso = 'loja_suspensa' AND EXISTS (SELECT 1 FROM platform.tenants t WHERE t.id = c.tenant_id AND t.estado = 'ativo') END
`;

const AVISO_DA_SANCAO: Readonly<Partial<Record<MotivoPublicoDaSancao, Aviso>>> = {
  loja_suspensa: "loja_suspensa",
  recurso_aceite: "loja_reposta",
};

/**
 * A porta do aviso de uma sanção: escreve a linha, e quem a manda é a volta. Escreve mesmo com a entrega de documentos
 * desligada, quando ninguém manda: sem a linha, o lote repetia a decisão sem fim. As outras sanções continuam sem via.
 */
export class AvisoDeSancaoPelaBase implements AvisoDeSancao {
  readonly #lote: Pick<ConjuntoSql, "query">;
  constructor(lote: Pick<ConjuntoSql, "query">) {
    this.#lote = lote;
  }

  async avisar(p: { readonly tenantId: string; readonly motivo: MotivoPublicoDaSancao }): Promise<void> {
    const aviso = AVISO_DA_SANCAO[p.motivo];
    if (aviso === undefined) throw new AvisoDeSancaoSemDestinoError();
    await this.#lote.query(SQL_ESCREVER_AVISO_DA_SANCAO, [p.tenantId, aviso]);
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
  await lote.query(SQL_ESCREVER_AVISOS_DO_GUIA);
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
