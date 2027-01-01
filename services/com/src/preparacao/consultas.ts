/** O SQL da preparação (KAM-406). O `$1` é sempre o tenant, e cada `$n` aparece uma só vez. */

import { cancelamentoPedido, clientePorAvisar, contactoAntesDePaga, contactoVigente, devolucoesPedidas } from "../orders/consultas.ts";

/** Uma encomenda que se pode preparar: paga, ou por pagar com numerário escolhido. A base repete-o. */
export const A_PREPARAR = `(o.estado = 'paga' OR (o.estado IN ('aguarda_pagamento', 'pendente_confirmacao')
        AND o.meio_pagamento IN ('numerario_loja', 'numerario_entrega')))`;

/**
 * A encomenda, trancada contra uma mudança de estado a meio. **É sempre a primeira tranca**: o
 * pagamento muda esta linha antes de tocar na preparação, e pela mesma ordem não há impasse.
 */
export const SQL_TRANCAR_ENCOMENDA = `
  SELECT o.id, o.numero_publico, ${contactoVigente("o")} AS contact_id, o.estado, o.lines_snapshot, ${A_PREPARAR} AS prepara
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

/** O começo pelo pagamento: se falhar, desfaz-se só ele, e a encomenda fica paga na mesma. */
export const SQL_ABRIR_PREPARACAO = `SAVEPOINT com_preparacao`;
export const SQL_DESFAZER_PREPARACAO = `ROLLBACK TO SAVEPOINT com_preparacao`;
export const SQL_FECHAR_PREPARACAO = `RELEASE SAVEPOINT com_preparacao`;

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

/** O que sobra do pago, tirado o que a loja já devolve ao corrigir a encomenda (KAM-411). */
export const SQL_POR_DEVOLVER = `
  SELECT (o.total_minor - ${devolucoesPedidas("o")})::bigint AS resta
    FROM platform.orders_mirror o
   WHERE o.tenant_id = $1 AND o.id = $2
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

/** A escolha do cliente. A `escolha` fica escrita, mesmo que a loja depois resolva de outra forma. */
export const SQL_ESCOLHER_SAIDA = `
  UPDATE platform.order_missing_items
     SET resolucao = $3, resolvida_at = now(), resolvida_por = $4, escolha = $5, escolhida_at = now()
   WHERE tenant_id = $1 AND id = $2
  RETURNING id
`;

/** Quanto falta devolver, com a encomenda já trancada: uma escolha do cliente a meio espera. */
export const SQL_DIFERENCA = `
  SELECT coalesce(sum(valor_minor), 0) AS diferenca
    FROM platform.order_missing_items
   WHERE tenant_id = $1 AND order_id = $2 AND resolucao = 'seguir_sem_ele' AND devolvida_at IS NULL
`;

/** As diferenças por devolver de uma encomenda que seguiu sem o artigo. */
export const SQL_DEVOLVER_DIFERENCA = `
  UPDATE platform.order_missing_items
     SET devolvida_at = now(), devolvida_por = $3
   WHERE tenant_id = $1 AND order_id = $2 AND resolucao = 'seguir_sem_ele' AND devolvida_at IS NULL
  RETURNING id
`;

/** O que o `comoEntrega` da `./vista.ts` lê de uma `platform.order_deliveries`. */
export const colunasDaEntrega = (d: string): string => `${d}.estado AS entrega_estado, ${d}.version AS entrega_version, ${d}.saiu_at,
         ${d}.prazo_at AS entrega_prazo_at, ${d}.falhas, ${d}.motivo_falha, ${d}.nova_data::text AS nova_data, ${d}.novo_periodo`;

/** Uma paga que se cancelou a pedido do cliente (KAM-399): a loja tem de parar. */
const CANCELADA_PELO_CLIENTE = `EXISTS (SELECT 1 FROM platform.order_cancel_requests r
           WHERE r.tenant_id = o.tenant_id AND r.order_id = o.id AND r.decisao = 'aceite')`;

