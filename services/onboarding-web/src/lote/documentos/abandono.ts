/**
 * Fechar os registos de loja que o dono deixou parados (KAM-537, ponto b).
 *
 * ```text
 * dia 0    o último passo do dono, ou a última resposta da KAMBÁ
 * dia 11   aviso por SMS, `vai_fechar`
 * dia 14   `abandonado`, e o que se criou apaga-se pelo caminho do KAM-530
 * ```
 *
 * **Desligado por omissão** (`KAMBA_ABANDONO_DOS_REGISTOS=ligado`). Sem ele fica a regra dos 30 dias do `./ciclo.ts`; com ele, essa não corre.
 *
 * ## Só quem espera pelo dono
 *
 * Um registo que espera por uma pessoa da KAMBÁ, pela Meta ou por nós nunca fecha por tempo: um caso de revisão aberto, uma
 * decisão por aplicar, os quatro documentos por avaliar, os contratos por publicar, a vez na fila da Meta. A excepção é o
 * caso em que uma pessoa pediu um documento e o dono não o mandou: a vez é dele, e o caso de revisão fecha com o registo. Uma
 * loja com um canal ligado também nunca fecha por aqui.
 *
 * Os dias contam-se de quando a vez passou a ser dele: o tempo em que esperou por nós não conta contra ele.
 *
 * ## Sem aviso enviado não se fecha
 *
 * Os três dias contam desde que o SMS saiu, e não do dia 11: com os SMS em baixo ninguém fecha. Um aviso serve sete dias para
 * fechar; depois disso avisa-se outra vez. Um passo do dono depois do aviso recomeça a conta, e entrar com o código é um passo. A excepção são `registo` e `otp_pendente`: aí o telefone ainda não provou ser de quem se inscreveu, e
 * um SMS ia para quem não pediu nada. Essas duas fases fecham sem aviso, e não há lá nada criado que se perca.
 */

import { comTenant } from "@kamba/core-ts/tenant_guard";
import { type ConjuntoSql } from "@kamba/core-ts/revisao";

/** Quantos dias parado até fechar, e quantos deles são depois do aviso. *Proposta*, os dois. */
export const DIAS_PARADO = 14;
export const DIAS_DEPOIS_DO_AVISO = 3;

/** Quantos dias, depois desses, o aviso ainda serve para fechar. Só conta se o fecho esteve parado. *Proposta*. */
export const DIAS_QUE_O_AVISO_SERVE = 7;

/** Quem o fez, no registo da base. Não identifica ninguém. */
export const ACTOR_DO_ABANDONO = "lote:abandono";

/** As fases em que o telefone já é do dono, e por isso levam aviso. */
const COM_AVISO = "('kyc_pendente', 'em_revisao', 'aguarda_es', 'aguarda_catalogo', 'aguarda_teste')";

/** Uma pessoa pediu alguma coisa em `r`, e o dono ainda não mandou nada depois disso. */
const PEDIDO_AO_DONO = `r.tipo IN ('kyc', 'categoria', 'duplicado') AND r.estado IN ('aberto', 'em_analise', 'escalado')
  AND EXISTS (SELECT 1 FROM (SELECT l.decisao, l.em FROM platform.review_decision_log l
                              WHERE l.case_id = r.id ORDER BY l.em DESC, l.id DESC LIMIT 1) u
               WHERE u.decisao = 'pedir_info' AND NOT EXISTS (
                 SELECT 1 FROM platform.kyc_check k WHERE k.onboarding_id = r.onboarding_id AND k.criado_at > u.em))`;

/** Desde quando o registo `c` está parado: o último passo do dono, ou a última vez que a vez passou a ser dele. */
const paradoDesde = (c: string): string => `greatest(${c}.fase_at,
  (SELECT max(k.criado_at) FROM platform.kyc_check k WHERE k.onboarding_id = ${c}.id),
  (SELECT max(a.aceite_em) FROM platform.contract_acceptance a WHERE a.onboarding_id = ${c}.id),
  (SELECT max(l.em) FROM platform.review_case r JOIN platform.review_decision_log l ON l.case_id = r.id WHERE r.onboarding_id = ${c}.id),
  (SELECT g.actualizado_at FROM platform.onboarding_guia g WHERE g.onboarding_id = ${c}.id),
  -- Entrou com o código, ou pediu um que ainda vale.
  (SELECT coalesce(o.usado_at, o.expira_at) FROM platform.onboarding_otp o WHERE o.onboarding_id = ${c}.id),
  -- O que lhe dissemos: os documentos certos, a vez de ligar o número. O próprio \`vai_fechar\` não conta.
  (SELECT max(a.criado_at) FROM platform.onboarding_aviso a WHERE a.onboarding_id = ${c}.id AND a.aviso <> 'vai_fechar'),
  (SELECT max(d.vigente_desde) FROM platform.contract_document d WHERE ${c}.fase IN ('kyc_pendente', 'em_revisao') AND d.vigente_desde <= now()))`;

