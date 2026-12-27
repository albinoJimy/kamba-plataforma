/**
 * O SQL do consentimento (KAM-022).
 *
 * Em constantes e num módulo só, pela razão que o `outbound/consultas.ts` do
 * KAM-015 e o `qualidade/consultas.ts` do KAM-021 escreveram: a *suite* do
 * *gate* 8 corre **estas** cadeias e não cópias delas, e foi assim que o KAM-009
 * descobriu um `coalesce` em falta que uma cópia no teste escondia.
 *
 * ## Tudo parametrizado, e o `tenant_id` no predicado além da RLS
 *
 * O módulo corre como `kamba_app`, sujeito à RLS, mas um processo de retaguarda
 * pode chamá-lo com outro papel; o `tenant_id` está no predicado **além** da
 * política pela razão do `SQL_JANELA` do KAM-015: ela já o garante, e repeti-lo
 * é o que torna a consulta correcta mesmo corrida sem contexto — devolve zero
 * linhas em vez das de outro.
 *
 * **A `consent_texts` é a excepção, e é a única.** Ela não tem `tenant_id` — é
 * um texto jurídico de plataforma — pelo que a consulta dela não leva nenhum, e
 * não há política a repetir. Fica dito aqui para que a ausência se leia como
 * decisão e não como esquecimento.
 */

/**
 * A versão vigente do aviso para uma finalidade.
 *
 * Parâmetros: `$1` a finalidade, `$2` o instante (`NULL` para `now()`).
 *
 * «Vigente» é a de `vigente_desde` mais alto que **já passou**: uma versão
 * publicada com data futura não vigora, e é assim que se publica um texto novo
 * antes de ele valer. O `LIMIT 1` sobre o `ORDER BY ... DESC` é o índice
 * `consent_texts_vigente_idx` a responder.
 *
 * **Zero linhas é um caso real e não um erro de programação:** a `0015` cria a
 * tabela **vazia**, porque o texto está «a confirmar por parecer» (KAM-104).
 * Quem lê trata a ausência como falha fechada — sem aviso para mostrar, não há
 * consentimento a registar e o AGR não corre.
 */
export const SQL_TEXTO_VIGENTE = `
  SELECT version, texto, vigente_desde
    FROM platform.consent_texts
   WHERE purpose = $1
     AND vigente_desde <= coalesce($2, now())
   ORDER BY vigente_desde DESC
   LIMIT 1
`;

/**
 * O estado corrente do consentimento de um contacto para uma finalidade.
 *
 * Parâmetros: `$1` o *tenant*, `$2` o contacto, `$3` a finalidade.
 *
 * Lê a **vista** `consent_actual` e não a tabela, e isso é o critério 6: «a
 * vista `consent_actual` devolve o último estado por `(tenant, contact,
 * purpose)`». Ler a tabela com um `ORDER BY ... LIMIT 1` dava o mesmo resultado
 * e punha a regra do «último» em dois sítios — e é a vista que a define.
 *
 * A vista leva `security_invoker = true`, pelo que a RLS é a de quem consulta.
 * Sem essa opção, uma vista corre com os privilégios do dono e o isolamento
 * passava a depender do `FORCE` — numa relação onde ninguém iria procurar.
 */
export const SQL_ESTADO = `
  SELECT accepted, text_version
    FROM platform.consent_actual
   WHERE tenant_id = $1 AND contact_id = $2 AND purpose = $3
`;

/**
 * Registra a prova, e **não faz nada** se a mesma prova já passou.
 *
 * Parâmetros: `$1` o *tenant*, `$2` o contacto, `$3` a finalidade, `$4` a versão
 * do texto, `$5` o `accepted`, `$6` o canal, `$7` o resumo, `$8` a hora da Meta
 * (`NULL` para `now()`).
 *
 * ## A idempotência do critério 2 é da base, e o `RETURNING` vazio é o sinal
 *
 * `ON CONFLICT (tenant_id, contact_id, purpose, evidence_hash) DO NOTHING
 * RETURNING id`: o `RETURNING` vazio significa «esta prova já está registada».
 * Não há `SELECT` antes do `INSERT` — entre os dois cabe outro processo, e o
 * critério pede **uma** linha, não «quase sempre uma».
 *
 * O que torna isto suficiente é a composição do resumo: o `wamid` e a hora são
 * **da Meta**, pelo que uma reentrega do mesmo *webhook* produz o mesmo valor.
 * Ver `prova.ts`.
 *
 * **A revogação é uma linha nova e não um `UPDATE`**, e não é por escolha de
 * estilo: a `0015` não concede `UPDATE` a `kamba_app`. O critério 6 e o
 * privilégio dizem a mesma coisa, e o privilégio é o que a prende.
 */
