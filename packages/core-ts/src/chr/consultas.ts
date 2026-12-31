/**
 * O SQL do CHR (KAM-014), num ficheiro só.
 *
 * Está separado da lógica pela mesma razão que o `entrada/consultas.ts` está
 * separado do `registo.ts`: a suite de base de dados (`db/tests_chr/`) lê estas
 * constantes **deste ficheiro** e exercita-as contra um PostgreSQL real, pela
 * classe `ConsultaDoTypeScript` de `db/tests/base.py`. Uma cópia do SQL no
 * teste provava que a cópia funciona.
 *
 * **Os marcadores são `$n` e a ordem em que aparecem no texto importa**: o
 * `pg8000` da suite Python não tem `$n`, tem `%s`, e liga-os pela ordem de
 * aparição. A `ConsultaDoTypeScript` reordena, mas só se a numeração for
 * contígua a partir de 1.
 *
 * ## Três papéis, três grupos de consultas
 *
 * `kamba_resolver` responde a pergunta que se faz **antes** de haver contexto
 * (a que tenant pertence este `phone_number_id`) e corre a guarda de arranque
 * do ADR-011. `kamba_app` abre e lê a conversa, **com** contexto de tenant.
 * `kamba_identity` reaponta conversas numa fusão de contactos, dentro da
 * transacção da fusão. Nenhum dos três faz o trabalho de outro, e os
 * privilégios da revisão `0009` são exactamente estes.
 */

/**
 * O canal e o tenant de um `phone_number_id`. Corre como `kamba_resolver`.
 *
 * Sem contexto de tenant, e é isso que o papel existe para permitir: a política
 * `resolver_leitura` (`FOR SELECT TO kamba_resolver USING (true)`) deixa-o ver
 * as linhas de todos os tenants, em dez colunas e mais nada.
 *
 * **Devolve zero ou uma linha**, e isso é a `tenant_channels_phone_number_id_uq`
 * da `0001`: o `phone_number_id` é único em toda a plataforma, sem `tenant_id`
 * na chave. É o que torna a resolução determinística — e é também o que faz o
 * `phone_number_id` de A nunca poder devolver o contexto de B, porque não há
 * duas linhas onde escolher.
 *
 * O `JOIN` com `tenants` é interno de propósito: um canal cujo tenant não
 * exista não é um canal conhecido. A FK da `0001` já o impede, e a consulta não
 * depende disso.
 */
export const SQL_CANAL = `
  SELECT c.tenant_id::text AS tenant_id,
         c.id::text        AS channel_id,
         c.vertical        AS vertical,
         t.plano           AS plano,
         t.estado          AS estado_tenant,
         c.estado          AS estado_canal,
         c.channel_mode    AS channel_mode,
         c.origem          AS origem,
         t.tipo            AS tipo_tenant
    FROM platform.tenant_channels c
    JOIN platform.tenants t ON t.id = c.tenant_id
   WHERE c.phone_number_id = $1
`;

/**
 * A guarda de arranque do ADR-011: conta as linhas de Fluxo B. Como
 * `kamba_resolver`.
 *
 * Uma consulta e não três, ao contrário do espelho Python
 * (`libs/py-core/src/kamba_core/fluxo_piloto.py`), e a razão é a mesma pela
 * qual o espelho usa três: ali cada uma tem a sua descrição na lista
 * `VERIFICACOES`; aqui as três contagens saem numa linha e a mensagem compõe-se
 * no código. **Os números têm de ser os mesmos**, e há um teste que os compara
 * com os do Python contra a mesma base.
 *
 * A terceira contagem é **mais larga** do que o critério de aceitação, que
 * nomeia só `vertical = 'assistente'`: uma comparação por igualdade não via
 * `assistente_v2`. Lista de permitidas, como no espelho.
 */
