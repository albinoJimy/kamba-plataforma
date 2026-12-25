/**
 * As instruções dos dois consumidores da resposta do AGR (KAM-224).
 *
 * Correm **dentro** da transacção do consumo do KAM-006, como `kamba_app`, com o
 * `app.tenant_id` do envelope: a `agent_replies`, a `conversations` e a
 * `tenant_channels` têm RLS `FORCE`, e a linha de outro tenant não se vê.
 */

/**
 * A resposta de canal `whatsapp`, com o canal e o `phone_number_id` da conversa.
 *
 * Com o *template* que o AGR escolheu, quando o escolheu (`template_nome` e
 * `template_parametros`, revisão `0076` do KAM-221), e com a chave do STO da
 * imagem que sai antes do texto (`media_ref`, KAM-246), e com a lista do P13
 * (`lista` e `lista_titulo`, revisão `0106` do KAM-375), e com a `validade_ate` de um lembrete
 * (KAM-438).
 *
 * O `tenant_id` e o `conversation_id` repetem-se no `WHERE` de propósito: o
 * `reply_id` do evento tem de ser **desta** conversa, e não só deste tenant. A
 * linha tranca-se (`FOR UPDATE OF r`): duas entregas concorrentes do mesmo
 * evento a dois consumidores do mesmo nome serializam aqui.
 */
export const SQL_RESPOSTA_DO_WHATSAPP = `
  SELECT r.reply_id, r.chave, r.contact_id, r.conversation_id, r.texto, r.botoes,
         r.template_nome, r.template_parametros, r.media_ref, r.lista, r.lista_titulo,
         r.pede_localizacao, r.turno_iniciado_em, r.entregue_at, r.validade_ate, c.channel_id, tc.phone_number_id
    FROM platform.agent_replies r
    JOIN platform.conversations c
      ON c.tenant_id = r.tenant_id AND c.id = r.conversation_id
    JOIN platform.tenant_channels tc
      ON tc.tenant_id = c.tenant_id AND tc.id = c.channel_id
   WHERE r.tenant_id = $1 AND r.reply_id = $2 AND r.conversation_id = $3
     AND r.canal = 'whatsapp'
     FOR UPDATE OF r`;

/** A resposta de canal `painel`, trancada, para a marcar entregue uma vez. */
export const SQL_RESPOSTA_DO_PAINEL = `
  SELECT r.reply_id, r.entregue_at
    FROM platform.agent_replies r
   WHERE r.tenant_id = $1 AND r.reply_id = $2 AND r.conversation_id = $3
     AND r.canal = 'painel'
     FOR UPDATE`;

/** Marca a entrega. Só a primeira vez: um `entregue_at` não se reescreve. */
export const SQL_MARCAR_ENTREGUE = `
  UPDATE platform.agent_replies SET entregue_at = now()
   WHERE tenant_id = $1 AND reply_id = $2 AND entregue_at IS NULL`;

/**
 * O consumidor e o evento de uma chave de aviso do AGR (`chave_da_accao`, §6.3), com o sufixo dos
 * avisos que voltaram depois de calados (KAM-475).
 */
export const CHAVE_DO_AVISO = /^(agr_[a-z]+):([0-9a-f-]{36}):notificar_cliente(?::volta-\d+)?$/;

/** Quantas vezes um aviso se cala no envio até a loja ter de avisar o cliente. *Proposta*. */
export const TECTO_DE_SUPRESSOES = 5;

/**
 * Um aviso que o AGR escreveu e não saiu fica por dar (KAM-475), na transacção que consome a
 * resposta. `$6` diz que quem o calou foi o modo da conversa: volta a `guardado`, com mais uma
 * supressão, e só ao `TECTO_DE_SUPRESSOES` (`$7`) passa a `por_avisar`. Qualquer outra recusa é
 * `por_avisar` logo. O tipo e o pedido saem do arquivo; sem o evento lá não há linha.
 */