export const SQL_REGISTAR = `
  INSERT INTO platform.consent_event
         (tenant_id, contact_id, purpose, text_version, accepted, canal,
          evidence_hash, ocorrido_em)
  VALUES ($1, $2, $3, $4, $5, $6, $7, coalesce($8, now()))
      ON CONFLICT (tenant_id, contact_id, purpose, evidence_hash) DO NOTHING
   RETURNING id
`;

/**
 * Quantos avisos já saíram nesta conversa (critério 3).
 *
 * Parâmetros: `$1` o *tenant*, `$2` a conversa, `$3` o padrão da chave.
 *
 * ## A contagem sai da chave de idempotência, e não de uma coluna nova
 *
 * «Texto livre em vez de botão repete o aviso até 2 vezes e depois encaminha a
 * `humano`.» Isso precisa de saber quantos avisos já foram enviados — e não há
 * coluna para isso em sítio nenhum do esquema.
 *
 * A alternativa óbvia era criar uma: uma coluna `avisos_enviados` em
 * `conversations`, que o KAM-018 teria de aprender a não mexer, ou uma tabela de
 * contagem. A que se escolheu não acrescenta DDL: o aviso sai com uma
 * `idempotency_key` que **nós** derivamos,
 * `aviso:{conversation_id}:{n}`, e contá-las é um `count(*)` com prefixo. A
 * mesma chave que impede o aviso de sair duas vezes é a que diz quantas vezes
 * saiu.
 *
 * O prefixo entra como **parâmetro** e não interpolado, e o `LIKE` resolve-se
 * pelo índice `outbound_messages_idempotency_uq`, que é
 * `(tenant_id, idempotency_key)`: com o `tenant_id` fixo, o prefixo é um
 * varrimento de intervalo e não da tabela.
 *
 * **Conta o que saiu e o que está na fila**, ao contrário do medidor do
 * KAM-021: ali a pergunta é «quantas pessoas contactámos» e uma mensagem em
 * `queued` não contactou ninguém; aqui a pergunta é «quantas vezes já tentámos
 * avisar», e uma tentativa na fila é uma tentativa — contá-la de menos fazia o
 * gate avisar uma terceira vez.
 */
export const SQL_AVISOS_ENVIADOS = `
  SELECT count(*)::bigint AS avisos
    FROM platform.outbound_messages
   WHERE tenant_id = $1
     AND conversation_id = $2
     AND idempotency_key LIKE $3
`;

/**
 * Os avisos que contam para o tecto (KAM-343, decisão 2A do fundador de 2026-12-13): só os
 * do texto vigente — os enviados desde o `vigente_desde` dele, `$4` — e só os que podiam ter
 * chegado ao cliente: um aviso `failed` ou `suppressed_by_human` não foi visto, e contá-lo
 * mandava a conversa a humano sem o cliente ter lido aviso nenhum. Em pausa, `$5` é o início
 * da pausa (KAM-329) e `$3` o padrão com o sufixo dela.
 *
 * A numeração da chave continua a ser o `SQL_AVISOS_ENVIADOS`, que conta todos: a chave tem
 * de ser única na conversa, e um aviso antigo com o mesmo número calava o novo.
 */
export const SQL_AVISOS_DO_TECTO = `
  SELECT count(*)::bigint AS avisos
    FROM platform.outbound_messages
   WHERE tenant_id = $1
     AND conversation_id = $2
     AND idempotency_key LIKE $3
     AND created_at >= GREATEST($4::timestamptz, coalesce($5::timestamptz, '-infinity'))
     AND state NOT IN ('failed', 'suppressed_by_human')
`;