export const SQL_GUARDA_FLUXO_B = `
  SELECT (SELECT count(*) FROM platform.tenants
           WHERE tipo = $1)                                AS tenants_plataforma,
         (SELECT count(*) FROM platform.tenant_channels
           WHERE origem = $2)                              AS canais_plataforma,
         (SELECT count(*) FROM platform.tenant_channels
           WHERE NOT (vertical = ANY($3::text[])))         AS verticais_fora
`;

/**
 * O papel desta ligação vê **todas** as linhas das duas tabelas?
 *
 * É a mesma pergunta — e a mesma resposta — do `CONSULTA_DE_VISIBILIDADE` do
 * espelho Python, e existe pelo mesmo motivo: a guarda conta linhas, e uma
 * contagem só vale se quem conta vir todas. Com a RLS do KAM-004 (`FORCE`,
 * política por `app.tenant_id`), um papel sem contexto vê **zero** — e a guarda
 * devolveria «pode arrancar» sobre uma base cheia de Fluxo B.
 *
 * Três vias, e basta uma: o papel contorna a RLS; nenhuma das duas tabelas a
 * tem activa; ou o papel tem, **em cada uma das duas**, uma política permissiva
 * de leitura total (`SELECT` ou `ALL`, `USING (true)`) **e** nenhuma restritiva
 * lha estreita. A terceira é a do `kamba_resolver`.
 *
 * O texto é o do espelho, instrução por instrução, e há um teste que compara os
 * dois resultados contra a mesma base. Divergir aqui era ter duas guardas com
 * opiniões diferentes sobre a mesma base.
 */
export const SQL_VISIBILIDADE = `
  SELECT COALESCE((SELECT rolbypassrls OR rolsuper FROM pg_roles
                    WHERE rolname = current_user), false)
      OR NOT EXISTS (SELECT 1 FROM pg_class c
                       JOIN pg_namespace n ON n.oid = c.relnamespace
                      WHERE n.nspname = 'platform'
                        AND c.relname IN ('tenants', 'tenant_channels')
                        AND c.relrowsecurity)
      OR ((SELECT count(DISTINCT tablename) FROM pg_policies
            WHERE schemaname = 'platform'
              AND tablename IN ('tenants', 'tenant_channels')
              AND permissive = 'PERMISSIVE' AND cmd IN ('SELECT', 'ALL')
              AND qual = 'true' AND current_user = ANY(roles)) = 2
          AND NOT EXISTS (SELECT 1 FROM pg_policy p
                            JOIN pg_class c ON c.oid = p.polrelid
                            JOIN pg_namespace n ON n.oid = c.relnamespace
                           WHERE n.nspname = 'platform'
                             AND c.relname IN ('tenants', 'tenant_channels')
                             AND NOT p.polpermissive
                             AND p.polcmd IN ('r', '*')
                             AND (0 = ANY(p.polroles)
                                  OR EXISTS (SELECT 1 FROM unnest(p.polroles) AS papel(oid)
                                              WHERE papel.oid <> 0
                                                AND pg_has_role(current_user, papel.oid, 'MEMBER')))))
        AS ve_tudo
`;

/**
 * Abre ou reabre a conversa de um (tenant, contacto, canal). Como `kamba_app`,
 * **com** contexto de tenant.
 *
 * `ON CONFLICT ... DO UPDATE` sobre a `conversations_tenant_contact_channel_uq`:
 * a primeira mensagem cria a conversa, as seguintes empurram a janela. É o que
 * torna o caminho idempotente — a repetição do mesmo `wamid` não cria uma
 * segunda conversa, porque não há segunda linha onde a criar.
 *
 * **O `mode` não aparece no `SET`**, e não é esquecimento: `kamba_app` não tem
 * `UPDATE (mode)` (revisão `0009`), e uma entrada que chega não muda quem tem a
 * palavra. O que a conversa **devolve** é o `mode` que lá está, e é com ele que
 * o CHR decide se entrega ao AGR ou ao dono.
 *
 * A janela escreve-se com valores vindos de fora (`$4`, `$5`) e não com
 * `now()`: é o relógio injectável que os testes da matriz de estados precisam,
 * e é o mesmo instante que o `window_expires_at` deriva — com dois `now()` numa
 * instrução, o `conversations_janela_ck` continuava satisfeito mas os dois
 * tempos vinham de leituras diferentes do relógio.
 */
