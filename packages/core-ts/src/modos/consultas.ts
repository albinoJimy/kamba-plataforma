/**
 * O SQL dos modos da conversa (KAM-018), num ficheiro só.
 *
 * Em constantes e separado da lógica pela razão que o `chr/consultas.ts` e o
 * `outbound/consultas.ts` já escreveram: a *suite* do *gate* 8 corre **estas**
 * cadeias e não cópias delas, e foi assim que o KAM-009 descobriu um `coalesce`
 * em falta que uma cópia no teste escondia.
 *
 * **Os marcadores são `$n` e a ordem em que aparecem no texto importa**: o
 * `pg8000` da suite Python não tem `$n`, tem `%s`, e liga-os pela ordem de
 * aparição. A `ConsultaDoTypeScript` reordena, mas só se a numeração for
 * contígua a partir de 1.
 *
 * ## Três coisas que este SQL faz, e que vale a pena ver antes de as ler
 *
 * **A exclusão mútua é da base.** O `SQL_TRANCAR_CONVERSA` é um
 * `pg_advisory_xact_lock` sobre `(tenant_id, contact_id)`, e é o mesmo *lock*
 * que a transição de modo e a verificação pré-envio tomam. Dentro da secção
 * crítica, um dos dois corre inteiro antes de o outro começar — o que é o que
 * torna «o bot não fala depois de o *echo* estar registado» uma propriedade e
 * não uma probabilidade.
 *
 * **A tabela de transições é da base também.** O `SQL_MUDAR_MODO` leva
 * `AND mode = ANY($4)` com o que o `origensDe` do `transicoes.ts` devolve, e não
 * lê para decidir e escreve depois. É o padrão do `SQL_AVANCAR_ESTADO` do
 * KAM-015: dois processos a disparar o mesmo gatilho chegam em dois processos, e
 * só a base os serializa. O `transicoes.ts` existe para **saber qual** é a
 * transição; o predicado existe para ganhar a corrida.
 *
 * **A actividade humana é monótona.** Todas as escritas de
 * `last_human_activity_at` passam por `GREATEST`, e não é zelo: a Meta não
 * garante ordem nos *webhooks* (`E1` §5, CONFIRMADO), pelo que um *echo* antigo
 * pode chegar depois de um recente. Sem o `GREATEST`, esse *echo* fazia o
 * relógio do silêncio andar para trás e o `PreSendGuard` deixar passar um envio
 * que devia suprimir.
 */

/**
 * Toma o *lock* da conversa. **Dentro** de uma transacção, sempre.
 *
 * `pg_advisory_xact_lock` é largado no `COMMIT`; fora de uma transacção, cada
 * instrução é a sua própria transacção e o *lock* é largado na instrução
 * seguinte — o que é o mesmo que não existir. É por isso que o `ComTenant` do
 * `contrato.ts` não entrega o cliente a ninguém fora de uma transacção.
 *
 * **A chave é `(tenant_id, contact_id)` e não a conversa**, e é o que o critério
 * 2 escreve: `pg_advisory_xact_lock(hash(tenant_id, contact_id))`. Um contacto
 * pode ter conversas em canais diferentes, e a chave por contacto trava-as
 * todas juntas — o que é mais largo do que o estritamente necessário para o
 * guarda, e é exactamente o que o `onOptOut` precisa: ele pausa **todas** as
 * conversas de um contacto, e com uma chave por conversa pausava-as uma a uma
 * com janelas entre elas.
 *
 * `hashtextextended(texto, 0)` e não `hashtext`: o primeiro devolve `bigint`, que
 * é a largura que o `pg_advisory_xact_lock(bigint)` aceita; o segundo devolve
 * `int4` e obrigava à forma de dois argumentos. A semente `0` é fixa de
 * propósito — uma semente que variasse dava chaves diferentes para a mesma
 * conversa em processos diferentes, que é o mesmo que não ter *lock*.
 *
 * **O separador `':'` não é decoração.** Sem ele, `hash(a || b)` colidia para
 * pares diferentes cuja concatenação coincidisse; com UUID de largura fixa isso
 * não acontece hoje, mas a propriedade passava a depender da largura.
 */
export const SQL_TRANCAR_CONVERSA = `
  SELECT pg_advisory_xact_lock(hashtextextended($1::text || ':' || $2::text, 0))
`;