/**
 * Quando a conversa entrou na pausa corrente (KAM-329): o último
 * `conversation.mode_changed` dela com `modo = pausada`. Como a conversa está em
 * `pausada`, o último evento para `pausada` é a entrada na pausa de agora — uma
 * saída teria emitido outro modo, e uma nova entrada outro `pausada`.
 *
 * `NULL` quando a retenção já apagou o evento (o outbox publicado purga-se).
 */
export const SQL_INICIO_DA_PAUSA = `
  SELECT max(criado_at) AS desde
    FROM platform.events_outbox
   WHERE tenant_id = $1
     AND tipo = 'conversation.mode_changed'
     AND agregado_tipo = 'conversa'
     AND agregado_id = $2
     AND envelope -> 'payload' ->> 'modo' = 'pausada'
`;

/**
 * O nome da loja, para o marcador do texto do aviso.
 *
 * Parâmetros: `$1` o *tenant*.
 *
 * É o `tenants.nome`, que o dicionário §3.2 declara como «nome do negócio, não
 * de pessoa singular» — e o inventário de `db/tests/test_inventario.py` tem essa
 * resposta escrita na coluna. **Não é dado pessoal**, e é por isso que pode
 * entrar num texto que se envia e num resumo que se guarda.
 */
export const SQL_NOME_DA_LOJA = `
  SELECT nome
    FROM platform.tenants
   WHERE id = $1
`;

/**
 * O contacto da conversa `$2` revogou o `marketing` desde o instante `$3` (KAM-343, fase 4)?
 * Pelo `registado_em`, o nosso relógio, e não pelo `ocorrido_em`, que é o da Meta e tem
 * resolução de segundos (achado 3 da revisão da fase 4): o instante comparado é nosso.
 * Lê-se antes de escrever a quem pediu para parar, fora do *job* que o pediu.
 */
export const SQL_PAROU_DESDE = `
  SELECT EXISTS (
           SELECT 1
             FROM platform.consent_event e
             JOIN platform.conversations c
               ON c.tenant_id = e.tenant_id AND c.contact_id = e.contact_id
            WHERE e.tenant_id = $1
              AND c.id = $2
              AND e.purpose = 'marketing'
              AND NOT e.accepted
              AND e.registado_em >= $3
         ) AS parou
`;

/** O mesmo, desde que a passagem `$2` abriu: a reabertura e as alternativas não lhe vão. */
export const SQL_PAROU_NA_PASSAGEM = `
  SELECT EXISTS (
           SELECT 1
             FROM platform.handoffs h
             JOIN platform.conversations c
               ON c.tenant_id = h.tenant_id AND c.id = h.conversation_id
             JOIN platform.consent_event e
               ON e.tenant_id = c.tenant_id AND e.contact_id = c.contact_id
            WHERE h.tenant_id = $1
              AND h.handoff_id = $2
              AND e.purpose = 'marketing'
              AND NOT e.accepted
              AND e.registado_em >= h.opened_at
         ) AS parou
`;

/**
 * A repetição `k` de uma mensagem do gate ainda é precisa (KAM-343, critério 8)? Duas perguntas,
 * as duas contadas da linha **falhada** da mensagem original (`$3`, a chave dela), lida da base
 * e não do relógio de quem enfileirou:
 *
 * - `saiu`: alguma coisa chegou à conversa `$2` depois dela, que não falhou nem foi calada (uma
 *   repetição anterior, a resposta do assistente, o aviso de uma mensagem seguinte);
 * - `parou`: o contacto revogou o `marketing` depois dela (achado 6 da revisão da fase 4).
 *
 * Sem a linha original (o canal sem credencial não a deixa nascer) as duas são falsas, e a
 * repetição tenta. E uma terceira, que se pergunta à conversa e não à linha:
 *
 * - `sem_contacto`: a conversa já não existe, ou o contacto dela pediu para o apagarem (KAM-524).
 *   Não há a quem repetir, nem quem passar a um colega. Segue as fusões, como a identidade: o
 *   apagamento data só quem ficou.
 */