/** O registo `c` está à espera do dono, e só dele. */
const esperaPeloDono = (c: string): string => `(
  NOT EXISTS (SELECT 1 FROM platform.tenant_channels ch
               WHERE ch.tenant_id = ${c}.tenant_id AND ch.estado NOT IN ('desligado', 'encerrado'))
  AND NOT EXISTS (SELECT 1 FROM platform.tenants t
                   WHERE t.id = ${c}.tenant_id AND (t.estado <> 'onboarding' OR t.deleted_at IS NOT NULL))
  AND NOT EXISTS (SELECT 1 FROM platform.review_case r
                   WHERE r.onboarding_id = ${c}.id AND (r.efeito_pendente_at IS NOT NULL
                     OR (r.estado NOT IN ('decidido', 'decidido_final') AND NOT (${PEDIDO_AO_DONO}))))
  AND CASE
    WHEN ${c}.fase IN ('registo', 'otp_pendente') THEN true
    WHEN ${c}.fase IN ('kyc_pendente', 'em_revisao') THEN CASE
      WHEN ${c}.fase = 'kyc_pendente' AND 'kyc' = ANY (platform.aprovacao_em_falta(${c}.id)) THEN
        -- Com os quatro mandados e um por avaliar, a vez é nossa. Depois de um caso de revisão, quem manda é ele.
        EXISTS (SELECT 1 FROM platform.review_case r WHERE r.onboarding_id = ${c}.id AND r.tipo = 'kyc')
        OR NOT EXISTS (SELECT 1 FROM platform.kyc_check k WHERE k.onboarding_id = ${c}.id AND k.resultado <> 'ilegivel'
                       HAVING count(DISTINCT k.doc_tipo) = 4 AND bool_or(k.resultado = 'pendente'))
      -- Só faltam os contratos: a vez é do dono se os quatro estão publicados.
      WHEN platform.aprovacao_em_falta(${c}.id) = ARRAY['aceite'] THEN
        (SELECT count(DISTINCT d.tipo) FROM platform.contract_document d WHERE d.vigente_desde <= now()) = 4
      ELSE false END
    WHEN ${c}.fase IN ('aguarda_es', 'aguarda_catalogo', 'aguarda_teste') THEN
      NOT EXISTS (SELECT 1 FROM platform.waitlist_entry w WHERE w.onboarding_id = ${c}.id AND w.estado IN ('aguardando', 'convidado'))
      AND NOT EXISTS (SELECT 1 FROM platform.onboarding_guia g
                       WHERE g.onboarding_id = ${c}.id
                         -- A meio de uma ligação que ele já fez, ou recusada por nós ou pelo limite da Meta.
                         AND (g.estado IN ('es_concluido', 'subscrito', 'a_sincronizar', 'verificado', 'pronto')
                           OR (g.estado = 'falhado' AND g.motivo IN ('numero_divergente', 'tecto_da_meta'))))
    ELSE false END)`;

/** O aviso `vai_fechar` `a` do registo `f` ainda é verdade. Usa-o o `./avisos.ts`, para não mandar um que já não é. */
export const SQL_AVISO_DE_FECHO_VALE = `f.fase IN ${COM_AVISO} AND ${esperaPeloDono("f")} AND ${paradoDesde("f")} < a.criado_at`;

const AINDA_SERVE = `a.enviado_at > now() - make_interval(days => ${DIAS_DEPOIS_DO_AVISO + DIAS_QUE_O_AVISO_SERVE})`;

/** Escreve um aviso por cada paragem, e outro se o anterior já não serve. `$1` os dias até ele, `$2` só estes registos, ou nulo para todos. */
export const SQL_AVISAR_DO_FECHO = `
  INSERT INTO platform.onboarding_aviso (onboarding_id, tenant_id, aviso)
  SELECT c.id, c.tenant_id, 'vai_fechar' FROM platform.onboarding_case c
   WHERE c.fase IN ${COM_AVISO} AND c.fase_at <= now() - make_interval(days => $1::int)
     AND ($2::uuid[] IS NULL OR c.id = ANY ($2::uuid[]))
     AND ${paradoDesde("c")} <= now() - make_interval(days => $1::int)
     AND ${esperaPeloDono("c")}
     AND NOT EXISTS (SELECT 1 FROM platform.onboarding_aviso a
                      WHERE a.onboarding_id = c.id AND a.aviso = 'vai_fechar' AND a.criado_at > ${paradoDesde("c")}
                        AND (a.enviado_at IS NULL OR ${AINDA_SERVE}))
  RETURNING id`;