export const SQL_ABRIR_CONVERSA = `
  INSERT INTO platform.conversations
         (tenant_id, contact_id, channel_id, last_inbound_at, window_expires_at)
  VALUES ($1, $2, $3, $4, $5)
  ON CONFLICT (tenant_id, contact_id, channel_id) DO UPDATE
     SET last_inbound_at   = GREATEST(conversations.last_inbound_at, EXCLUDED.last_inbound_at),
         window_expires_at = GREATEST(conversations.window_expires_at, EXCLUDED.window_expires_at)
  RETURNING id::text AS id, mode
`;

/**
 * O sinal do teste ponta a ponta (KAM-202, critério 1): o instante em que chegou
 * a palavra do teste a esta conversa. Como `kamba_app`, com contexto, na mesma
 * transacção que abre a conversa e com o mesmo relógio (`$3`).
 *
 * É o que o observador de produção lê (`activacao/observador_sql.ts`): o texto
 * da mensagem não se guarda (ADR-010), e sem este instante não havia forma de
 * saber que o `inbound` era o «teste». Só o instante e mais nada: nem a palavra,
 * nem o telefone. A aplicação tem `UPDATE` só nesta coluna (revisão da
 * publicação segura).
 */
export const SQL_MARCAR_TESTE_RECEBIDO = `
  UPDATE platform.conversations
     SET teste_recebido_at = $3
   WHERE tenant_id = $1 AND id = $2
`;

/**
 * O cliente tocou em «Continuar» com a conversa em `bot` (KAM-620). Como `kamba_app`, com o tenant no `app.tenant_id`.
 *
 * Em `pausada` a transição para `bot` cancela a passagem por abrir (KAM-459). Em `bot` não há transição nenhuma, e a
 * passagem pode ainda nem estar na base (KAM-579): fica o instante, e quem a reabre lê-o (`PASSAGEM_DISPENSADA`).
 * É o do toque, e não o de uma repetição da fila: essa podia vir depois de o cliente voltar a pedir um colega.
 */
export const SQL_ESCOLHER_O_ASSISTENTE = `
  UPDATE platform.conversations
     SET assistente_escolhido_at = GREATEST(assistente_escolhido_at, $3)
   WHERE tenant_id = $1 AND id = $2
`;

/**
 * Esta conversa é a do teste que o dono tem aberto (KAM-547)? Parâmetros: o tenant, a conversa e agora.
 *
 * A palavra do teste chegou a **esta** conversa depois de a tentativa abrir, e a janela ainda não fechou. A resposta
 * ao «Continuar» do aviso conta pela mesma palavra. Como `kamba_app`, com contexto: lê a `onboarding_smoke` da loja.
 */
export const SQL_TESTE_ABERTO = `
  SELECT EXISTS (
    SELECT 1 FROM platform.onboarding_smoke s
      JOIN platform.conversations v ON v.tenant_id = s.tenant_id
     WHERE s.tenant_id = $1 AND v.id = $2 AND s.resultado = 'pendente'
       AND s.iniciada_em <= $3 AND s.expira_em >= $3
       AND v.teste_recebido_at >= s.iniciada_em) AS aberto
`;

/**
 * O papel do contacto que escreveu (KAM-118). Como `kamba_app`, com contexto.
 *
 * Lê-se na **mesma** transacção que abre a conversa, e com o mesmo contexto: o
 * `tenant_id` é o do canal e o `contact_id` o que a identidade acabou de
 * resolver nesse tenant, pelo que o dono do tenant A a escrever para a loja B lê
 * aqui o papel do **seu contacto em B**, que é `cliente`. O `tenant_id` vai no
 * `WHERE` além da RLS, como em todas as consultas do CHR: a política é a rede,
 * e a consulta diz o que quer.
 *
 * Zero linhas (o contacto foi fundido entre a resolução e esta leitura) dá
 * `cliente`, que é a omissão segura: ver o `personaDe`.
 */