export const SQL_AVISO_POR_DAR = `
  INSERT INTO platform.held_notices AS h
         (tenant_id, consumer, event_id, destinatario, tipo, order_id, contact_id, conversation_id,
          estado, motivo, supressoes)
  SELECT e.tenant_id, $2, e.event_id, 'cliente', e.envelope->>'tipo', (e.envelope->'payload'->>'order_id')::uuid,
         $4::uuid, $5::uuid,
         CASE WHEN $6::boolean THEN 'guardado' ELSE 'por_avisar' END,
         $8, CASE WHEN $6::boolean THEN 1 ELSE 0 END
    FROM platform.events_log e
   WHERE e.tenant_id = $1 AND e.event_id = $3::uuid
      ON CONFLICT (tenant_id, consumer, event_id, destinatario) DO UPDATE
     SET supressoes = h.supressoes + EXCLUDED.supressoes,
         estado = CASE WHEN h.supressoes + EXCLUDED.supressoes >= $7::integer THEN 'por_avisar'
                       ELSE EXCLUDED.estado END,
         motivo = EXCLUDED.motivo, nota_at = NULL, mudado_at = now()
  RETURNING estado`;

/** A chave de um aviso ao dono (KAM-434, `eventos/ao_dono.py`), com o sufixo dos que voltaram. */
export const CHAVE_DO_AVISO_AO_DONO = /^agr_[a-z]+:[0-9a-f-]{36}:notificar_dono(?::volta-\d+)?$/;

/**
 * A mensagem ao dono não saiu: os avisos que ela levava ficam por dar (KAM-434). Uma mensagem leva
 * vários, e são os que passaram a `enviado` na transacção que a escreveu, logo com o mesmo `now()`.
 * `$3` diz que de certeza não chegou, e que pode voltar a sair: `guardado`. Sem essa certeza é
 * `por_avisar`, que se vê no painel e nunca se reenvia.
 */
export const SQL_AVISOS_AO_DONO_POR_DAR = `
  UPDATE platform.held_notices h
     SET estado = CASE WHEN $3::boolean THEN 'guardado' ELSE 'por_avisar' END,
         motivo = $4, supressoes = h.supressoes + 1, mudado_at = now()
    FROM platform.agent_replies r
   WHERE r.tenant_id = $1 AND r.reply_id = $2::uuid
     AND h.tenant_id = r.tenant_id AND h.destinatario = 'dono' AND h.estado = 'enviado'
     AND h.mudado_at = r.criado_at`;

/** Os pedidos que iam na mesma mensagem (KAM-477) seguem o destino dela: `$4` e `$5` são os do aviso que a levava. */
export const SQL_JUNTOS_POR_DAR = `
  UPDATE platform.held_notices
     SET estado = $4, motivo = $5, junto_a = NULL, nota_at = NULL, mudado_at = now()
   WHERE tenant_id = $1 AND consumer = $2 AND junto_a = $3::uuid AND destinatario = 'cliente'
     AND estado = 'enviado'`;

/** Manda o AGR olhar outra vez para o que está guardado, com o modo de agora (KAM-475). */
export const SQL_EMITIR_AVISO_GUARDADO = `
  SELECT platform.evt_emitir('conversation.notice_held', 1::smallint, $1::uuid, 'conversation', $2,
         jsonb_build_object('thread_id', $1::text || ':' || $3::text,
                            'conversation_id', $2::text, 'contact_id', $3::text))`;

/**
 * O estado da linha do Outbound de uma chave, quando o `Saida` diz `repetido`.
 *
 * O `Saida` responde `ok` a uma chave que já passou **sem olhar ao estado** da
 * linha: uma linha `queued` (o processo morreu entre a linha e a rede) ou
 * `failed` também é «repetida». Só uma linha que saiu conta como entregue.
 *
 * O `wamid` e o `error_code` são do KAM-227: uma linha com `wamid` foi aceite
 * pela Meta e nunca se reenvia, e um `failed` com código ambíguo pode ter saído
 * (`decidirEnvio`, no `efeito.ts`).
 */
export const SQL_ESTADO_DO_ENVIO = `
  SELECT state, wamid, error_code FROM platform.outbound_messages
   WHERE tenant_id = $1 AND idempotency_key = $2`;