/**
 * O contacto de uma conversa, e **só** ele. Corre **antes** do *lock*.
 *
 * Existe porque a chave do *lock* é `(tenant_id, contact_id)` e quem chama tem
 * o `conversation_id` e mais nada — é o que a porta `MudarModo` do
 * `ConsentGate` dá. Alguma coisa tem de ser lida antes de trancar.
 *
 * **É uma consulta à parte e não o `SQL_CONVERSA_PARA_MODO` com o resultado
 * parcialmente ignorado**, e a razão é que a diferença entre as duas é a única
 * que importa aqui: esta pode correr antes do *lock* porque o `contact_id` de
 * uma conversa só muda numa fusão de contactos, que corre com `kamba_identity`
 * e não com este papel; a outra **não pode**, porque o modo que ela traz decide,
 * e decidir antes do *lock* é decidir fora da secção crítica. Com uma consulta
 * só, nada no código nem nos testes distinguia os dois usos — e a base falsa das
 * baterias passou a poder exigir o *lock* ao `SQL_CONVERSA_PARA_MODO` sem
 * excepções.
 *
 * O `tenant_id` está no predicado além da RLS, pela razão do `SQL_JANELA` do
 * KAM-015: repeti-lo é o que torna a consulta correcta mesmo que alguém a corra
 * sem contexto — devolve zero linhas em vez da conversa de outro.
 */
export const SQL_CONTACTO_DA_CONVERSA = `
  SELECT contact_id::text AS contact_id
    FROM platform.conversations
   WHERE tenant_id = $1 AND id = $2
`;

/**
 * O modo e a actividade humana de uma conversa. **Só com o *lock* tomado.**
 *
 * É a leitura que decide — na máquina de modos e na guarda pré-envio —, e é por
 * isso que não corre antes do `SQL_TRANCAR_CONVERSA`. Ver
 * `SQL_CONTACTO_DA_CONVERSA` para a que corre antes, e porque são duas.
 */
/**
 * A pausa desta conversa é a da passagem degradada, sem colega chamado (KAM-333, decisão
 * 2A): a passagem mais recente está `degraded` (ou `cancelled`, ver abaixo), nenhuma está `waiting`, e o contacto não
 * revogou o `marketing` («PARAR») desde que ela abriu. **Só com o *lock* tomado**, como a
 * leitura do modo: decide a célula `pausada + cliente_escreveu`. `kamba_app` lê `handoffs`
 * (revisão `0011`) e `consent_event` (`0015`).
 *
 * shortcut: a pausa por abuso não deixa rasto com instante, e uma conversa cuja última
 * passagem degradou e que depois foi pausada por abuso sai como a da degradação; revê-se
 * quando a pausa guardar o motivo.
 *
 * Uma `cancelled` conta como a `degraded` (KAM-459): o turno repetido do AGR volta com o mesmo
 * `handoff_id`, já cancelado, e pausa outra vez sem passagem nova. Sem isto o cliente que
 * escrevesse ficava preso nessa pausa.
 *
 * E a `timeout` que nunca chegou ao provedor (KAM-447): as 23 h acabaram sem ninguém a ver, e o aviso
 * disse ao cliente que podia escrever.
 */
export const SQL_PAUSA_POR_DEGRADACAO = `
  SELECT NOT EXISTS (
           SELECT 1
             FROM platform.handoffs
            WHERE tenant_id = $1 AND conversation_id = $2 AND status = 'waiting'
         )
     AND COALESCE((
           SELECT (h.status IN ('degraded', 'cancelled') OR (h.status = 'timeout' AND h.external_id IS NULL))
              AND NOT EXISTS (
                    SELECT 1
                      FROM platform.consent_event e
                      JOIN platform.conversations c
                        ON c.tenant_id = e.tenant_id AND c.contact_id = e.contact_id
                     WHERE e.tenant_id = $1
                       AND c.id = $2
                       AND e.purpose = 'marketing'
                       AND NOT e.accepted
                       AND h.opened_at <= e.registado_em
                  )
             FROM platform.handoffs h
            WHERE h.tenant_id = $1 AND h.conversation_id = $2
            ORDER BY h.opened_at DESC
            LIMIT 1
         ), false) AS sai
`;

/**
 * O cliente voltou ao assistente: as passagens degradadas desta conversa deixam de valer
 * (KAM-459). **Só com o *lock* tomado**, na transacção que a tira de `pausada`.
 *
 * Sem isto o *job* `abertura:<handoff_id>` ficava à espera, e a pausa **seguinte** abria também
 * a passagem antiga: o cliente recebia dois «humano a caminho». Só `degraded`: não tem
 * `interrupt()` no AGR, e uma `waiting` é um colega chamado (§3.32).
 */
export const SQL_CANCELAR_DEGRADADAS = `
  UPDATE platform.handoffs
     SET status = 'cancelled'
   WHERE tenant_id = $1
     AND conversation_id = $2
     AND status = 'degraded'
   RETURNING handoff_id
`;

