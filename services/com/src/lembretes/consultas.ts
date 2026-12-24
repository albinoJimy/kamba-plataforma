/** O SQL da fila de lembretes (KAM-438). Exercita-o a `db/tests_servicos/test_lembretes.py`. */

/**
 * Marca, ou muda a hora de um que ainda não saiu. **Zero linhas** quando já saiu ou
 * foi saltado: um lembrete não volta a sair por a hora ter mudado.
 */
export const SQL_MARCAR = `
  INSERT INTO platform.reminders AS l
         (tenant_id, contact_id, tipo, referencia_id, enviar_at, proxima_at, validade_ate)
  VALUES ($1::uuid, $2::uuid, $3, $4::uuid, $5::timestamptz, $6::timestamptz, $7::timestamptz)
      ON CONFLICT (tenant_id, tipo, referencia_id) DO UPDATE
     SET enviar_at = EXCLUDED.enviar_at, proxima_at = EXCLUDED.proxima_at,
         validade_ate = EXCLUDED.validade_ate, estado = 'pendente', motivo = NULL,
         tratado_at = NULL, atualizado_at = now()
   WHERE l.estado IN ('pendente', 'cancelado')
  RETURNING l.reminder_id
`;

/** Desmarca o que ainda não saiu. */
export const SQL_DESMARCAR = `
  UPDATE platform.reminders
     SET estado = 'cancelado', motivo = NULL, tratado_at = now(), atualizado_at = now()
   WHERE tenant_id = $1::uuid AND tipo = $2 AND referencia_id = $3::uuid AND estado = 'pendente'
`;

/**
 * O que já está escrito e ainda não foi entregue deixa de valer agora.
 *
 * **`SKIP LOCKED`, e não esperar:** o consumidor segura a linha enquanto envia, e o
 * envio pode esperar pelo turno do Assistente — que é quem está a pedir o
 * cancelamento. Esperar aqui prendia os dois um no outro.
 *
 * O minuto a menos é a folga entre este relógio e o do consumidor, que a compara.
 */
export const SQL_CADUCAR_RESPOSTA = `
  UPDATE platform.agent_replies
     SET validade_ate = now() - interval '1 minute'
   WHERE reply_id IN (
     SELECT r.reply_id
       FROM platform.reminders l
       JOIN platform.agent_replies r ON r.tenant_id = l.tenant_id AND r.chave = l.chave
      WHERE l.tenant_id = $1::uuid AND l.tipo = $2 AND l.referencia_id = $3::uuid
        AND l.estado = 'emitido' AND r.entregue_at IS NULL
        FOR UPDATE OF r SKIP LOCKED)
`;

/** Os vencidos de todos os *tenants*, como `kamba_batch`, só dos tipos que esta versão trata. */
export const SQL_VENCIDOS = `
  SELECT reminder_id, tenant_id, tipo, referencia_id
    FROM platform.reminders
   WHERE estado = 'pendente' AND proxima_at <= $1::timestamptz AND tipo = ANY($2::text[])
   ORDER BY proxima_at, reminder_id
   LIMIT $3
`;

/** Um vencido, trancado. Zero linhas: outra volta tratou-o, ou alguém o mudou entretanto. */
export const SQL_TRANCAR_LEMBRETE = `
  SELECT contact_id, enviar_at, validade_ate, motivo
    FROM platform.reminders
   WHERE tenant_id = $1::uuid AND reminder_id = $2::uuid
     AND estado = 'pendente' AND proxima_at <= $3::timestamptz
     FOR UPDATE
`;

export const SQL_EMITIDO = `
  UPDATE platform.reminders
     SET estado = 'emitido', chave = $3, motivo = NULL, tratado_at = now(), atualizado_at = now()
   WHERE tenant_id = $1::uuid AND reminder_id = $2::uuid
`;

export const SQL_SALTADO = `
  UPDATE platform.reminders
     SET estado = 'saltado', motivo = $3, tratado_at = now(), atualizado_at = now()
   WHERE tenant_id = $1::uuid AND reminder_id = $2::uuid
`;

export const SQL_ADIADO = `
  UPDATE platform.reminders
     SET motivo = $3, proxima_at = $4::timestamptz, atualizado_at = now()
   WHERE tenant_id = $1::uuid AND reminder_id = $2::uuid AND estado = 'pendente'
`;

/**
 * O que decide se o lembrete pode sair nesta conversa: o modo, a janela, o estado da
 * loja e do canal, e se a última palavra do contacto foi PARAR.
 */
export const SQL_CONVERSA = `
  SELECT c.mode, c.window_expires_at, t.estado AS estado_tenant, tc.estado AS estado_canal,
         EXISTS (SELECT 1 FROM platform.consent_actual a
                  WHERE a.tenant_id = c.tenant_id AND a.contact_id = c.contact_id
                    AND a.purpose = 'marketing' AND NOT a.accepted) AS parou
    FROM platform.conversations c
    JOIN platform.tenants t ON t.id = c.tenant_id
    JOIN platform.tenant_channels tc ON tc.tenant_id = c.tenant_id AND tc.id = c.channel_id
   WHERE c.tenant_id = $1::uuid AND c.id = $2::uuid
`;

/** A resposta, com a validade do lembrete. A chave única impede a segunda. */
export const SQL_ESCREVER_RESPOSTA = `
  INSERT INTO platform.agent_replies
         (tenant_id, chave, contact_id, conversation_id, canal, texto, botoes, turno_iniciado_em,
          template_nome, template_parametros, validade_ate)
  VALUES ($1::uuid, $2, $3::uuid, $4::uuid, 'whatsapp', $5, '[]'::jsonb, $6::timestamptz,
          $7, $8::text[], $9::timestamptz)
      ON CONFLICT (tenant_id, chave) DO NOTHING
  RETURNING reply_id
`;

/** Tranca a marcação para leitura: um cancelamento em curso acaba antes, ou espera. */
export const SQL_TRANCAR_MARCACAO = `
  SELECT booking_id FROM servicos.bookings
   WHERE tenant_id = $1::uuid AND booking_id = $2::uuid
     FOR SHARE
`;

/**
 * Pode-se prometer um aviso a este cliente? O lembrete está por sair, daqui a mais de
 * uma hora (*proposta*: o de quem marca em cima da hora chega logo, e não é «antes da
 * hora»); a loja e o canal estão activos; e há como o enviar: o *template* aprovado,
 * ou a janela ainda aberta à hora dele. O consentimento lê-se à parte.
 */
export const SQL_PROMETIDO = `
  SELECT EXISTS (
    SELECT 1
      FROM platform.reminders l
      JOIN platform.conversations c ON c.tenant_id = l.tenant_id AND c.contact_id = l.contact_id
      JOIN platform.tenants t ON t.id = l.tenant_id AND t.estado = 'ativo'
      JOIN platform.tenant_channels tc ON tc.tenant_id = c.tenant_id AND tc.id = c.channel_id AND tc.estado = 'ativo'
     WHERE l.tenant_id = $1::uuid AND l.tipo = 'marcacao' AND l.referencia_id = $2::uuid
       AND l.estado = 'pendente' AND l.enviar_at > now() + interval '1 hour'
       AND (c.window_expires_at > l.enviar_at + make_interval(secs => $5)
            OR EXISTS (SELECT 1 FROM platform.message_templates m
                        WHERE m.tenant_id = l.tenant_id AND m.name = $3 AND m.lang = $4
                          AND m.status = 'approved' AND m.bloqueado_em IS NULL AND m.category = 'utility'))
  ) AS prometido
`;
