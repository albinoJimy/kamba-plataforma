/** O SQL dos carrinhos guardados (KAM-393). Exercita-o a `db/tests_entrada/test_carrinho_guardado.py`. */

/**
 * O contacto encomendou depois de mexer no carrinho `c`. A encomenda que nasce dele fecha-o; isto
 * é para a que nasceu de um que o AGR não conseguiu guardar, e que tem outro rascunho. Esse
 * carrinho não se lembra **nem se volta a oferecer**: era pedir a mesma compra duas vezes.
 */
export const ENCOMENDOU_DEPOIS = `EXISTS (SELECT 1 FROM platform.orders_mirror e
                 WHERE e.tenant_id = c.tenant_id AND e.contact_id = c.contact_id AND e.criado_at >= c.mexido_at)`;

/**
 * O aberto do contacto, trancado. O fora do prazo também vem: quem guarda é que o fecha.
 * `em_vigor` é o que o cliente ainda recebia de volta.
 */
export const SQL_TRANCAR_ABERTO = `
  SELECT c.saved_cart_id, c.draft_id, c.expira_at <= now() AS vencido,
         c.expira_at > now() AND NOT ${ENCOMENDOU_DEPOIS} AS em_vigor
    FROM platform.saved_carts c
   WHERE c.tenant_id = $1 AND c.contact_id = $2::uuid AND c.estado = 'aberto'
     FOR UPDATE OF c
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

/** O mesmo toque em «Esvaziar carrinho» repetido: já estava largado, e a resposta é a mesma. */
export const SQL_JA_LARGADO = `
  SELECT 1 FROM platform.saved_carts
   WHERE tenant_id = $1 AND contact_id = $2::uuid AND saved_cart_id = $3::uuid AND estado = 'largado'
`;

/**
 * O carrinho com o nome e o tipo de preço de **agora**, em qualquer estado da oferta: o
 * que já não se vende tem de se poder nomear. A linha de uma oferta apagada vem sem nome.
 *
 * `lembrado`: a última coisa que se disse ao contacto foi o lembrete deste carrinho, e um «sim»
 * ou um «não» escritos respondem-lhe.
 */
export const SQL_LER_CARRINHO = `
  SELECT c.saved_cart_id, c.total_minor, c.mexido_at, c.expira_at,
         l.linha ->> 'sku' AS sku, (l.linha ->> 'qty')::int AS qty, l.linha ->> 'preco_minor' AS preco_minor,
         o.nome, o.preco_tipo,
         EXISTS (SELECT 1 FROM platform.conversations v
                  WHERE v.tenant_id = c.tenant_id AND v.contact_id = c.contact_id
                    AND (SELECT r.chave FROM platform.agent_replies r
                          WHERE r.tenant_id = v.tenant_id AND r.conversation_id = v.id
                          ORDER BY r.criado_at DESC LIMIT 1) = c.saved_cart_id || $3) AS lembrado
    FROM platform.saved_carts c
   CROSS JOIN LATERAL jsonb_array_elements(c.linhas) AS l(linha)
    LEFT JOIN platform.offer_terms o
      ON o.tenant_id = c.tenant_id AND o.sku = l.linha ->> 'sku' AND o.deleted_at IS NULL
   WHERE c.tenant_id = $1 AND c.contact_id = $2::uuid AND c.estado = 'aberto' AND c.expira_at > now()
     AND NOT ${ENCOMENDOU_DEPOIS}
   ORDER BY l.linha ->> 'sku'
`;

/** Tranca o carrinho: uma encomenda a nascer dele acaba antes, ou espera pelo lembrete. */
export const SQL_TRANCAR_CARRINHO = `
  SELECT saved_cart_id FROM platform.saved_carts
   WHERE tenant_id = $1 AND saved_cart_id = $2::uuid
     FOR UPDATE
`;

/**
 * O que decide se o carrinho ainda se lembra: se está aberto e no prazo, se o cliente não
 * encomendou depois de lhe mexer, se há nele algum artigo que ainda se vende, se o cliente
 * escreveu PARAR e há quanto tempo não escreve.
 *
 * `parou` lê-se **em qualquer modo**: o «Continuar» devolve a conversa ao Assistente e não dá
 * outra vez o consentimento que o PARAR retirou.
 */
export const SQL_POR_LEMBRAR = `
  SELECT c.estado = 'aberto' AND c.expira_at > now() AND NOT ${ENCOMENDOU_DEPOIS} AS aberto,
         EXISTS (SELECT 1 FROM platform.subscriptions b
                  WHERE b.tenant_id = c.tenant_id AND b.assistente_parado_em IS NOT NULL) AS parado,
         EXISTS (SELECT 1 FROM platform.consent_actual a
                  WHERE a.tenant_id = c.tenant_id AND a.contact_id = c.contact_id
                    AND a.purpose = 'marketing' AND NOT a.accepted) AS parou,
         EXISTS (SELECT 1
                   FROM jsonb_array_elements(c.linhas) AS l(linha)
                   JOIN platform.offer_terms o
                     ON o.tenant_id = c.tenant_id AND o.sku = l.linha ->> 'sku'
                  WHERE o.estado = 'publicado' AND o.deleted_at IS NULL AND o.eixos IS NULL
                    AND (o.variante_de IS NULL OR EXISTS (
                      SELECT 1 FROM platform.offer_terms p
                       WHERE p.tenant_id = o.tenant_id AND p.sku = o.variante_de
                         AND p.estado = 'publicado' AND p.deleted_at IS NULL))
                    AND (o.stock_quantidade IS NULL OR o.stock_quantidade > o.stock_reservada)) AS vende_se,
         (SELECT max(v.last_inbound_at) FROM platform.conversations v
           WHERE v.tenant_id = c.tenant_id AND v.contact_id = c.contact_id) AS escreveu_at
    FROM platform.saved_carts c
   WHERE c.tenant_id = $1 AND c.saved_cart_id = $2::uuid
`;