/**
 * Outra passagem mais nova da conversa já a representa (KAM-459): a `h` não se reabre, senão o
 * cliente recebia um aviso por cada uma. Cobre a degradada que ficou com a conversa em `bot`
 * (uma pausa que não chegou a entrar), que o `SQL_CANCELAR_DEGRADADAS` não apanha. Uma mais
 * nova `cancelled` não conta: ninguém ficou chamado por ela.
 */
export const PASSAGEM_SUBSTITUIDA = `EXISTS (
           SELECT 1
             FROM platform.handoffs n
            WHERE n.tenant_id = h.tenant_id
              AND n.conversation_id = h.conversation_id
              AND n.status <> 'cancelled'
              AND (n.opened_at, n.handoff_id) > (h.opened_at, h.handoff_id)
         )`;

/**
 * O cliente já não espera pelo colega da passagem `h` (KAM-620): leu o aviso de que ninguém o podia atender já, e tocou em
 * «Continuar» com a conversa `c` em `bot`, porque a pausa não chegou a entrar.
 *
 * Só conta o toque depois do aviso **desta** passagem: o botão de um aviso antigo não desiste de um pedido novo. A chave
 * é a `chaveDaDegradacao` do HND.
 * shortcut: quem escreve em vez de tocar continua a ser passado ao colega que pediu (KAM-466), revê-se se houver queixas.
 */
export const PASSAGEM_DISPENSADA = `(c.mode = 'bot' AND EXISTS (
           SELECT 1
             FROM platform.outbound_messages a
            WHERE a.tenant_id = h.tenant_id
              AND a.conversation_id = h.conversation_id
              AND starts_with(a.idempotency_key, 'hnd:degradado:' || h.conversation_id::text || ':')
              AND a.state NOT IN ('failed', 'suppressed_by_human')
              AND a.created_at >= h.opened_at
              AND a.created_at < c.assistente_escolhido_at
         ))`;

/** A passagem ainda espera pela reabertura (KAM-459)? **Só com o *lock* tomado.** */
export const SQL_PASSAGEM_POR_REABRIR = `
  SELECT 1
    FROM platform.handoffs h
    JOIN platform.conversations c
      ON c.tenant_id = h.tenant_id AND c.id = h.conversation_id
   WHERE h.tenant_id = $1
     AND h.conversation_id = $2
     AND h.handoff_id = $3
     AND h.status = 'degraded'
     AND NOT ${PASSAGEM_SUBSTITUIDA}
     AND NOT ${PASSAGEM_DISPENSADA}
`;

/** O que o cliente escreveu desde que a passagem `$2` abriu (KAM-466), pela ordem. */
export const SQL_ESCRITO_NA_PASSAGEM = `
  SELECT m.message_id::text AS id, m.texto, m.criado_at
    FROM platform.handoffs h
    JOIN platform.agent_messages m
      ON m.tenant_id = h.tenant_id AND m.conversation_id = h.conversation_id AND m.canal = 'whatsapp'
   WHERE h.tenant_id = $1 AND h.handoff_id = $2 AND m.criado_at > h.opened_at
   ORDER BY m.criado_at LIMIT 50`;

/** O colega ainda espera por esta passagem, e é a mais nova da conversa (KAM-466)? **Só com o *lock* tomado.** */
export const SQL_PASSAGEM_A_ESPERA = `
  SELECT 1
    FROM platform.handoffs h
   WHERE h.tenant_id = $1
     AND h.conversation_id = $2
     AND h.handoff_id = $3
     AND h.status = 'waiting'
     AND NOT ${PASSAGEM_SUBSTITUIDA}
`;

/**
 * A pausa não veio de um «PARAR» (KAM-343, decisão 10, *proposta*): nenhuma revogação de
 * `marketing` do contacto desde que a última passagem da conversa abriu. Pelo `registado_em`,
 * o nosso relógio, como o `opened_at`. Sem passagem nenhuma, qualquer revogação conta.
 */
export const SQL_PAUSA_SEM_PARAR = `
  SELECT NOT EXISTS (
           SELECT 1
             FROM platform.consent_event e
             JOIN platform.conversations c
               ON c.tenant_id = e.tenant_id AND c.contact_id = e.contact_id
            WHERE e.tenant_id = $1
              AND c.id = $2
              AND e.purpose = 'marketing'
              AND NOT e.accepted
              AND e.registado_em >= COALESCE((
                    SELECT max(h.opened_at) FROM platform.handoffs h
                     WHERE h.tenant_id = $1 AND h.conversation_id = $2
                  ), '-infinity'::timestamptz)
         ) AS sai
`;