export const SQL_PAPEL = `
  SELECT papel
    FROM platform.contacts
   WHERE tenant_id = $1 AND contact_id = $2
`;

/**
 * O assistente desta loja está parado por falta de pagamento (KAM-534)? Lê-se em cada mensagem, sem *cache*: assim que a
 * mensalidade fica paga, a mensagem seguinte já tem resposta. Uma loja sem assinatura não está parada.
 */
export const SQL_ASSISTENTE_PARADO = `
  SELECT assistente_parado_em IS NOT NULL AS parado FROM platform.subscriptions WHERE tenant_id = $1
`;

/** Este contacto é a segunda pessoa que confirma pagamentos nesta loja (KAM-433)? Só se pergunta com o assistente parado. */
export const SQL_CONFIRMA_PAGAMENTOS = `
  SELECT EXISTS (SELECT 1 FROM platform.payment_confirmers
                  WHERE tenant_id = $1 AND contact_id = $2 AND ativo AND pode_segunda_aprovacao) AS confirma
`;

/**
 * Se o contacto tem uma cobrança por transferência à espera de pagamento (KAM-402): o que decide se
 * um PDF dele se guarda, e se o ficheiro que falhou se volta a tentar. Como `kamba_app`, com contexto.
 *
 * O predicado é o da `aberta` do `SQL_COBRANCAS` do AGR (`verticais/vendedor/comprovativo_do_cliente.py`), e um
 * ensaio confronta os dois. O comprador é o contacto que ficou de uma fusão, até oito passos.
 */
export const SQL_TRANSFERENCIA_POR_PAGAR = `
  SELECT EXISTS (
    SELECT 1
      FROM platform.payment_charges c
      JOIN platform.orders_mirror o ON o.tenant_id = c.tenant_id AND o.id = c.order_id
     WHERE c.tenant_id = $1
       AND c.provider = 'manual' AND c.metodo IS DISTINCT FROM 'cod'
       AND c.estado IN ('emitida', 'pendente_confirmacao')
       AND o.estado IN ('aguarda_pagamento', 'pendente_confirmacao')
       AND (WITH RECURSIVE cadeia(contacto, passos) AS (
              SELECT o.contact_id, 0
              UNION ALL
              SELECT k.merged_into, f.passos + 1
                FROM cadeia f
                JOIN platform.contacts k ON k.tenant_id = o.tenant_id AND k.contact_id = f.contacto
               WHERE k.merged_into IS NOT NULL AND f.passos < 8)
            SELECT contacto FROM cadeia ORDER BY passos DESC LIMIT 1) = $2
  ) AS por_pagar
`;

/**
 * O texto de uma mensagem `text` do WhatsApp na fonte persistida (KAM-232),
 * como `kamba_app` e com o tenant do canal resolvido no `app.tenant_id`.
 *
 * Parâmetros: `message_id` (o `messageIdDe` do `wamid`), `tenant_id`,
 * `contact_id`, `conversation_id` e o texto. O canal é o literal `whatsapp`, e
 * não um parâmetro: esta instrução não escreve uma mensagem do painel.
 *
 * **A reentrega não grava segunda linha**: o `message_id` é determinístico, e o
 * `ON CONFLICT (message_id) DO NOTHING` deixa a primeira. Sem `RETURNING`: o
 * identificador já é conhecido, e uma linha que ficou da primeira entrega é a
 * mesma mensagem. O `INSERT` do `message_id` é a revisão `0083` (só o `GRANT`).
 */
export const SQL_GRAVAR_MENSAGEM_DO_WHATSAPP = `
  INSERT INTO platform.agent_messages
         (message_id, tenant_id, contact_id, conversation_id, canal, texto)
  VALUES ($1, $2, $3, $4, 'whatsapp', $5)
  ON CONFLICT (message_id) DO NOTHING
`;

