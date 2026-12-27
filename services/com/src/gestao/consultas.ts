/** O SQL da gestão das vendas (KAM-411). O `$1` é sempre o tenant, e cada `$n` aparece uma só vez. */

import { ENCOMENDOU_DEPOIS } from "../carrinhos/consultas.ts";
import { contactoVigente, devolucoesPedidas, entregaDaEncomenda, jaDevolvido } from "../orders/consultas.ts";

/** A última cobrança da encomenda `o`, como a transferência ou o numerário a deixaram. */
const ULTIMA_COBRANCA = `LEFT JOIN LATERAL (
      SELECT id, estado, provider, valid_until
        FROM platform.payment_charges
       WHERE tenant_id = o.tenant_id AND order_id = o.id
       ORDER BY tentativa DESC
       LIMIT 1
    ) c ON true`;

/** As colunas que dizem se se mexe na encomenda, e até quando. O `encomenda.ts` lê-as. */
const DO_ESTADO = `o.id, o.numero_publico, o.estado, o.confirmacao_dono, o.version, o.prolongada_ate,
         ${entregaDaEncomenda("o")} AS entrega_estado,
         c.estado AS cobranca_estado, c.provider AS cobranca_provider, c.valid_until,
         (SELECT s.recebido_minor > 0 FROM platform.cobranca_situacao(c.id) s) AS cobranca_com_recebido`;

/**
 * As encomendas por pagar que prendem stock, das que acabam primeiro para as últimas. O fim da reserva
 * é o do pagamento mais a folga de quem paga em cima da hora.
 */
export const SQL_RESERVAS_ACTIVAS = `
  SELECT ${DO_ESTADO}, o.criado_at, o.meio_pagamento, o.entrega_modo, o.lines_snapshot,
         r.reservada_at, r.reservada_ate,
         (SELECT k.id FROM platform.order_corrections k
           WHERE k.tenant_id = o.tenant_id AND k.order_id = o.id AND k.estado = 'proposta') AS correccao_id
    FROM (SELECT tenant_id, order_id, min(criado_at) AS reservada_at, min(expira_at) AS reservada_ate
            FROM platform.stock_reservations
           WHERE tenant_id = $1 AND estado = 'ativa'
           GROUP BY tenant_id, order_id) r
    JOIN platform.orders_mirror o ON o.tenant_id = r.tenant_id AND o.id = r.order_id
    ${ULTIMA_COBRANCA}
   WHERE o.deleted_at IS NULL
   ORDER BY r.reservada_ate, o.id
   LIMIT $2
`;

/** A encomenda em que a loja vai mexer, trancada: o pagamento que chegue a meio espera pelo `COMMIT`. */
export const SQL_ENCOMENDA_A_GERIR = `
  SELECT ${DO_ESTADO}, o.total_minor, o.currency, ${contactoVigente("o")} AS contact_id,
         o.lines_snapshot, o.entrega_modo, o.entrega_zona_id, o.entrega_zona_nome, o.entrega_minor,
         o.levantamento_ponto_id, o.levantamento_ponto_nome, o.meio_pagamento,
         (SELECT min(r.criado_at) FROM platform.stock_reservations r
           WHERE r.tenant_id = o.tenant_id AND r.order_id = o.id AND r.estado = 'ativa') AS reservada_at
    FROM platform.orders_mirror o
    ${ULTIMA_COBRANCA}
   WHERE o.tenant_id = $1 AND o.id = $2 AND o.deleted_at IS NULL
     FOR UPDATE OF o
`;

/** Só enquanto está por pagar. Não mexe na `version`: dar mais tempo não é uma transição. */
export const SQL_PROLONGAR = `
  UPDATE platform.orders_mirror
     SET prolongada_ate = $3::timestamptz
   WHERE tenant_id = $1 AND id = $2 AND estado = 'aguarda_pagamento' AND deleted_at IS NULL
  RETURNING id
`;

/** Um artigo que já estava na encomenda, e se o `SQL_RESERVAR` o aceita outra vez. */
export const SQL_OFERTA_DA_LINHA = `
  SELECT estado, stock_quantidade, stock_reservada,
         (eixos IS NULL AND (variante_de IS NULL OR estado = 'publicado')) AS reservavel
    FROM platform.offer_terms
   WHERE tenant_id = $1 AND sku = $2 AND deleted_at IS NULL
`;

/** Uma linha de auditoria destas acções, com o *hash* calculado na base. */
export const SQL_AUDITAR_GESTAO = `
  SELECT platform.audit_append(
    $1::uuid, $2, $3, $4, $5, $6, NULL, sha256($7::bytea)
  )
`;

export const TABELA_DAS_CORRECCOES = "platform.order_corrections";

/** Fecha a proposta aberta da encomenda, se a há: uma nova toma o lugar dela. */
export const SQL_RETIRAR_A_ABERTA = `
  UPDATE platform.order_corrections
     SET estado = 'retirada', resolvida_at = now()
   WHERE tenant_id = $1 AND order_id = $2 AND estado = 'proposta'
  RETURNING id
`;