/**
 * O cliente desta conversa disse «PARAR» desde `$3` (o início do turno): há revogação
 * `marketing` registada depois dele (KAM-333, decisão 3A). Só dá o motivo da supressão;
 * a decisão de suprimir é do modo. `kamba_app` lê `consent_event` (revisão `0015`).
 */
export const SQL_PAROU_DURANTE_O_TURNO = `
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

export const SQL_CONVERSA_PARA_MODO = `
  SELECT mode, last_human_activity_at
    FROM platform.conversations
   WHERE tenant_id = $1 AND id = $2
`;

/**
 * As conversas de um contacto, para o `onOptOut`. Como `kamba_app`, com contexto.
 *
 * Um contacto pode ter conversa em mais de um canal do mesmo tenant (a
 * `conversations_tenant_contact_channel_uq` da `0009` permite uma por canal), e
 * o «PARAR» é do **contacto** e não de um canal: o critério 7 diz
 * `onOptOut(contact)`.
 *
 * `ORDER BY channel_id` para a ordem ser determinística — é o que faz duas
 * execuções do `onOptOut` emitirem os eventos pela mesma ordem, e é o que a
 * bateria compara.
 */
export const SQL_CONVERSAS_DO_CONTACTO = `
  SELECT id::text AS id, mode, last_human_activity_at
    FROM platform.conversations
   WHERE tenant_id = $1 AND contact_id = $2
   ORDER BY channel_id
`;

/**
 * Muda o modo, e **devolve o modo que substituiu**. Precisa do *lock* tomado.
 *
 * O `$4` é a lista dos modos de onde se pode sair para o `$3`, e vem do
 * `origensDe` do `transicoes.ts`. O `UPDATE` que não casa linha nenhuma é a
 * corrida perdida: outro processo já transitou, e **não se emite evento** — é a
 * mesma leitura do «zero linhas» que o `SQL_AVANCAR_ESTADO` do KAM-015 fixou, e
 * pela mesma razão. Emitir a partir de uma leitura prévia publicava duas
 * mudanças para uma transição.
 *
 * O `modo_antes` sai daqui e não de uma leitura anterior, exactamente como o
 * `estado_antes` do KAM-015: com dois gatilhos concorrentes, os dois leram
 * `humano` e só um transitou, e é o `modo_antes` que diz qual. A forma é a
 * mesma — `FROM (SELECT ... FOR UPDATE) AS antes` —, porque um
 * `RETURNING c.mode` devolve o valor **novo** e não o que se substituiu, e
 * porque o `FOR UPDATE` é o que torna o par «verificar o predicado, escrever»
 * atómico mesmo para quem corra esta consulta sem o *lock* da conversa.
 *
 * **O `$5` é a actividade humana e pode ser `NULL`.** O `GREATEST` do
 * PostgreSQL **ignora** os nulos e devolve o maior dos restantes (ao contrário
 * do SQL padrão), pelo que um gatilho que não seja actividade humana passa
 * `NULL` e a coluna fica como estava. Um `CASE WHEN $5 IS NULL` fazia o mesmo
 * com mais texto; um `SET last_human_activity_at = $5` apagava a actividade
 * humana de uma conversa a cada `handoff_pedido`, que é o contrário do que a
 * coluna existe para guardar.
 *
 * **O `$1` aparece duas vezes**, como no `SQL_AVANCAR_ESTADO` do KAM-015: na
 * subconsulta e no predicado de fora. A consequência é que esta constante não
 * se consegue correr pela `ConsultaDoTypeScript` da suite Python — ela recusa
 * marcadores repetidos —, e não é perda: quem a exercita contra a base é
 * `tests_bd/modos.bd.test.ts`, em TypeScript e com o `pg`, que tem `$n` de
 * verdade.
 */
export const SQL_MUDAR_MODO = `
  UPDATE platform.conversations AS c
     SET mode                   = $3,
         last_human_activity_at = GREATEST(c.last_human_activity_at, $5)
    FROM (
      SELECT id, mode
        FROM platform.conversations
       WHERE tenant_id = $1 AND id = $2
         FOR UPDATE
    ) AS antes
   WHERE c.tenant_id = $1
     AND c.id = antes.id
     AND antes.mode = ANY($4::text[])
  RETURNING antes.mode AS modo_antes, c.mode AS modo_depois
