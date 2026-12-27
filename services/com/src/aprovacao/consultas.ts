/** O SQL da resposta da loja (KAM-432). O `$1` é sempre o tenant, e cada `$n` aparece uma só vez. */

/**
 * Quantas se lêem, da que acaba primeiro para a última.
 *
 * shortcut: a loja com mais de cem à espera não encontra as últimas pelo número no WhatsApp, só pelo
 * botão e pelo painel de cada uma; revê-se quando uma loja passar de cinquenta ao mesmo tempo.
 */
export const TECTO_POR_APROVAR = 100;

/** A encomenda, trancada: a outra resposta que chegue a meio espera pelo `COMMIT` e lê esta. */
export const SQL_ENCOMENDA_A_APROVAR = `
  SELECT o.id, o.numero_publico, o.estado, o.version, o.confirmacao_dono, o.lines_snapshot, o.prazo_reserva_min,
         (SELECT l.causa FROM platform.order_state_log l
           WHERE l.tenant_id = o.tenant_id AND l.order_id = o.id
           ORDER BY l.version DESC
           LIMIT 1) AS causa
    FROM platform.orders_mirror o
   WHERE o.tenant_id = $1 AND o.id = $2 AND o.deleted_at IS NULL
     FOR UPDATE OF o
`;

/**
 * Aceita, com o instante: é dele que se conta o prazo para pagar. **O relógio é o da base**, o mesmo do
 * `criado_at` da reserva que nasce a seguir: com 72 horas para pagar, um milissegundo a mais passava o
 * tecto da reserva, e a cobrança nunca chegava à encomenda.
 */
export const SQL_ACEITAR = `
  UPDATE platform.orders_mirror
     SET confirmacao_dono = 'confirmada', confirmacao_dono_at = now(), atualizado_at = now()
   WHERE tenant_id = $1 AND id = $2 AND confirmacao_dono = 'pendente' AND estado = 'criada' AND deleted_at IS NULL
  RETURNING id
`;

/** Só as que têm prazo gravado: as outras são as dos quinze minutos, de antes desta flag. */
export const SQL_POR_APROVAR = `
  SELECT id, numero_publico, total_minor, currency, entrega_modo, lines_snapshot, criado_at, confirmacao_dono_ate
    FROM platform.orders_mirror
   WHERE tenant_id = $1 AND estado = 'criada' AND confirmacao_dono = 'pendente'
     AND confirmacao_dono_ate IS NOT NULL AND deleted_at IS NULL
   ORDER BY confirmacao_dono_ate, id
   LIMIT $2
`;

/** O contacto é, agora, o do dono da loja? O papel lê-se vivo: quem deixou de o ser já não responde. */
export const SQL_E_O_DONO = `
  SELECT contact_id
    FROM platform.contacts
   WHERE tenant_id = $1 AND contact_id = $2 AND papel = 'dono' AND erased_at IS NULL AND merged_into IS NULL
`;