/** Com o fecho desligado, o que ficou por mandar não sai: prometia um fecho que não vem. */
export const SQL_CALAR_AVISOS_DE_FECHO = "DELETE FROM platform.onboarding_aviso WHERE aviso = 'vai_fechar' AND enviado_at IS NULL";

/** Os registos por fechar. `$1` os dias parado, `$2` os dias depois do aviso, `$3` só estes, `$4` o limite. */
export const SQL_POR_ABANDONAR = `
  SELECT c.id::text AS id, c.tenant_id::text AS tenant_id FROM platform.onboarding_case c
   WHERE c.fase IN ('registo', 'otp_pendente', 'kyc_pendente', 'em_revisao', 'aguarda_es', 'aguarda_catalogo', 'aguarda_teste')
     AND c.fase_at <= now() - make_interval(days => $1::int)
     AND ($3::uuid[] IS NULL OR c.id = ANY ($3::uuid[]))
     AND ${paradoDesde("c")} <= now() - make_interval(days => $1::int)
     AND ${esperaPeloDono("c")}
     AND (c.fase NOT IN ${COM_AVISO} OR EXISTS (
       SELECT 1 FROM platform.onboarding_aviso a
        WHERE a.onboarding_id = c.id AND a.aviso = 'vai_fechar' AND a.criado_at > ${paradoDesde("c")}
          AND a.enviado_at <= now() - make_interval(days => $2::int) AND ${AINDA_SERVE}))
   ORDER BY c.fase_at, c.id LIMIT $4`;

/** O caso em que se pediu um documento que não veio. Fecha sem decisão: ninguém decidiu, e não se escreve que sim. */
export const SQL_FECHAR_PEDIDOS = `
  UPDATE platform.review_case r SET estado = 'decidido' WHERE r.onboarding_id = $1 AND ${PEDIDO_AO_DONO}`;

const SQL_TRANCAR = "SELECT 1 FROM platform.onboarding_case WHERE id = $1 FOR UPDATE";
const SQL_TRANCAR_GUIA = "SELECT 1 FROM platform.onboarding_guia WHERE onboarding_id = $1 FOR UPDATE";
const SQL_ABANDONAR_REGISTO = "SELECT platform.advance_case($1, 'abandonar', $2)";

export interface VoltaDoAbandono {
  readonly avisados: number;
  readonly abandonados: number;
  readonly falhados: number;
}

/** Uma volta: avisa quem chegou ao dia 11, e fecha quem chegou ao 14 avisado. Um que falhe não pára os outros. */
export async function abandonarParados(lote: ConjuntoSql, o: { readonly so?: readonly string[]; readonly limite?: number } = {}): Promise<VoltaDoAbandono> {
  const so = o.so ?? null;
  const avisados = (await lote.query(SQL_AVISAR_DO_FECHO, [DIAS_PARADO - DIAS_DEPOIS_DO_AVISO, so])).rows.length;
  const porFechar = (await lote.query<{ id: string; tenant_id: string }>(SQL_POR_ABANDONAR, [DIAS_PARADO, DIAS_DEPOIS_DO_AVISO, so, o.limite ?? 100])).rows;
  let [abandonados, falhados] = [0, 0];
  for (const c of porFechar) {
    const ligacao = await lote.connect();
    let estragada = false;
    try {
      const fechou = await comTenant(ligacao, c.tenant_id, async (tx) => {
        // Trancado, pergunta-se outra vez: o dono pode ter voltado entre a lista e aqui.
        await tx.query(SQL_TRANCAR, [c.id]);
        await tx.query(SQL_TRANCAR_GUIA, [c.id]);
        const { rows } = (await tx.query(SQL_POR_ABANDONAR, [DIAS_PARADO, DIAS_DEPOIS_DO_AVISO, [c.id], 1])) as { rows: readonly unknown[] };
        if (rows.length === 0) return false;
        await tx.query(SQL_FECHAR_PEDIDOS, [c.id]);
        await tx.query(SQL_ABANDONAR_REGISTO, [c.id, ACTOR_DO_ABANDONO]);
        return true;
      });
      if (fechou) abandonados += 1;
    } catch {
      estragada = true;
      falhados += 1;
    } finally {
      ligacao.release(estragada);
    }
  }
  return { avisados, abandonados, falhados };
}