`;

/**
 * Só a actividade humana, sem tocar no modo. Precisa do *lock* tomado.
 *
 * É o caso `sem_efeito` de um gatilho que **é** actividade humana: o dono a
 * responder numa conversa que já está em `dono`, ou um agente a escrever numa
 * que já está em `humano`. Não há transição, e há mesmo assim uma escrita — e é
 * esta que adia o silêncio do dono e que o `PreSendGuard` compara com o início
 * do turno.
 *
 * Sem esta consulta, o segundo *echo* de uma conversa já em `dono` não
 * actualizava nada e o `silencio_dono_min` contava-se do **primeiro** *echo*: o
 * bot retomava a palavra a meio de uma conversa que o dono estava a fazer, trinta
 * minutos depois de a ter começado. Era o defeito que o critério 1 do KAM-018
 * quer dizer com «sem actividade do dono».
 */
export const SQL_REGISTAR_ACTIVIDADE_HUMANA = `
  UPDATE platform.conversations
     SET last_human_activity_at = GREATEST(last_human_activity_at, $3)
   WHERE tenant_id = $1 AND id = $2
  RETURNING mode
`;

/**
 * Pausa as conversas que ficaram 24 h em atendimento humano sem humano nenhum.
 *
 * É o *job* idempotente do critério 7, e a idempotência é do **predicado** e não
 * de uma chave: depois da primeira passagem as linhas já estão em `pausada` e o
 * `mode = ANY($3)` deixa de casar. Correr o *job* duas vezes seguidas pausa N e
 * depois 0, e não há coluna de controlo a manter — ver a nota da revisão `0016`.
 *
 * **O relógio das 24 h não é só o `last_human_activity_at`.** Uma conversa que
 * passou a `humano` e onde **nunca** houve resposta humana tem a coluna a
 * `NULL`, e é precisamente o caso que o critério descreve («24 h sem humano após
 * handoff»). O instante a partir do qual se conta é então o do *handoff*, que
 * vive em `platform.handoffs.opened_at` (KAM-019, revisão `0011`) — tabela em que
 * `kamba_app` tem `SELECT` desde essa revisão. O `max` é porque uma conversa pode
 * ter tido mais do que um *handoff*: conta-se do mais recente.
 *
 * **E se os dois forem `NULL`, a conversa não é pausada**, o que a deixa em
 * `humano` indefinidamente. É deliberado e é o lado seguro: ficar em `humano`
 * significa que o bot continua calado, e o invariante da §10.2 é «o bot nunca
 * interrompe uma conversa em modo dono/humano». Uma conversa em `humano` sem
 * actividade humana **e** sem *handoff* só pode vir de uma escrita que não passou
 * por esta máquina; pausá-la por omissão era deixar o assistente retomar uma
 * conversa cuja história não conhecemos.
 *
 * **Sem *lock*, e isso é uma escolha escrita.** O *job* não toma o
 * `pg_advisory_xact_lock` da conversa, porque não precisa: antes dele o modo é
 * `humano` e depois é `pausada`, e o `PreSendGuard` suprime o envio do bot nos
 * dois. Qualquer intercalação com o guarda dá o mesmo desfecho — 0 mensagens —, e
 * um *lock* por linha num `UPDATE` em lote obrigava a um ciclo de N transacções
 * para não ganhar propriedade nenhuma.
 */
export const SQL_PAUSAR_POR_INACTIVIDADE = `
  UPDATE platform.conversations AS c
     SET mode = $4
   WHERE c.tenant_id = $1
     AND c.mode = ANY($3::text[])
     AND GREATEST(
           c.last_human_activity_at,
           (SELECT max(h.opened_at) FROM platform.handoffs AS h
             WHERE h.tenant_id = c.tenant_id AND h.conversation_id = c.id)
         ) < $2
  RETURNING c.id::text AS id, c.contact_id::text AS contact_id