/**
 * A pergunta que o cliente fez antes do «Continuar» e a que ninguém respondeu
 * (KAM-343, decisão 5A do fundador de 2026-12-14). Como `kamba_app`, com o tenant
 * no `app.tenant_id`. Parâmetros: `tenant_id`, `conversation_id`.
 *
 * É a última mensagem `whatsapp` da conversa, das últimas 24 h (*proposta*), depois
 * da qual **só saiu o que o gate envia** — o aviso (com as repetições e o sufixo
 * de pausa) e o «Saber mais». Uma resposta do assistente, do HND ou de uma pessoa
 * depois dela quer dizer que já foi respondida. A chave nula conta como resposta.
 */
export const SQL_PERGUNTA_PENDENTE = `
  SELECT m.message_id::text AS message_id
    FROM platform.agent_messages m
   WHERE m.tenant_id = $1
     AND m.conversation_id = $2
     AND m.canal = 'whatsapp'
     AND m.criado_at > now() - interval '24 hours'
     AND NOT EXISTS (
           SELECT 1
             FROM platform.outbound_messages o
            WHERE o.tenant_id = $1
              AND o.conversation_id = $2
              AND o.created_at > m.criado_at
              AND coalesce(o.idempotency_key, '') NOT LIKE 'aviso:%'
              AND coalesce(o.idempotency_key, '') NOT LIKE 'enviar_politica:%'
         )
   ORDER BY m.criado_at DESC
   LIMIT 1
`;

/**
 * As conversas do contacto absorvido numa fusão. Como `kamba_identity`, dentro
 * da transacção da fusão.
 *
 * Devolve, por conversa do absorvido, o canal e os tempos — e o `id` da
 * conversa que o contacto que **fica** já tem nesse canal, se tiver. É esse
 * `LEFT JOIN` que separa os dois casos do gancho: sem colisão, reaponta-se; com
 * colisão, dobram-se os tempos na que fica.
 */
export const SQL_CONVERSAS_A_FUNDIR = `
  SELECT de.id::text                 AS id_de,
         de.channel_id::text         AS channel_id,
         de.last_inbound_at          AS last_inbound_at,
         de.window_expires_at        AS window_expires_at,
         de.last_human_activity_at   AS last_human_activity_at,
         para.id::text               AS id_para,
         para.last_inbound_at        AS para_last_inbound_at,
         para.window_expires_at      AS para_window_expires_at,
         para.last_human_activity_at AS para_last_human_activity_at
    FROM platform.conversations de
    LEFT JOIN platform.conversations para
           ON para.tenant_id  = de.tenant_id
          AND para.channel_id = de.channel_id
          AND para.contact_id = $1
   WHERE de.tenant_id = $2 AND de.contact_id = $3
   ORDER BY de.channel_id
`;

/** Reaponta uma conversa para o contacto que fica. Como `kamba_identity`. */
export const SQL_REPONTAR_CONVERSA = `
  UPDATE platform.conversations SET contact_id = $1 WHERE id = $2
`;

/**
 * Dobra os tempos do absorvido na conversa que fica. Como `kamba_identity`.
 *
 * `GREATEST` com `NULL`: em PostgreSQL, `GREATEST` **ignora** os nulos e
 * devolve o maior dos restantes (ao contrário do SQL padrão), que é
 * exactamente o que se quer — uma conversa sem actividade humana não apaga a
 * actividade humana da outra. A janela fica com a mais tardia das duas, e os
 * dois tempos movem-se juntos para o `conversations_janela_ck` continuar
 * satisfeito.
 */
export const SQL_DOBRAR_CONVERSA = `
  UPDATE platform.conversations
     SET last_inbound_at        = GREATEST(last_inbound_at, $1),
         window_expires_at      = GREATEST(window_expires_at, $2),
         last_human_activity_at = GREATEST(last_human_activity_at, $3)
   WHERE id = $4
`;