/**
 * As que a loja tem em mãos. As abertas primeiro, da mais antiga para a mais nova, e as prontas sem
 * nada por devolver no fim, da mais nova para a mais antiga.
 *
 * Com a entrega (KAM-408), ficam também as que saíram, as que falharam e as que se entregaram por
 * pagar, até o dinheiro chegar; as atrasadas e as falhadas vão com as abertas.
 *
 * Três coisas não se escondem: uma paga por começar com mais de `$3` dias sai da lista, para as que
 * já se venderam antes de a flag ligar não taparem as de hoje; uma que a loja já preparava e que
 * parou de se preparar (expirou, cancelou-se, mudou de meio) fica `$4` dias, para a loja parar; e a
 * diferença deixa de se pedir quando a encomenda inteira vai a reembolso.
 */
export const SQL_LISTAR_PREPARACOES = `
  SELECT o.id, o.numero_publico, o.estado AS estado_da_encomenda, o.version AS version_da_encomenda,
         o.meio_pagamento, o.entrega_modo, o.lines_snapshot, o.criado_at,
         p.estado, p.version, p.prazo_at, ${A_PREPARAR} AS prepara,
         ${clientePorAvisar("o")} AS cliente_por_avisar,
         ${contactoAntesDePaga("o")} AS contacto_antes_de_paga,
         ${cancelamentoPedido("o")} AS cancelamento_pedido,
         f.id AS falta_id, f.resolucao, f.linhas AS linhas_em_falta,
         coalesce(d.diferenca, 0) AS diferenca, coalesce(d.devolvido, 0) AS devolvido, d.sem_ele, s.sai_de,
         ${colunasDaEntrega("e")}
    FROM platform.orders_mirror o
    LEFT JOIN platform.order_preparations p ON p.tenant_id = o.tenant_id AND p.order_id = o.id
    LEFT JOIN platform.order_deliveries e ON e.tenant_id = o.tenant_id AND e.order_id = o.id
    LEFT JOIN platform.order_missing_items f
           ON f.tenant_id = o.tenant_id AND f.order_id = o.id
          AND (f.resolucao IS NULL OR f.resolucao = 'pedir_reembolso')
    LEFT JOIN LATERAL (
           SELECT sum(m.valor_minor) FILTER (WHERE m.devolvida_at IS NULL
                    AND o.estado NOT IN ('reembolso_pendente', 'reembolsada')) AS diferenca,
                  sum(m.valor_minor) FILTER (WHERE m.devolvida_at IS NOT NULL) AS devolvido,
                  jsonb_agg(m.linhas ORDER BY m.criada_at, m.id) AS sem_ele
             FROM platform.order_missing_items m
            WHERE m.tenant_id = o.tenant_id AND m.order_id = o.id AND m.resolucao = 'seguir_sem_ele') d ON true
    LEFT JOIN LATERAL (
           SELECT jsonb_agg(jsonb_build_object('ponto', sp.nome, 'sku', r.sku, 'qty', r.qty) ORDER BY sp.nome, r.sku) AS sai_de
             FROM (SELECT ponto_id, sku, sum(qty) AS qty
                     FROM platform.stock_reservations
                    WHERE tenant_id = o.tenant_id AND order_id = o.id AND ponto_id IS NOT NULL AND estado <> 'libertada'
                    GROUP BY ponto_id, sku) r
             JOIN platform.stock_points sp ON sp.tenant_id = o.tenant_id AND sp.id = r.ponto_id) s ON true
   WHERE o.tenant_id = $1 AND o.deleted_at IS NULL
     AND (d.diferenca > 0
          OR (e.order_id IS NOT NULL AND o.estado IN ('em_entrega', 'entrega_falhada'))
          OR (${A_PREPARAR} AND (p.order_id IS NOT NULL OR o.criado_at > now() - make_interval(days => $3)))
          OR (p.order_id IS NOT NULL AND ${A_PREPARAR} IS NOT TRUE
              AND (o.estado IN ('aguarda_pagamento', 'pendente_confirmacao', 'expirada', 'cancelada')
                   OR (o.estado = 'reembolso_pendente' AND ${CANCELADA_PELO_CLIENTE}))
              AND o.atualizado_at > now() - make_interval(days => $4)))
   ORDER BY (p.estado IS NOT DISTINCT FROM 'pronta' AND coalesce(d.diferenca, 0) = 0
             AND (e.estado = 'falhada' OR (e.estado = 'em_transito' AND e.prazo_at < now())) IS NOT TRUE),
            CASE WHEN p.estado = 'pronta' THEN -extract(epoch FROM o.criado_at)
                 ELSE extract(epoch FROM o.criado_at) END, o.id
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
