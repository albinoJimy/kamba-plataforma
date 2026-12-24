/** O SQL dos carrinhos guardados (KAM-393). Exercita-o a `db/tests_entrada/test_carrinho_guardado.py`. */

/** O aberto do contacto, trancado. O fora do prazo também vem: quem guarda é que o fecha. */
export const SQL_TRANCAR_ABERTO = `
  SELECT saved_cart_id, draft_id, expira_at <= now() AS vencido
    FROM platform.saved_carts
   WHERE tenant_id = $1 AND contact_id = $2::uuid AND estado = 'aberto'
     FOR UPDATE
`;

/** Um turno repetido depois da encomenda não volta a abrir o carrinho que ela fechou. */
export const SQL_JA_ENCOMENDADO = `
  SELECT 1 FROM platform.saved_carts
   WHERE tenant_id = $1 AND contact_id = $2::uuid AND draft_id = $3 AND estado = 'encomendado'
`;

/** Zero linhas: outro pedido abriu um ao mesmo tempo. */
export const SQL_ABRIR = `
  INSERT INTO platform.saved_carts (tenant_id, contact_id, draft_id, linhas, total_minor, expira_at)
  VALUES ($1, $2::uuid, $3, $4::jsonb, $5::bigint, now() + make_interval(days => $6))
      ON CONFLICT (tenant_id, contact_id) WHERE estado = 'aberto' DO NOTHING
  RETURNING saved_cart_id, mexido_at, expira_at
`;

export const SQL_CONTINUAR = `
  UPDATE platform.saved_carts
     SET draft_id = $3, linhas = $4::jsonb, total_minor = $5::bigint, mexido_at = now(),
         expira_at = now() + make_interval(days => $6)
   WHERE tenant_id = $1 AND saved_cart_id = $2::uuid
  RETURNING saved_cart_id, mexido_at, expira_at
`;

export const SQL_FECHAR = `
  UPDATE platform.saved_carts SET estado = $3, fechado_at = now()
   WHERE tenant_id = $1 AND saved_cart_id = $2::uuid
`;

/** Pelo rascunho, e não pelo contacto: uma encomenda de outro carrinho não fecha este. */
export const SQL_ENCOMENDAR = `
  UPDATE platform.saved_carts SET estado = 'encomendado', order_id = $4::uuid, fechado_at = now()
   WHERE tenant_id = $1 AND contact_id = $2::uuid AND draft_id = $3 AND estado = 'aberto'
  RETURNING saved_cart_id
`;

/** O mesmo toque em «Largar carrinho» repetido: já estava largado, e a resposta é a mesma. */
export const SQL_JA_LARGADO = `
  SELECT 1 FROM platform.saved_carts
   WHERE tenant_id = $1 AND contact_id = $2::uuid AND saved_cart_id = $3::uuid AND estado = 'largado'
`;

/**
 * O carrinho com o nome e o tipo de preço de **agora**, em qualquer estado da oferta: o
 * que já não se vende tem de se poder nomear. A linha de uma oferta apagada não vem.
 */
export const SQL_LER_CARRINHO = `
  SELECT c.saved_cart_id, c.total_minor, c.mexido_at, c.expira_at,
         l.linha ->> 'sku' AS sku, (l.linha ->> 'qty')::int AS qty, l.linha ->> 'preco_minor' AS preco_minor,
         o.nome, o.preco_tipo
    FROM platform.saved_carts c
   CROSS JOIN LATERAL jsonb_array_elements(c.linhas) AS l(linha)
    JOIN platform.offer_terms o ON o.tenant_id = c.tenant_id AND o.sku = l.linha ->> 'sku' AND o.deleted_at IS NULL
   WHERE c.tenant_id = $1 AND c.contact_id = $2::uuid AND c.estado = 'aberto' AND c.expira_at > now()
   ORDER BY o.sku
`;

/** Tranca o carrinho: uma encomenda a nascer dele acaba antes, ou espera pelo lembrete. */
export const SQL_TRANCAR_CARRINHO = `
  SELECT saved_cart_id FROM platform.saved_carts
   WHERE tenant_id = $1 AND saved_cart_id = $2::uuid
     FOR UPDATE
`;

/**
 * O que decide se o carrinho ainda se lembra: se está aberto e no prazo, se o cliente não
 * encomendou depois de lhe mexer, se há nele algum artigo que ainda se vende, e há quanto
 * tempo o cliente não escreve.
 *
 * A encomenda que nasce do carrinho fecha-o. A segunda condição é para a que nasceu de um
 * carrinho que o AGR não conseguiu guardar: o rascunho dela é outro.
 */
export const SQL_POR_LEMBRAR = `
  SELECT c.estado = 'aberto' AND c.expira_at > now()
           AND NOT EXISTS (SELECT 1 FROM platform.orders_mirror e
                            WHERE e.tenant_id = c.tenant_id AND e.contact_id = c.contact_id
                              AND e.criado_at >= c.mexido_at) AS aberto,
         EXISTS (SELECT 1
                   FROM jsonb_array_elements(c.linhas) AS l(linha)
                   JOIN platform.offer_terms o
                     ON o.tenant_id = c.tenant_id AND o.sku = l.linha ->> 'sku'
                  WHERE o.estado = 'publicado' AND o.deleted_at IS NULL
                    AND (o.stock_quantidade IS NULL OR o.stock_quantidade > o.stock_reservada)) AS vende_se,
         (SELECT max(v.last_inbound_at) FROM platform.conversations v
           WHERE v.tenant_id = c.tenant_id AND v.contact_id = c.contact_id) AS escreveu_at
    FROM platform.saved_carts c
   WHERE c.tenant_id = $1 AND c.saved_cart_id = $2::uuid
`;
