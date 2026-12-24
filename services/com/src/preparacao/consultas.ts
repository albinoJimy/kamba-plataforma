/** O SQL da preparação (KAM-406). O `$1` é sempre o tenant, e cada `$n` aparece uma só vez. */

/** Uma encomenda que se pode preparar: paga, ou por pagar com numerário escolhido. A base repete-o. */
const A_PREPARAR = `(o.estado = 'paga' OR (o.estado IN ('aguarda_pagamento', 'pendente_confirmacao')
        AND o.meio_pagamento IN ('numerario_loja', 'numerario_entrega')))`;

/**
 * A encomenda, trancada contra uma mudança de estado a meio. **É sempre a primeira tranca**: o
 * pagamento muda esta linha antes de tocar na preparação, e pela mesma ordem não há impasse.
 */
export const SQL_TRANCAR_ENCOMENDA = `
  SELECT o.id, o.contact_id, o.estado, o.lines_snapshot, ${A_PREPARAR} AS prepara
    FROM platform.orders_mirror o
   WHERE o.tenant_id = $1 AND o.id = $2 AND o.deleted_at IS NULL
     FOR SHARE
`;

export const SQL_TRANCAR_PREPARACAO = `
  SELECT order_id, estado, version, prazo_at
    FROM platform.order_preparations
   WHERE tenant_id = $1 AND order_id = $2
     FOR UPDATE
`;

/** Zero linhas: já tinha começado. O registo do passo escreve-o a base. */
export const SQL_COMECAR = `
  INSERT INTO platform.order_preparations
         (tenant_id, order_id, prazo_at, causa, evento_id, actor_kind, actor_id)
  VALUES ($1, $2, $3, $4, $5, $6, $7)
  ON CONFLICT (tenant_id, order_id) DO NOTHING
  RETURNING order_id, estado, version, prazo_at
`;

export const SQL_AVANCAR = `
  UPDATE platform.order_preparations
     SET estado = $4, version = version + 1, causa = 'loja', evento_id = NULL, actor_kind = $5, actor_id = $6
   WHERE tenant_id = $1 AND order_id = $2 AND version = $3
  RETURNING order_id, estado, version, prazo_at
`;

/** As faltas que ainda contam: a que prende a encomenda, e as que o cliente aceitou. */
export const SQL_FALTAS_DA_ENCOMENDA = `
  SELECT id, resolucao, linhas
    FROM platform.order_missing_items
   WHERE tenant_id = $1 AND order_id = $2 AND resolucao IS DISTINCT FROM 'loja_resolveu'
   ORDER BY criada_at, id
`;

export const SQL_REGISTAR_FALTA = `
  INSERT INTO platform.order_missing_items (tenant_id, order_id, linhas, valor_minor, actor_kind, actor_id)
  VALUES ($1, $2, $3::jsonb, $4, $5, $6)
  RETURNING id
`;

/** A encomenda de uma falta, para trancar a encomenda antes da falta. */
export const SQL_ENCOMENDA_DA_FALTA = `
  SELECT order_id FROM platform.order_missing_items WHERE tenant_id = $1 AND id = $2
`;

export const SQL_TRANCAR_FALTA = `
  SELECT id, resolucao, linhas
    FROM platform.order_missing_items
   WHERE tenant_id = $1 AND id = $2
     FOR UPDATE
`;

export const SQL_RESOLVER_FALTA = `
  UPDATE platform.order_missing_items
     SET resolucao = $3, resolvida_at = now(), resolvida_por = $4
   WHERE tenant_id = $1 AND id = $2
  RETURNING id
`;

/** As diferenças por devolver de uma encomenda que seguiu sem o artigo. */
export const SQL_DEVOLVER_DIFERENCA = `
  UPDATE platform.order_missing_items
     SET devolvida_at = now(), devolvida_por = $3
   WHERE tenant_id = $1 AND order_id = $2 AND resolucao = 'seguir_sem_ele' AND devolvida_at IS NULL
  RETURNING id
`;

/** As que a loja tem em mãos: as por preparar e as em preparação primeiro, e as prontas no fim. */
export const SQL_LISTAR_PREPARACOES = `
  SELECT o.id, o.numero_publico, o.estado AS estado_da_encomenda, o.version AS version_da_encomenda,
         o.meio_pagamento, o.entrega_modo, o.lines_snapshot, o.criado_at,
         p.estado, p.version, p.prazo_at, ${A_PREPARAR} AS prepara,
         f.id AS falta_id, f.resolucao, f.linhas AS linhas_em_falta, coalesce(d.diferenca, 0) AS diferenca
    FROM platform.orders_mirror o
    LEFT JOIN platform.order_preparations p ON p.tenant_id = o.tenant_id AND p.order_id = o.id
    LEFT JOIN platform.order_missing_items f
           ON f.tenant_id = o.tenant_id AND f.order_id = o.id
          AND (f.resolucao IS NULL OR f.resolucao = 'pedir_reembolso')
    LEFT JOIN LATERAL (
           SELECT sum(m.valor_minor) AS diferenca
             FROM platform.order_missing_items m
            WHERE m.tenant_id = o.tenant_id AND m.order_id = o.id
              AND m.resolucao = 'seguir_sem_ele' AND m.devolvida_at IS NULL) d ON true
   WHERE o.tenant_id = $1 AND o.deleted_at IS NULL
     AND (${A_PREPARAR} OR d.diferenca > 0)
   ORDER BY (p.estado IS NOT DISTINCT FROM 'pronta'), o.criado_at, o.id
   LIMIT $2
`;

/** Em que ponto está uma encomenda e onde se levanta, para a conversa com o cliente. */
export const SQL_PREPARACAO_DA_CONVERSA = `
  SELECT o.estado AS estado_da_encomenda, o.entrega_modo, o.lines_snapshot,
         o.levantamento_ponto_id, o.levantamento_ponto_nome, p.estado
    FROM platform.orders_mirror o
    JOIN platform.order_preparations p ON p.tenant_id = o.tenant_id AND p.order_id = o.id
   WHERE o.tenant_id = $1 AND o.id = $2 AND o.deleted_at IS NULL
`;