export const SQL_REPETICAO_DISPENSADA = `
  WITH original AS (
         SELECT o.created_at, c.contact_id
           FROM platform.outbound_messages o
           JOIN platform.conversations c
             ON c.tenant_id = o.tenant_id AND c.id = o.conversation_id
          WHERE o.tenant_id = $1
            AND o.conversation_id = $2
            AND o.idempotency_key = $3
       )
  SELECT EXISTS (
           SELECT 1
             FROM platform.outbound_messages m, original
            WHERE m.tenant_id = $1
              AND m.conversation_id = $2
              AND m.created_at > original.created_at
              AND m.state NOT IN ('failed', 'suppressed_by_human')
         ) AS saiu,
         EXISTS (
           SELECT 1
             FROM platform.consent_event e, original
            WHERE e.tenant_id = $1
              AND e.contact_id = original.contact_id
              AND e.purpose = 'marketing'
              AND NOT e.accepted
              AND e.registado_em >= original.created_at
         ) AS parou,
         NOT EXISTS (
           WITH RECURSIVE cadeia(contacto, passos) AS (
                  SELECT c.contact_id, 0
                    FROM platform.conversations c
                   WHERE c.tenant_id = $1
                     AND c.id = $2
                  UNION ALL
                  SELECT k.merged_into, f.passos + 1
                    FROM cadeia f
                    JOIN platform.contacts k ON k.tenant_id = $1 AND k.contact_id = f.contacto
                   WHERE k.merged_into IS NOT NULL AND f.passos < 8
                )
           SELECT 1
             FROM cadeia f
             JOIN platform.contacts k ON k.tenant_id = $1 AND k.contact_id = f.contacto
            WHERE k.merged_into IS NULL
              AND k.erased_at IS NULL
         ) AS sem_contacto
`;

/**
 * Uma mensagem devida já não se repete (KAM-487)? Desde a primeira tentativa (`$3`):
 *
 * - `saiu`: outra mensagem já chegou à conversa (um colega que respondeu, o aviso da pausa);
 * - `parou`: o contacto disse «PARAR»;
 * - `passou`: a passagem que ela anuncia (`$4`) já fechou, ou alguém da loja já falou (também pela app
 *   do WhatsApp, que não deixa linha de saída); sem passagem, o cliente já voltou a escrever, e quem
 *   lhe responde é o gate ou o assistente, ou a conversa já está com um colega.
 */
export const SQL_MENSAGEM_DISPENSADA = `
  SELECT EXISTS (
           SELECT 1 FROM platform.outbound_messages m
            WHERE m.tenant_id = c.tenant_id AND m.conversation_id = c.id AND m.created_at >= $3
              AND m.idempotency_key <> $5 AND m.state NOT IN ('failed', 'suppressed_by_human')
         ) AS saiu,
         EXISTS (
           SELECT 1 FROM platform.consent_event e
            WHERE e.tenant_id = c.tenant_id AND e.contact_id = c.contact_id
              AND e.purpose = 'marketing' AND NOT e.accepted AND e.registado_em >= $3
         ) AS parou,
         CASE WHEN $4::text IS NULL THEN c.mode = 'humano' OR coalesce(c.last_inbound_at > $3, false)
              ELSE coalesce(c.last_human_activity_at >= $3, false) OR NOT EXISTS (
                SELECT 1 FROM platform.handoffs h
                 WHERE h.tenant_id = c.tenant_id AND h.handoff_id = $4 AND h.status IN ('waiting', 'degraded')
              ) END AS passou
    FROM platform.conversations c
   WHERE c.tenant_id = $1 AND c.id = $2`;

/**
 * Quantos avisos de consentimento se esgotaram na conversa `$2` (KAM-343, decisão 6A): a
 * **última** repetição falhada de cada um, pela chave dela (`$3`, o padrão
 * `aviso:{conversation_id}:%:r{n}%`, com ou sem o sufixo da pausa). Todas as versões do texto e
 * todas as pausas: o tecto é absoluto. Uma repetição que nem chegou a ter linha (o canal sem
 * credencial) não conta.
 */
export const SQL_AVISOS_ESGOTADOS = `
  SELECT count(*)::bigint AS esgotados
    FROM platform.outbound_messages
   WHERE tenant_id = $1
     AND conversation_id = $2
     AND idempotency_key LIKE $3
     AND state = 'failed'
`;