/** Zero linhas: já não estava aberta. */
export const SQL_FECHAR_CORRECCAO = `
  UPDATE platform.order_corrections
     SET estado = $3, resolvida_at = now(), nova_order_id = $4::uuid
   WHERE tenant_id = $1 AND id = $2 AND estado = 'proposta'
  RETURNING id
`;

/** De quem é a proposta. Não tranca: a encomenda tranca-se primeiro, e só depois se lê o que ela diz. */
export const SQL_ENCOMENDA_DA_CORRECCAO = `
  SELECT k.order_id
    FROM platform.order_corrections k
    JOIN platform.orders_mirror o ON o.tenant_id = k.tenant_id AND o.id = k.order_id
   WHERE k.tenant_id = $1 AND k.id = $2 AND k.tipo = 'versao_nova'
     AND ${contactoVigente("o")} = coalesce($3::uuid, ${contactoVigente("o")})
`;

const DA_CORRECCAO = `k.id, k.order_id, k.tipo, k.motivo, k.estado, k.linhas, k.entrega_modo, k.entrega_zona_id,
         k.entrega_zona_nome, k.entrega_minor, k.levantamento_ponto_id, k.levantamento_ponto_nome,
         k.total_minor, k.valor_minor, k.currency, k.actor_kind, k.criado_at, k.resolvida_at,
         n.id AS nova_id, n.numero_publico AS novo_numero`;

const COM_A_NOVA = `platform.order_corrections k
    LEFT JOIN platform.orders_mirror n ON n.tenant_id = k.tenant_id AND n.id = k.nova_order_id`;

export const SQL_CORRECCAO = `
  SELECT ${DA_CORRECCAO}
    FROM ${COM_A_NOVA}
   WHERE k.tenant_id = $1 AND k.id = $2
`;

/** As de uma encomenda, da mais nova para a mais antiga, com o desfecho da devolução que pediram. */
export const SQL_CORRECCOES_DA_ENCOMENDA = `
  SELECT ${DA_CORRECCAO}, d.desfecho
    FROM ${COM_A_NOVA}
    LEFT JOIN platform.refund_cases r ON r.tenant_id = k.tenant_id AND r.pedido_evento_id = k.pedido_evento_id
    LEFT JOIN platform.refund_decisions d
           ON d.tenant_id = r.tenant_id AND d.refund_case_id = r.id AND d.desfecho <> 'falhou'
   WHERE k.tenant_id = $1 AND k.order_id = $2
   ORDER BY k.criado_at DESC, k.id
   LIMIT 50
`;

/** O que o cliente tem por responder nesta encomenda, com a entrega que ela tem agora. */
export const SQL_CORRECCAO_ABERTA = `
  SELECT ${DA_CORRECCAO}, o.entrega_modo AS modo_de_agora,
         o.entrega_zona_nome AS zona_de_agora, o.levantamento_ponto_nome AS ponto_de_agora
    FROM ${COM_A_NOVA}
    JOIN platform.orders_mirror o ON o.tenant_id = k.tenant_id AND o.id = k.order_id
   WHERE k.tenant_id = $1 AND k.order_id = $2 AND k.estado = 'proposta'
     AND o.estado IN ('criada', 'aguarda_pagamento') AND o.deleted_at IS NULL
`;

/**
 * Tranca as reservas da encomenda antiga, e depois as ofertas dela **e as da nova**, pela ordem da
 * criação (KAM-501). As duas na mesma instrução: libertar umas e só depois prender as outras deixava
 * esta transacção com uma oferta na mão à espera da que outra encomenda já tinha.
 */
export const SQL_TRANCAR_A_TROCA = `
  WITH activas AS MATERIALIZED (
    SELECT sku FROM platform.stock_reservations
     WHERE tenant_id = $1 AND order_id = $2 AND estado = 'ativa'
     ORDER BY id FOR UPDATE
  )
  SELECT 1 FROM platform.offer_terms
   WHERE tenant_id = $1 AND (sku IN (SELECT sku FROM activas) OR sku = ANY($3::text[]))
   ORDER BY sku COLLATE "C" FOR UPDATE
`;

/** A morada passa para a encomenda nova. Serve uma só, e a antiga já não se entrega. */
export const SQL_PASSAR_A_MORADA = `
  UPDATE platform.delivery_addresses SET order_id = $3::uuid
   WHERE tenant_id = $1 AND order_id = $2::uuid
  RETURNING address_id
`;

/** E as observações do cliente (KAM-394). */
export const SQL_PASSAR_AS_OBSERVACOES = `
  UPDATE platform.contact_details SET order_id = $3::uuid
   WHERE tenant_id = $1 AND order_id = $2::uuid
  RETURNING campo
`;

