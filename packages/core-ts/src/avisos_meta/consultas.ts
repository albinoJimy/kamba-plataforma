/** O SQL dos avisos da Meta (KAM-441), em constantes, para os ensaios correrem estas cadeias e não cópias. */

/** Os canais de uma conta, de que loja for. Como `kamba_resolver`, que não lê o `waba_id` (revisão `0168`). */
export const SQL_CANAIS_DO_WABA = `
  SELECT tenant_id::text AS tenant_id, channel_id::text AS channel_id, phone_number_id
    FROM platform.canais_do_waba($1)`;

/** Quantos canais têm cada tipo de aviso em vigor. Como `kamba_resolver`. */
export const SQL_CANAIS_COM_AVISO = "SELECT tipo, canais FROM platform.canais_com_aviso()";

/** Os canais que a volta relê. **Sem `tenant_id`**: só como `kamba_resolver`, que os vê todos. */
export const SQL_CANAIS_VIVOS = `
  SELECT c.tenant_id::text AS tenant_id, c.id::text AS channel_id, c.phone_number_id
    FROM platform.tenant_channels c
    JOIN platform.tenants t ON t.id = c.tenant_id
   WHERE c.estado IN ('ativo', 'restrito') AND t.estado <> 'encerrado'
   ORDER BY c.tenant_id, c.id`;

/** O canal, trancado: dois avisos do mesmo canal passam um de cada vez, e o segundo já vê o primeiro. */
export const SQL_CANAL_TRANCADO = `
  SELECT estado, channel_mode, motivo_restricao, quality_rating, avisos_meta
    FROM platform.tenant_channels
   WHERE tenant_id = $1 AND id = $2
     FOR UPDATE`;

export const SQL_GUARDAR_AVISOS = `
  UPDATE platform.tenant_channels SET avisos_meta = $3::jsonb
   WHERE tenant_id = $1 AND id = $2`;

/** Uma restrição que já lá estivesse por outra razão fica com a razão dela, como no `SQL_RESTRINGIR` do KAM-021. */
export const SQL_LIMITAR_CANAL = `
  UPDATE platform.tenant_channels
     SET estado = 'restrito', motivo_restricao = COALESCE(motivo_restricao, 'policy')
   WHERE tenant_id = $1 AND id = $2 AND estado = 'ativo'
  RETURNING id`;

/**
 * Levanta **só** a restrição de `policy`. Se a qualidade está vermelha, o canal continua restrito, e passa a dizê-lo:
 * o vermelho que chegou durante a restrição não a tinha marcado.
 */
export const SQL_SOLTAR_CANAL = `
  UPDATE platform.tenant_channels
     SET estado = CASE WHEN quality_rating = 'red' THEN 'restrito' ELSE 'ativo' END,
         motivo_restricao = CASE WHEN quality_rating = 'red' THEN 'quality' END
   WHERE tenant_id = $1 AND id = $2 AND estado = 'restrito' AND motivo_restricao = 'policy'
  RETURNING id`;

/** Há um aviso deste *template*, do mesmo tipo, mais recente do que este? O valor começa pelo nome e idioma. */
export const SQL_TEMPLATE_MAIS_RECENTE = `
  SELECT 1 FROM platform.channel_quality_log
   WHERE tenant_id = $1 AND evento = $2 AND starts_with(valor_novo, $3) AND ocorrido_em > $4
   LIMIT 1`;

/** O estado do canal para o envio. Como `kamba_app`, no contexto da loja. */
export const SQL_ESTADO_PARA_ENVIO = `
  SELECT estado, motivo_restricao, avisos_meta
    FROM platform.tenant_channels
   WHERE tenant_id = $1 AND phone_number_id = $2`;

/**
 * Volta a pôr na fila a última resposta do assistente em cada conversa do canal, se o envio a recusou com o número
 * parado: não foi entregue, e nem linha do Outbound tem. Só com a janela ainda aberta. Os avisos têm outro caminho, o
 * da `held_notices`. O aviso do ritmo (KAM-603) salta-se: tapava a resposta que o cliente espera. A chave é a mesma, e por isso um segundo evento não manda a mensagem duas vezes.
 */
export const SQL_RESPOSTAS_POR_SAIR = `
  SELECT platform.evt_emitir('agent.replied', 1::smallint, $1::uuid, 'conversation', r.conversation_id::text,
         jsonb_build_object('reply_id', r.reply_id::text, 'thread_id', $1::text || ':' || r.contact_id::text,
                            'conversation_id', r.conversation_id::text, 'contact_id', r.contact_id::text,
                            'canal', 'whatsapp'), 'P0', '{atendimento}'::text[]) AS event_id
    FROM platform.conversations c
    JOIN LATERAL (
      SELECT * FROM platform.agent_replies x
       WHERE x.tenant_id = c.tenant_id AND x.conversation_id = c.id AND x.canal = 'whatsapp'
         AND x.chave !~ ':(notificar_(cliente|dono)|ritmo)'
       ORDER BY x.criado_at DESC LIMIT 1) r ON r.entregue_at IS NULL
   WHERE c.tenant_id = $1::uuid AND c.channel_id = $2::uuid AND c.window_expires_at > now()
     AND (r.validade_ate IS NULL OR r.validade_ate > now())
     AND NOT EXISTS (SELECT 1 FROM platform.outbound_messages o
                      WHERE o.tenant_id = c.tenant_id AND o.idempotency_key = r.chave)`;