`;

/**
 * O prazo da pausa (KAM-353, D1, *proposta* atrás da flag): devolve a `bot` as conversas
 * `pausada` cujo cliente não escreve desde antes de `$2`. Idempotente pelo predicado, como o
 * `SQL_PAUSAR_POR_INACTIVIDADE`: a linha sai da consulta quando deixa de estar em `$3`.
 *
 * **Ficam pausadas** (o lado seguro, como no `SQL_PAUSA_SEM_PARAR`):
 * - a do «PARAR»: o cliente revogou o `marketing` desde a última passagem da conversa (ou
 *   desde sempre, sem passagem). É *opt-out* do titular, e só o «Continuar» dele a reactiva
 *   (decisão 10);
 * - a que tem uma passagem `waiting`: um colega pode estar a caminho;
 * - a sem `last_inbound_at`: sem relógio, não se adivinha.
 *
 * shortcut: a pausa do PARAR reconhece-se pela revogação desde a última passagem, como no
 * `SQL_PAUSA_SEM_PARAR`; quem fez PARAR, «Continuar» e depois foi pausado por abuso ou
 * degradação sem passagem pelo meio fica sem prazo (o «Continuar» não regista aceitação de
 * `marketing`), e sai só pelo «Continuar». Revê-se com a decisão D1 do KAM-353, se o fundador
 * a ligar: o modo precisa de guardar porque pausou.
 *
 * `$3` é a origem (`pausada`) e `$4` o destino (`bot`), passados por quem chama, como no
 * `SQL_PAUSAR_POR_INACTIVIDADE`: o SQL não escreve modo nenhum à mão.
 */
export const SQL_REACTIVAR_PAUSAS_VENCIDAS = `
  UPDATE platform.conversations AS c
     SET mode = $4
   WHERE c.tenant_id = $1
     AND c.mode = ANY($3::text[])
     AND c.last_inbound_at < $2
     AND NOT EXISTS (
           SELECT 1 FROM platform.handoffs AS h
            WHERE h.tenant_id = c.tenant_id AND h.conversation_id = c.id AND h.status = 'waiting'
         )
     AND NOT EXISTS (
           SELECT 1 FROM platform.consent_event AS e
            WHERE e.tenant_id = c.tenant_id
              AND e.contact_id = c.contact_id
              AND e.purpose = 'marketing'
              AND NOT e.accepted
              AND e.registado_em >= COALESCE((
                    SELECT max(h.opened_at) FROM platform.handoffs AS h
                     WHERE h.tenant_id = c.tenant_id AND h.conversation_id = c.id
                  ), '-infinity'::timestamptz)
         )
  RETURNING c.id::text AS id, c.contact_id::text AS contact_id
`;

/**
 * Registra um envio do bot que o guarda descartou. Como `kamba_app`, com
 * contexto.
 *
 * `state = 'suppressed_by_human'` é o sexto valor de `outbound_messages.state`,
 * que nasceu na revisão `0010` (KAM-015) por antecipação deste ticket — o *gate*
 * 3b lê o AST de cada revisão isoladamente, e alargar o domínio aqui deixava a
 * `0010` vermelha por lhe faltar um valor.
 *
 * **A linha é escrita pelo guarda e não pelo adapter**, e a razão é a ordem dos
 * sete passos do `outbound/adapter.ts`: o guarda é o passo 3 e o
 * `SQL_ENFILEIRAR` é o passo 4. Quando o guarda recusa, o adapter devolve
 * `GUARD_REFUSED` e **nunca** enfileira — não há linha para marcar. Quem tem de
 * a escrever é quem sabe que suprimiu.
 *
 * `ON CONFLICT (tenant_id, idempotency_key) DO NOTHING RETURNING id`, com a
 * mesma chave do `SQL_ENFILEIRAR` e por duas razões: a repetição do mesmo envio
 * suprimido deixa **uma** linha (o `RETURNING` vazio é o sinal de «já passou»),
 * e um envio que já tinha sido enfileirado antes de o guarda recusar não é
 * reescrito como suprimido — o que aconteceu continua escrito.
 *
 * O `kind` vem de quem chama e **não se lê o template para o confirmar**: um
 * corpo de template é registado como `utility`, que é o que o `categoriaDe` do
 * KAM-015 devolve quando não encontra a linha do template. Ir à base buscar a
 * categoria exacta de uma mensagem que **não** vai sair era uma leitura para
 * nada, e a categoria que a Meta cobraria por uma mensagem que nunca enviou não
 * é um facto. O `template_name` acompanha-o, porque a
 * `outbound_messages_template_ck` exige o par.
 */
export const SQL_SUPRIMIR_ENVIO = `
  INSERT INTO platform.outbound_messages
         (tenant_id, channel_id, contact_id, conversation_id,
          idempotency_key, kind, template_name, state)
  VALUES ($1, $2, $3, $4, $5, $6, $7, 'suppressed_by_human')
      ON CONFLICT (tenant_id, idempotency_key) DO NOTHING
   RETURNING id::text AS id