/**
 * O que já se pediu para devolver desta encomenda sem a desfazer: as correcções e os artigos que
 * faltaram (KAM-406). Um artigo em falta conta logo: o cliente ainda pode escolher seguir sem ele.
 */
export const SQL_JA_A_DEVOLVER = `
  SELECT ${devolucoesPedidas("o")}::bigint
         + coalesce((
           SELECT sum(m.valor_minor) FROM platform.order_missing_items m
            WHERE m.tenant_id = o.tenant_id AND m.order_id = o.id
              AND m.resolucao IS DISTINCT FROM 'loja_resolveu'), 0)::bigint
         AS a_devolver
    FROM platform.orders_mirror o
   WHERE o.tenant_id = $1 AND o.id = $2
`;

/**
 * As vendas que não se fizeram, da última para a primeira: expiradas e canceladas. Fica de fora a que
 * se cancelou por o cliente ter aceitado uma versão nova: essa continua noutra encomenda.
 */
export const SQL_VENDAS_PERDIDAS = `
  SELECT o.id, o.numero_publico, o.estado, o.criado_at, o.lines_snapshot, l.causa, l.em AS perdida_at
    FROM platform.orders_mirror o
    JOIN platform.order_state_log l ON l.tenant_id = o.tenant_id AND l.order_id = o.id AND l.version = o.version
   WHERE o.tenant_id = $1 AND o.estado IN ('expirada', 'cancelada') AND o.deleted_at IS NULL
     AND l.causa <> 'correccao_aceite' AND l.em > now() - make_interval(days => $2::int)
   ORDER BY l.em DESC, o.id
   LIMIT $3
`;

/** Os carrinhos que o cliente deixou a meio e não encomendou depois (KAM-393). Sem dizer de quem são. */
export const SQL_CARRINHOS_PARADOS = `
  SELECT c.saved_cart_id, c.mexido_at, c.expira_at <= now() AS vencido,
         (SELECT jsonb_agg(jsonb_build_object('nome', coalesce(t.nome, 'Artigo que já não existe'),
                                              'qty', (l.linha ->> 'qty')::int) ORDER BY l.ordem)
            FROM jsonb_array_elements(c.linhas) WITH ORDINALITY AS l(linha, ordem)
            LEFT JOIN platform.offer_terms t
              ON t.tenant_id = c.tenant_id AND t.sku = l.linha ->> 'sku' AND t.deleted_at IS NULL) AS linhas
    FROM platform.saved_carts c
   WHERE c.tenant_id = $1 AND c.estado = 'aberto' AND NOT ${ENCOMENDOU_DEPOIS}
     AND c.mexido_at < now() - make_interval(hours => $2::int)
   ORDER BY c.mexido_at DESC, c.saved_cart_id
   LIMIT $3
`;

/** De quem é a encomenda por onde a loja abre a ficha. */
export const SQL_CLIENTE_DA_ENCOMENDA = `
  SELECT ${contactoVigente("o")} AS contact_id
    FROM platform.orders_mirror o
   WHERE o.tenant_id = $1 AND o.id = $2 AND o.deleted_at IS NULL
`;

/** As encomendas do cliente nesta loja, também as que fez com uma ficha que depois se juntou a esta. */
export const SQL_ENCOMENDAS_DO_CLIENTE = `
  SELECT o.id, o.numero_publico, o.estado, o.total_minor, o.currency, o.criado_at, o.paga_at IS NOT NULL AS pagou
    FROM platform.orders_mirror o
   WHERE o.tenant_id = $1 AND ${contactoVigente("o")} = $2::uuid AND o.deleted_at IS NULL
   ORDER BY o.criado_at DESC, o.id
   LIMIT $3
`;

/** Quantas fez e quanto pagou, menos o que a loja já devolveu. Uma cancelada depois de paga não conta. */
export const SQL_TOTAIS_DO_CLIENTE = `
  SELECT count(*) AS encomendas,
         count(*) FILTER (WHERE o.estado IN ('paga', 'em_entrega', 'entrega_falhada', 'entregue')) AS pagas,
         coalesce(sum(o.total_minor - ${jaDevolvido("o")}) FILTER (
           WHERE o.estado IN ('paga', 'em_entrega', 'entrega_falhada', 'entregue')), 0)::bigint AS pago_minor
    FROM platform.orders_mirror o
   WHERE o.tenant_id = $1 AND ${contactoVigente("o")} = $2::uuid AND o.deleted_at IS NULL
`;

/** As conversas dele que passaram a uma pessoa. Quando e porquê, e nada do que se disse. */
export const SQL_PASSAGENS_DO_CLIENTE = `
  SELECT h.motivo, h.status, h.opened_at, h.resumed_at
    FROM platform.handoffs h
    JOIN platform.conversations v ON v.tenant_id = h.tenant_id AND v.id = h.conversation_id
   WHERE h.tenant_id = $1 AND ${contactoVigente("v")} = $2::uuid
   ORDER BY h.opened_at DESC, h.handoff_id
   LIMIT $3
`;