`;

/**
 * `SELECT platform.evt_emitir(...)` para `conversation.mode_changed`.
 *
 * Precisa de contexto de tenant e do papel `kamba_app`, e corre **dentro** da
 * transacção da transição: o `evt_emitir` escreve no `events_outbox` do KAM-005,
 * pelo que o evento e a mudança de modo confirmam juntos ou não confirmam
 * nenhum. É a propriedade que o `chr/eventos.ts` **não** tem para o
 * `contact.merged` — lá a fusão corre com `kamba_identity` e a emissão fora da
 * transacção dela, e a janela está declarada em `docs/chr.md` §5. Aqui não há
 * janela, porque quem escreve o modo e quem emite são o mesmo papel.
 *
 * `SECURITY INVOKER` (a omissão do `evt_emitir`): a função corre com os
 * privilégios e o contexto de quem a chama, pelo que o `WITH CHECK` da política
 * `tenant_iso` continua a valer sobre o `INSERT` no outbox.
 *
 * Os marcadores são `$n` contíguos a partir de 1, para a `ConsultaDoTypeScript`
 * os poder reordenar.
 */
export const SQL_EMITIR_MODE_CHANGED = `
  SELECT platform.evt_emitir(
    $1, $2::smallint, $3::uuid, $4, $5, $6::jsonb
  ) AS event_id
`;

/**
 * Os tenants por onde passa a volta das 24 h (KAM-327): os `ativo`, por ordem.
 *
 * **Sem `tenant_id` e sem contexto**: corre como `kamba_batch`, que lê
 * `platform.tenants`; o `kamba_app` não a lê. Cada tenant da lista corre depois
 * no `comTenant` da máquina, como `kamba_app`.
 */
/**
 * As passagens por concluir que a volta do lote fecha (KAM-343, critérios 5 e 6), de um tenant:
 *
 * - `expira`: por concluir há mais do que o prazo (`$2`), numa conversa que a volta das 24 h
 *   já pôs em `pausada`. O cliente recebe as alternativas;
 * - `orfa`: em `waiting` há mais de 15 min (`$3`, decisão 4A) numa conversa em `bot` — a
 *   abertura que falhou sem *job*, ou o `transitar` que falhou. O AGR recusa turnos enquanto
 *   ela existir; fecha-se, e o Vendedor volta a responder;
 * - o «PARAR» (KAM-343, achado 1 da revisão da fase 4a): por concluir numa conversa `pausada`
 *   cujo contacto revogou o `marketing` depois de a passagem abrir. Fecha-se sem prazo e sai
 *   como `orfa`, **sem as alternativas**: quem pediu para parar não recebe mais nada. Pelo
 *   `registado_em` (o nosso relógio, como o `opened_at`) e não pelo `ocorrido_em` da Meta.
 *
 * **Pela passagem e não pela conversa**: uma volta que falhe a meio não perde nada, porque a
 * passagem continua por concluir e a volta seguinte volta a encontrá-la.
 */
/**
 * O prazo de uma passagem por concluir numa conversa pausada (KAM-343, critério 5): 23 h,
 * pela decisão A do fundador de 2026-12-13, com a janela da Meta ainda aberta. O mesmo que
 * o `SEM_HUMANO_MS`, de que a conversa pausada depende.
 */
export const PRAZO_DA_PASSAGEM_MS = 23 * 3_600_000;
/** O prazo de uma passagem órfã: decisão 4A do fundador de 2026-12-13. */
export const PRAZO_DA_ORFA_MS = 15 * 60_000;
/** Quantas passagens por tenant numa volta. *Proposta*: a seguinte apanha o resto. */
export const TECTO_DAS_PASSAGENS = 100;

export const SQL_PASSAGENS_A_EXPIRAR = `
  SELECT h.handoff_id, (c.mode = 'bot' OR p.parou) AS orfa
    FROM platform.handoffs h
    JOIN platform.conversations c
      ON c.tenant_id = h.tenant_id AND c.id = h.conversation_id
   CROSS JOIN LATERAL (
         SELECT EXISTS (
                  SELECT 1
                    FROM platform.consent_event e
                   WHERE e.tenant_id = h.tenant_id
                     AND e.contact_id = c.contact_id
                     AND e.purpose = 'marketing'
                     AND NOT e.accepted
                     AND e.registado_em >= h.opened_at
                ) AS parou
       ) p
   WHERE h.tenant_id = $1
     AND (   (h.status IN ('waiting', 'degraded') AND c.mode = 'pausada' AND (h.opened_at < $2 OR p.parou))
          OR (h.status = 'waiting' AND c.mode = 'bot' AND h.opened_at < $3))
   ORDER BY h.opened_at
   LIMIT $4
`;

/**
 * As conversas em `humano` sem passagem nenhuma e sem actividade humana (KAM-343, decisão 6A
 * do fundador de 2026-12-14), de um tenant. O `SQL_PAUSAR_POR_INACTIVIDADE` deixa-as em
 * `humano` para sempre (os dois relógios a `NULL`), e ninguém as vê: o espelho no Chatwoot
 * precisa da passagem. A volta do lote devolve-as a `bot`, com um aviso ao cliente.
 *
 * O relógio é a última mensagem do cliente (`$2`, o `PRAZO_DA_PASSAGEM_MS`): 23 h depois dela
 * a janela da Meta ainda está aberta para o aviso. `$3` é o tecto por volta.
 */
export const SQL_HUMANO_SEM_PASSAGEM = `
  SELECT c.id::text AS conversation_id
    FROM platform.conversations c
   WHERE c.tenant_id = $1
     AND c.mode = 'humano'
     AND c.last_human_activity_at IS NULL
     AND c.last_inbound_at < $2
     AND NOT EXISTS (
           SELECT 1 FROM platform.handoffs h
            WHERE h.tenant_id = c.tenant_id AND h.conversation_id = c.id
         )
   ORDER BY c.last_inbound_at
   LIMIT $3
`;

/**
 * Os avisos guardados que ficaram parados (KAM-475), de um tenant: os de uma conversa que já está
 * com o assistente, e os que um colega ainda não recebeu em nota. A volta normal é pelo
 * `conversation.mode_changed` e pelo `notice_held` do próprio aviso; esta apanha a passagem que fecha
 * com a conversa já em `bot`, e a nota que esgotou a escada com o Chatwoot em baixo. Volta a emitir
 * o `conversation.notice_held`, e o `mudado_at` espaça as repetições. O contacto é o da conversa, que
 * numa fusão muda. `$2` é o instante do prazo (`PRAZO_DO_AVISO_PARADO_MS`), `$3` o tecto, e `$4` o
 * instante antes do qual se desiste (`PRAZO_DE_DESISTIR_MS`): o painel continua a mostrá-lo.
 * Os que têm hora de sair (`sai_apos`, KAM-477) só acordam depois dela, e só a mensagem ao cliente
 * espera: a nota ao colega, não.
 */
export const SQL_AVISOS_PARADOS = `
  WITH paradas AS (
    SELECT DISTINCT h.conversation_id, c.contact_id
      FROM platform.held_notices h
      JOIN platform.conversations c
        ON c.tenant_id = h.tenant_id AND c.id = h.conversation_id
      LEFT JOIN LATERAL (
             SELECT true AS a_espera FROM platform.handoffs p
              WHERE p.tenant_id = h.tenant_id AND p.conversation_id = h.conversation_id
                AND p.status = 'waiting' LIMIT 1) p ON true
     WHERE h.tenant_id = $1 AND h.destinatario = 'cliente' AND h.estado = 'guardado'
       AND h.mudado_at < $2 AND h.criado_at > $4
       AND CASE WHEN c.mode = 'humano' OR (c.mode = 'bot' AND p.a_espera) THEN h.nota_at IS NULL
                ELSE c.mode = 'bot' AND (h.sai_apos IS NULL OR h.sai_apos <= now()) END
     LIMIT $3
  ), mexidas AS (
    UPDATE platform.held_notices h SET mudado_at = now()
      FROM paradas p
     WHERE h.tenant_id = $1 AND h.conversation_id = p.conversation_id
       AND h.destinatario = 'cliente' AND h.estado = 'guardado'
  )
  SELECT p.conversation_id::text,
         platform.evt_emitir('conversation.notice_held', 1::smallint, $1::uuid, 'conversation',
           p.conversation_id::text,
           jsonb_build_object('thread_id', $1::text || ':' || p.contact_id::text,
                              'conversation_id', p.conversation_id::text,
                              'contact_id', p.contact_id::text))
    FROM paradas p
`;

export const SQL_TENANTS_DA_INACTIVIDADE = `
  SELECT id::text AS tenant_id
    FROM platform.tenants
   WHERE estado IN ('ativo', 'onboarding')
   ORDER BY id
`;

/**
 * A conversa de uma passagem resolvida (KAM-329): pela passagem **e** pela
 * conversa do provedor que o *callback* trouxe, e só se for a passagem mais
 * recente da conversa. Com contexto de tenant, como
 * `kamba_app` (a `0011` dá-lhe `SELECT` em `handoffs`).
 */
export const SQL_CONVERSA_DA_PASSAGEM = `
  SELECT h.conversation_id::text AS conversation_id
    FROM platform.handoffs h
   WHERE h.tenant_id = $1
     AND h.handoff_id = $2
     AND h.external_id = $3
     AND NOT EXISTS (
           SELECT 1
             FROM platform.handoffs n
            WHERE n.tenant_id = h.tenant_id
              AND n.conversation_id = h.conversation_id
              AND n.opened_at > h.opened_at
         )
`;
