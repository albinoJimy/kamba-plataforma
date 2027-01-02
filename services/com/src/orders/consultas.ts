/**
 * As cadeias SQL do módulo `orders`, confrontadas contra PostgreSQL pelo gate 8.
 *
 * Não são uma cópia de nada: a suite `db/tests_encomendas/` lê estas constantes
 * **deste ficheiro** e corre-as contra a base, como o `db/tests_produtos/` e o
 * `db/tests_servicos/` fazem com as dos seus módulos. A razão está escrita no
 * `db/tests_produtos/consultas.py`: uma cópia prova que a cópia funciona, e a
 * revisão adversarial do KAM-009 descobriu SQL de biblioteca que nunca corria
 * contra base nenhuma.
 *
 * ## O `$1` é o `tenant_id` e não o `id`, e o §6.2 escreve o contrário
 *
 * O §6.2 dá o CAS como `UPDATE … WHERE id=$1 AND version=$2 AND estado=$de`. Aqui
 * é `WHERE tenant_id = $1 AND id = $2 AND version = $3 AND estado = $4`, e a
 * diferença é a numeração e não o predicado: as três colunas que o §6.2 compara
 * estão todas lá, e o que entra à frente é o filtro de tenant que o repo-base do
 * KAM-042 **exige** imediatamente depois do primeiro `WHERE` — sem ele a
 * consulta não chega à base (`com_repo_filtro_em_falta_total`). A alternativa era
 * reescrever o CAS como CTE para satisfazer um verificador, que é deixar a
 * ferramenta decidir a forma do SQL.
 *
 * O filtro de tenant é **redundante com a RLS** e está lá de propósito: a RLS é
 * a segunda barreira (§5.5), e o RR-01 de `seguranca/riscos_residuais.md` diz
 * que ela «protege de um `WHERE` esquecido, não de código que escolha o tenant
 * errado».
 *
 * ## O CAS **não** usa `FOR UPDATE`, e isso é a escolha
 *
 * O `produtos` lê com `FOR UPDATE` antes de escrever, porque a idempotência dele
 * é uma comparação do «antes» com o pedido. Aqui a prova é outra: o §6.2 manda
 * «falha de CAS ⇒ reler e reavaliar (nunca forçar)», e é o `UPDATE … WHERE
 * version = $3` que faz disso uma propriedade — vinte transacções concorrentes
 * sobre a mesma versão escrevem uma linha e dezanove escrevem zero, sem nenhuma
 * esperar pela outra. Com `FOR UPDATE` as dezanove **esperavam**, liam a versão
 * nova e tinham de reavaliar de qualquer forma, com a serialização a custar
 * dezanove trancas. Medido no gate 8 (`test_concorrencia`).
 */

/**
 * De quem é a encomenda **agora** (KAM-482).
 *
 * Quando duas fichas do mesmo cliente se fundem (KAM-008), a `orders_mirror.contact_id` fica com o
 * contacto antigo, de propósito. Quem mostra a encomenda ou decide se ela é do cliente que escreve
 * segue o `merged_into`. `o` é o nome ou o alias da `orders_mirror` na consulta de fora.
 *
 * shortcut: até quatro fusões seguidas, e não a cadeia toda como na `0071`, porque o repo-base recusa
 * o `UNION` de uma consulta recursiva; revê-se se uma pessoa passar a juntar mais de cinco fichas.
 */
export const contactoVigente = (o: string): string => `(
    SELECT COALESCE(k4.merged_into, k3.merged_into, k2.merged_into, k1.merged_into, k1.contact_id)
      FROM platform.contacts k1
      LEFT JOIN platform.contacts k2 ON k2.tenant_id = k1.tenant_id AND k2.contact_id = k1.merged_into
      LEFT JOIN platform.contacts k3 ON k3.tenant_id = k2.tenant_id AND k3.contact_id = k2.merged_into
      LEFT JOIN platform.contacts k4 ON k4.tenant_id = k3.tenant_id AND k4.contact_id = k3.merged_into
     WHERE k1.tenant_id = ${o}.tenant_id AND k1.contact_id = ${o}.contact_id)`;

/**
 * Lê a encomenda para decidir a transição. **Sem tranca**, pela nota acima.
 *
 * O `deleted_at IS NULL` está no predicado e não na aplicação: uma encomenda
 * sob *soft delete* (§5.6) não transita, e deixar isso ao chamador era deixá-lo
 * esquecer-se.
 */
export const SQL_LER = `
  SELECT id, numero_publico, estado, version, total_minor, currency,
         contact_id, origem, entrega_modo, expira_at, paga_at, paga_via,
         entregue_at, entrega_confirmada_por, confirmacao_dono, confirmacao_dono_ate, confirmacao_dono_at, lines_snapshot,
         entrega_zona_id, entrega_zona_nome, entrega_minor,
         levantamento_ponto_id, levantamento_ponto_nome, meio_pagamento, criado_at,
         prazo_reserva_min
    FROM platform.orders_mirror
   WHERE tenant_id = $1 AND id = $2 AND deleted_at IS NULL
`;

/**
 * Tranca a encomenda antes das reservas dela, na ordem do cancelamento (KAM-399): quem começa pelas
 * reservas e só depois muda a encomenda cruza-se com ele, e a base mata um dos dois.
 */
export const SQL_TRANCAR_ENCOMENDA = `
  SELECT id FROM platform.orders_mirror WHERE tenant_id = $1 AND id = $2 FOR UPDATE
`;

/**
 * A base só deixa passar as transições da entrega com a bandeira posta na transacção (`0030`). Quem
 * a liga é o `transition`, depois de a confrontar com as do processo.
 */
export const SQL_LIGAR_ENTREGA = `SELECT set_config('app.com_delivery_enabled', 'on', true)`;

/**
 * O CAS do §6.2: muda o estado **se** a versão e o estado de partida baterem.
 *
 * `RETURNING *` no §6.2; aqui devolve as colunas que o chamador precisa de ler,
 * que é o mesmo conjunto do `SQL_LER` — um `*` obrigava quem lê a conhecer a
 * ordem das colunas da tabela, e a revisão `0030` acrescenta-lhe colunas.
 *
 * Os campos derivados do estado entram todos na mesma instrução, e não num
 * `UPDATE` a seguir: `paga_at`/`paga_via` para `paga`,
 * `entrega_confirmada_por` para `entregue`, `expira_at` para quem o fixa. Um
 * segundo `UPDATE` seria uma segunda transição do ponto de vista do *trigger* —
 * e o `BEFORE UPDATE` exige que a `version` suba de um em cada mudança de
 * estado, pelo que o segundo passava sem mudar estado e deixava a linha do
 * registo a descrever metade do que aconteceu.
 *
 * **Cada `$n` aparece uma só vez**, e não é estilo: o `ConsultaDoTypeScript` que
 * a suite do gate 8 usa para correr esta cadeia recusa um marcador repetido —
 * não há equivalente posicional para o mesmo argumento usado duas vezes no
 * `pg8000`. Por isso os derivados não são `CASE WHEN $5 = 'paga' THEN …`: quem
 * decide o que cada estado escreve é o `transition.ts`, que passa `null` nas
 * colunas que não mexe, e o `COALESCE` preserva o que lá estava. O que impede
 * um chamador distraído de levar a encomenda a `paga` sem via é o
 * `orders_mirror_paga_exige_via_ck`, na coluna, e não a forma desta cadeia.
 *
 * **O `entregue_at` não está aqui, e não é esquecimento** (KAM-204): escreve-o o
 * *trigger* `order_entrega_presa` da revisão `0071`, com o `now()` da
 * transacção, em cada entrada em `entregue` — e no fim de uma disputa repõe o
 * da entrega que houve. O `kamba_app` deixou de ter `UPDATE` na coluna, pelo
 * que uma cadeia que a nomeasse levantava `42501`. O `entrega_confirmada_por`
 * fica, mas é o `transition` que o tira do `ctx` (`PAPEL_POR_ACTOR`), e o
 * `order_entrega_exige_papel` confirma-o no `COMMIT` contra o actor do registo.
 */
export const SQL_TRANSITAR = `
  UPDATE platform.orders_mirror
     SET estado = $5,
         version = version + 1,
         atualizado_at = now(),
         paga_at = COALESCE($6::timestamptz, paga_at),
         paga_via = COALESCE($7, paga_via),
         entrega_confirmada_por = COALESCE($8, entrega_confirmada_por),
         expira_at = COALESCE($9::timestamptz, expira_at)
   WHERE tenant_id = $1 AND id = $2 AND version = $3 AND estado = $4
     AND deleted_at IS NULL
  RETURNING id, numero_publico, estado, version, total_minor, currency,
            expira_at, paga_via, entrega_confirmada_por
`;

/**
 * ## Os três `INSERT` **não** estão aqui, e a razão é o repo-base
 *
 * A linha de `order_state_log`, o espelho novo e a divergência aberta entram por
 * `repo.inserirNoTenant`, que **constrói** o `INSERT` com a coluna do filtro —
 * «não há como o esquecer», diz o `repo-base/index.ts`, e é a barreira que o
 * KAM-042 desenhou: um `INSERT` escrito à mão aceita o `tenant_id` de quem o
 * escreve, e o `noTenant` recusa-o por não ter `WHERE` nenhum.
 *
 * O `numero_publico` não aparece em insersão nenhuma por uma segunda razão da
 * mesma família: é `DEFAULT platform.order_numero_publico()` na coluna
 * (revisão `0030`), pelo que **todo** o caminho de inserção recebe um número
 * válido — incluindo o repo-base, que não aceita expressões em `valores`.
 */

/**
 * O grafo, lido da base. **A base é a fonte**, não uma lista em TypeScript.
 *
 * Não tem filtro de tenant porque a tabela não tem `tenant_id`: as transições
 * válidas de um sistema não são configuração de tenant. Por isso **não** entra
 * pelo repo-base — entra pela porta estreita das chamadas de função, como o
 * `evt_emitir`.
 */
export const SQL_GRAFO = `
  SELECT de, para, flag
    FROM platform.order_state_graph
   ORDER BY de, para
`;

/**
 * Fecha uma divergência. A métrica é «abertas > 5 min = 0», logo o que conta é
 * esta passagem.
 */
export const SQL_FECHAR_DIVERGENCIA = `
  UPDATE platform.order_reconciliation_issues
     SET estado = 'resolvida', resolvida_at = now()
   WHERE tenant_id = $1 AND id = $2 AND estado = 'aberta'
  RETURNING id
`;

/**
 * As divergências abertas de um tenant, as mais antigas primeiro.
 *
 * É a consulta da métrica do bloco, e o índice
 * `order_reconciliation_issues_abertas_idx` existe para ela.
 */
export const SQL_DIVERGENCIAS_ABERTAS = `
  SELECT id, order_id, tipo, detalhe, aberta_at
    FROM platform.order_reconciliation_issues
   WHERE tenant_id = $1 AND estado = 'aberta'
   ORDER BY aberta_at
`;

/**
 * Emite um evento pelo outbox. O envelope **constrói-se em SQL**.
 *
 * `platform.evt_emitir`, como em todos os produtores deste repositório: não há
 * construtor de envelope em TypeScript, de propósito, para não haver duas
 * fontes para a mesma forma (KAM-005, ADR-009). A emissão corre **na transacção
 * de quem chama** — a transição e o evento entram ou não entram juntos, que é o
 * que faz do outbox um outbox.
 *
 * É a mesma cadeia que o `produtos/consultas.ts` e o `servicos/consultas.ts`
 * usam, com os mesmos oito argumentos e os mesmos *casts*.
 */
export const SQL_EMITIR = `
  SELECT platform.evt_emitir(
    $1, $2::smallint, $3::uuid, $4, $5, $6::jsonb, $7, $8::text[]
  ) AS event_id
`;

// ------------------------------------------------ KAM-050: as excepções

/**
 * Marca a excepção da encomenda (KAM-050, regras 2, 3 e 4 do `03` §6.6).
 *
 * **Não é uma transição**: o estado não muda, a `version` não sobe e o
 * `order_transicao_valida` não tem nada a dizer — ele só olha para o estado e
 * para o `lines_snapshot`. É por isso que não leva CAS: duas marcações
 * concorrentes não se contradizem, e a de transição que a acompanha (regra 2)
 * já correu o seu.
 *
 * **A primeira excepção fica**, pelo `COALESCE`. A coluna guarda uma e não uma
 * lista, e uma segunda excepção sobre a mesma encomenda (um duplicado depois de
 * um pagamento tardio sem stock) não pode apagar a primeira, que pode estar por
 * resolver. Cada uma tem o seu `order.exception`, e é o *outbox* que guarda a
 * história.
 */
export const SQL_MARCAR_EXCEPCAO = `
  UPDATE platform.orders_mirror
     SET excepcao = COALESCE(excepcao, $3),
         atualizado_at = now()
   WHERE tenant_id = $1 AND id = $2 AND deleted_at IS NULL
  RETURNING id, excepcao
`;

/**
 * A linha de auditoria do reembolso registado (KAM-050, critério 5).
 *
 * A mesma porta do `produtos/consultas.ts` (`platform.audit_append`, revisão
 * `0006`), com o *hash* calculado na base pela razão escrita no
 * `produtos/auditoria.ts`: a coluna exige 32 bytes, e o `sha256` da base é a
 * mesma função que o verificador usa. A acção é `order.refund_record`, que a
 * revisão `0046` acrescenta ao domínio fechado do `audit_log_action`.
 */
export const SQL_AUDITAR_REEMBOLSO = `
  SELECT platform.audit_append(
    $1::uuid, $2, $3, $4, $5, $6, $7, sha256($8::bytea)
  )
`;

/**
 * As três instruções que tornam a re-reserva do pagamento tardio **tentável**
 * (KAM-050, regras 1 e 2).
 *
 * O `reserveStock` do KAM-045 é tudo-ou-nada **pela transacção de quem chama**:
 * uma linha sem stock devolve `OUT_OF_STOCK` e conta com o `ROLLBACK` para
 * desfazer as que já passaram. Aqui não há `ROLLBACK`: sem stock, a regra 2 manda
 * **continuar** — `expirada -> paga` com a excepção —, e a transacção é a do
 * consumo, que ainda tem de confirmar o recibo do evento. O *savepoint* é o
 * `ROLLBACK` da re-reserva sozinha. O nome é fixo porque não há aninhamento: a
 * re-reserva corre uma vez por evento.
 */
export const SQL_ABRIR_RERESERVA = `SAVEPOINT com_rereserva`;
export const SQL_DESFAZER_RERESERVA = `ROLLBACK TO SAVEPOINT com_rereserva`;
export const SQL_FECHAR_RERESERVA = `RELEASE SAVEPOINT com_rereserva`;

// ------------------------------------------- KAM-046: o recibo de intenção

/*
 * As oito cadeias abaixo são a *saga* de `createOrder` do §6.3 e o fluxo de
 * confirmação do dono do critério 7. O `INSERT` do recibo **não** está aqui,
 * pela razão de sempre: entra por `repo.inserirNoTenant`, com o
 * `ON CONFLICT (tenant_id, intent_key) DO NOTHING RETURNING` no `sufixo` — e é
 * esse `ON CONFLICT` que serializa as cinquenta concorrentes do critério 3.
 *
 * **Porque é que o `DO NOTHING` basta, e o que ele faz que uma leitura não
 * faz:** com `ON CONFLICT DO NOTHING` o PostgreSQL **espera** pela transacção
 * que inseriu a linha em conflito e só depois decide — salta se ela confirmou,
 * insere se ela abortou. Logo quem perde a corrida só lê o recibo **depois** de
 * o vencedor ter confirmado a saga inteira, e o que lê é o estado final com o
 * `order_id`. Um `SELECT` antes do `INSERT` não tem essa propriedade: as
 * cinquenta liam zero linhas ao mesmo tempo e as cinquenta inseriam.
 */

/**
 * O recibo de uma ou mais chaves do anel (§6.3, passo 2).
 *
 * **`= ANY($2)` e não um `IN` por marcador**, porque as chaves são uma ou duas
 * conforme o segredo já tenha rodado — ver o `chavesDoAnel` do `intents.ts`. Com
 * um marcador por chave, o texto desta cadeia mudava com o estado do cofre, e
 * então não havia cadeia nenhuma para o *gate* 8 confrontar.
 *
 * A ordem é a do `criado_at` **descendente**: com as duas versões do anel a
 * acertar (o que só acontece a rodar), vale o recibo mais recente.
 */
export const SQL_LER_INTENCAO = `
  SELECT tenant_id, intent_key, draft_hash, estado, order_id, criado_at
    FROM platform.order_intents
   WHERE tenant_id = $1 AND intent_key = ANY($2::text[])
   ORDER BY criado_at DESC
`;

/**
 * Fecha o recibo: `concluida` com a encomenda (§6.3, passo 3).
 *
 * `WHERE estado = 'em_curso'` e não um `UPDATE` incondicional: o
 * `order_intents_concluida_exige_encomenda_ck` exige os dois lados ao mesmo
 * tempo, e um recibo que já esteja `concluida` com **outra** encomenda é uma
 * saga que correu duas vezes — o que se quer é que a segunda não escreva, não
 * que ela sobreponha. Zero linhas é a resposta, e quem chama relê.
 */
export const SQL_CONCLUIR_INTENCAO = `
  UPDATE platform.order_intents
     SET estado = 'concluida', order_id = $3
   WHERE tenant_id = $1 AND intent_key = $2 AND estado = 'em_curso'
  RETURNING intent_key, estado, order_id
`;

/**
 * Marca `falhada` uma intenção `em_curso` abandonada (critério 5).
 *
 * «Intenção `em_curso` > 2 min é retomada ou marcada `falhada`», e são **duas**
 * instruções e não uma: esta fecha a abandonada, e o `SQL_RETOMAR_INTENCAO`
 * reabre-a. Cada uma tem o estado esperado no predicado, pelo que de N
 * concorrentes passa **uma** — a retoma por leitura-e-escrita deixava passar
 * todas, que é a lição que o `idempotency.py` da TLS escreveu para a mesma
 * tabela do outro lado.
 *
 * O instante entra como argumento e não é `now() - interval`, para que o ensaio
 * possa pôr a fronteira numa igualdade exacta em vez de dormir dois minutos.
 *
 * **O `criado_at` não se reescreve, e isso tem uma consequência que custou um
 * achado de revisão adversarial.** O `UPDATE_DA_APP_EM_INTENCOES` da revisão
 * `0030` dá ao `kamba_app` duas colunas — `estado` e `order_id` — e o instante
 * da criação de um recibo não é de quem o retoma. Logo um recibo retomado
 * continua a parecer velho, e o predicado desta instrução é o estado **e a
 * idade**: um segundo chamador que chegue enquanto a saga retomada corre
 * **volta a falhá-la** e retoma-a por cima de uma viva.
 *
 * A primeira versão desta nota dizia que isso era «inofensivo, porque o
 * predicado é o estado, não a idade». Era falso nas duas metades: o predicado
 * tem a idade, e a consequência não é inofensiva — duas sagas escrevem o
 * espelho, e a segunda bate na `orders_mirror_intent_uq`.
 *
 * **O que fecha isto não é esta cadeia: é o `catch` do `23505` na fase 2** do
 * `create_order.ts`, que relê a encomenda que o vencedor escreveu e devolve-a
 * como repetição. A encomenda continua a ser **uma** — era sempre, pela
 * unicidade —, e o que mudou foi a forma com que o travão chega a quem perde:
 * uma resposta e não uma excepção. Uma guarda por idade a sério pedia uma coluna
 * que esta revisão não tem, e dar-lha é alterar a `0030`.
 */
export const SQL_FALHAR_INTENCAO = `
  UPDATE platform.order_intents
     SET estado = 'falhada'
   WHERE tenant_id = $1 AND intent_key = $2 AND estado = 'em_curso'
     AND criado_at < $3
  RETURNING intent_key, criado_at
`;

/**
 * Fecha `falhada` o recibo cuja reserva não passou (KAM-279, 3A do KAM-277).
 *
 * Sem o `criado_at` do `SQL_FALHAR_INTENCAO`: aqui não se mede abandono, é a
 * própria saga a dizer que acabou sem encomenda. Com ele ficava `em_curso`, e o
 * cliente que repete esperava dois minutos pelo `UPSTREAM_TIMEOUT`.
 */
export const SQL_FALHAR_INTENCAO_SEM_STOCK = `
  UPDATE platform.order_intents
     SET estado = 'falhada'
   WHERE tenant_id = $1 AND intent_key = $2 AND estado = 'em_curso'
  RETURNING intent_key
`;

/**
 * O *savepoint* da T2 do `createOrder` (KAM-279): encomenda e reserva, ou nada.
 * O nome é outro do `com_rereserva`, que vive noutra transacção (a do consumo).
 */
export const SQL_ABRIR_CRIACAO = `SAVEPOINT com_criacao`;
export const SQL_DESFAZER_CRIACAO = `ROLLBACK TO SAVEPOINT com_criacao`;
export const SQL_FECHAR_CRIACAO = `RELEASE SAVEPOINT com_criacao`;

/** Reabre um recibo `falhada`. A segunda metade do critério 5. */
export const SQL_RETOMAR_INTENCAO = `
  UPDATE platform.order_intents
     SET estado = 'em_curso'
   WHERE tenant_id = $1 AND intent_key = $2 AND estado = 'falhada'
  RETURNING intent_key, estado
`;

/**
 * O «já tem o pedido K7H3Q9 por pagar» do critério 8.
 *
 * Três filtros que são o critério à letra — **mesmo contacto**, **mesmo
 * `draft_hash`**, **não paga** — mais a janela de 30 minutos, que entra como
 * argumento (`$4`) pela razão do `SQL_COTACAO_VALIDA` do `produtos`: para que a
 * fronteira se escreva como igualdade em vez de se dormir.
 *
 * **«Não paga» são os três estados antes do dinheiro** e não `estado <> 'paga'`:
 * uma encomenda `cancelada` ou `expirada` não é um pedido por pagar, e dizer ao
 * cliente que tem um pedido que já caducou era pior do que não dizer nada. Os
 * três são `criada`, `aguarda_pagamento` e `pendente_confirmacao`, que é o
 * caminho do §6.2 até ao `paga`.
 *
 * O `$5` exclui o recibo da própria chamada: na repetição de um toque, o recibo
 * desta intenção já está `concluida` e apontaria para a encomenda que acabámos
 * de devolver — o que dizia ao cliente que tem por pagar o pedido que ele está a
 * fazer agora.
 *
 * **Isto nunca bloqueia**, e é a segunda metade do critério: a resposta é um
 * *facto* para o agente perguntar, e quem decide é o cliente.
 */
export const SQL_PEDIDO_POR_PAGAR = `
  SELECT m.id, m.numero_publico, m.estado, m.total_minor, m.currency,
         m.criado_at
    FROM platform.order_intents i
    JOIN platform.orders_mirror m
      ON m.tenant_id = i.tenant_id AND m.id = i.order_id
   WHERE i.tenant_id = $1
     AND i.draft_hash = $2
     AND i.estado = 'concluida'
     AND i.intent_key <> $5
     AND ${contactoVigente("m")} = $3::uuid
     AND m.criado_at > $4
     AND m.estado IN ('criada', 'aguarda_pagamento', 'pendente_confirmacao')
     AND m.deleted_at IS NULL
   ORDER BY m.criado_at DESC
   LIMIT 1
`;

/**
 * Põe (ou tira) o pedido de confirmação ao dono. Critério 7.
 *
 * **Um CAS pelo subestado esperado (`$4`) e não um `UPDATE` cego**, e é o que
 * torna «sim do dono» idempotente: dois cliques no mesmo botão dão uma escrita e
 * uma releitura. Os cinco subestados são o `orders_mirror_confirmacao_ck` da
 * revisão `0030`.
 *
 * **Não muda o `estado`**, e é a letra do critério: o item `confirmar_dono`
 * deixa a encomenda `criada`. Por isso esta instrução não dispara o *trigger*
 * diferido `order_estado_exige_log` (ele devolve `NULL` quando o estado não
 * muda) nem o `order_transicao_valida` (que só consulta o grafo numa mudança de
 * estado), e **não** há linha de `order_state_log` a escrever — o que é certo,
 * porque aquela tabela tem `CHECK (de <> para)` e aqui não há `de`.
 *
 * O `criada` no predicado é a barreira contra pedir confirmação a uma encomenda
 * que já passou: uma encomenda em `aguarda_pagamento` tem referência emitida, e
 * pôr-lhe `confirmacao_dono='pendente'` era pedir ao dono que confirmasse o que
 * o cliente já está a pagar.
 */
export const SQL_CONFIRMACAO_DO_DONO = `
  UPDATE platform.orders_mirror
     SET confirmacao_dono = $3,
         atualizado_at = now()
   WHERE tenant_id = $1 AND id = $2 AND confirmacao_dono = $4
     AND estado = 'criada' AND deleted_at IS NULL
  RETURNING id, numero_publico, estado, confirmacao_dono, version
`;

/**
 * Relê o subestado da confirmação, para distinguir as três razões de zero linhas.
 *
 * Existe **como constante e não como cadeia dentro da função** pela razão que
 * este ficheiro inteiro tem: o que o *gate* 8 confronta contra PostgreSQL é o
 * texto que o módulo envia, e um SQL escrito na função que o usa nunca é lido
 * pela suite — o `TestCoberturaDasConsultas` do `test_outbox.py` procura por
 * `export const SQL_… = ` e um literal escondido passava por entre ele. Foi
 * assim que o `SQL_GRELHA` do KAM-047 chegou com um defeito que nenhuma bateria
 * tocava.
 *
 * **Sem o `estado = 'criada'`** que o `SQL_CONFIRMACAO_DO_DONO` tem: é
 * precisamente essa a diferença que esta leitura serve para medir — se a linha
 * existe e o `UPDATE` não a apanhou, ou o subestado não batia ou a encomenda já
 * saiu de `criada`.
 */
export const SQL_LER_CONFIRMACAO = `
  SELECT confirmacao_dono, estado, version
    FROM platform.orders_mirror
   WHERE tenant_id = $1 AND id = $2 AND deleted_at IS NULL
`;

/**
 * As encomendas cujo prazo do dono venceu, **de todos os tenants** (KAM-280).
 *
 * Lida pelo `kamba_batch`, como o `SQL_VENCIDAS` das reservas: o varrimento do
 * `./prazo_do_dono.ts` atravessa tenants por desenho, e o que o autoriza é o
 * papel, com `BYPASSRLS`. **Não escreve nada:** quem expira é o
 * `expirarConfirmacao`, tenant a tenant e como `kamba_app`, com o CAS do
 * subestado e o da `version` — por isso esta leitura não tranca linhas, e dois
 * varrimentos ao mesmo tempo dão uma escrita e um conflito.
 *
 * **O prazo é o que a encomenda traz** (`confirmacao_dono_ate`, KAM-432), que é o que a loja escolheu
 * e o que o cliente leu. Sem ele, na encomenda que nasceu com a flag desligada, são os quinze minutos
 * desde o `atualizado_at`. Esse é um limite inferior seguro: a omissão da coluna
 * (`now()`, revisão `0030`) no `INSERT` do `createOrder` e o
 * `SQL_CONFIRMACAO_DO_DONO` escrevem-no no instante em que a confirmação fica
 * `pendente`, pelo que uma encomenda nunca expira **antes** do prazo; pode
 * expirar depois, se outra escrita lhe subir o `atualizado_at` (um segundo
 * pedido ao dono sobe-o, e recomeça a contar).
 */
export const SQL_PRAZOS_DO_DONO_VENCIDOS = `
  SELECT v.id, v.tenant_id, v.version, v.ate
    FROM (SELECT id, tenant_id, version,
                 coalesce(confirmacao_dono_ate, atualizado_at + make_interval(mins => $1)) AS ate
            FROM platform.orders_mirror
           WHERE estado = 'criada' AND confirmacao_dono = 'pendente' AND deleted_at IS NULL) v
   WHERE v.ate <= $2::timestamptz
   ORDER BY v.ate, v.id
   LIMIT $3
`;

/**
 * As encomendas `criada` **sem cobrança** há mais do prazo (KAM-289, 2A), de
 * todos os tenants, como `kamba_batch` (que lê a `payment_charges`, `0029`).
 *
 * O prazo conta do `criado_at` (o da linha, com o `PRAZO_DE_OMISSAO_MIN` quando é nulo, mais os 15 min da folga que quem
 * chama já subtraiu ao `$1`) e não do
 * `atualizado_at`: nenhuma escrita sobre uma encomenda `criada` sem cobrança
 * deve adiar o fim dela. Fica de fora a que espera pelo dono, que tem o prazo
 * dela (`SQL_PRAZOS_DO_DONO_VENCIDOS`). A que a loja aceitou conta de quando ela aceitou
 * (KAM-432). O `NOT EXISTS` só poupa trabalho: quem
 * decide é a releitura, com a tranca, na transacção que cancela.
 */
export const SQL_ENCOMENDAS_SEM_REFERENCIA = `
  SELECT o.id, o.tenant_id, o.version, o.criado_at
    FROM platform.orders_mirror o
   WHERE o.estado = 'criada' AND o.confirmacao_dono IN ('nao_aplicavel', 'confirmada')
     AND o.deleted_at IS NULL
     AND coalesce(o.confirmacao_dono_at, o.criado_at) <= $1::timestamptz - make_interval(mins => coalesce(o.prazo_reserva_min, 1440))
     AND NOT EXISTS (
       SELECT 1 FROM platform.payment_charges c WHERE c.order_id = o.id
     )
   ORDER BY o.criado_at, o.id
   LIMIT $2
`;

/**
 * Há alguma cobrança desta encomenda, em qualquer estado? Lida **depois** da
 * tranca da encomenda, na transacção que a cancela (KAM-289): é a metade do COM
 * da barreira com o `INSERT` da cobrança do serviço de pagamentos.
 */
export const SQL_COBRANCA_DA_ENCOMENDA_EXISTE = `
  SELECT id
    FROM platform.payment_charges
   WHERE tenant_id = $1 AND order_id = $2
   LIMIT 1
`;

/**
 * A encomenda de uma `intent_key`. É a releitura que fecha a corrida perdida.
 *
 * **Existe por causa de um achado da revisão adversarial**, e vale escrever a
 * cadeia de razões porque ela liga três coisas que pareciam separadas.
 *
 * O `UPDATE_DA_APP_EM_INTENCOES` da revisão `0030` dá ao `kamba_app` **duas**
 * colunas — `estado` e `order_id` — e o `criado_at` não é uma delas. Logo um
 * recibo retomado continua a parecer velho, e um segundo chamador pode
 * falhá-lo e retomá-lo **por cima de uma saga viva**: dois a correr, dois a
 * escrever o espelho. Quem os separa é o `orders_mirror_intent_uq`, que é a
 * «segunda barreira independente» que o Contexto do bloco nomeia — mas ela
 * chega como `23505`, isto é, como **excepção** e fora do `Resultado` que a
 * operação promete. Numa operação de classe `money` isso é um 500 em vez da
 * encomenda que já existe.
 *
 * Com esta leitura, o `23505` deixa de ser uma avaria e passa a ser a resposta
 * certa: quem perdeu a corrida relê a encomenda que o vencedor escreveu e
 * devolve-a como repetição. É a mesma forma que o `upsertProductDraft` do
 * KAM-043 usou para o SKU novo — zero linhas, relê, segue — com a diferença de
 * que aqui o sinal vem do erro e não da contagem.
 */
export const SQL_ENCOMENDA_DA_CHAVE = `
  SELECT id, numero_publico, estado, version, total_minor, currency,
         confirmacao_dono, confirmacao_dono_ate, lines_snapshot,
         entrega_zona_id, entrega_zona_nome, entrega_minor,
         levantamento_ponto_id, levantamento_ponto_nome, meio_pagamento, criado_at
    FROM platform.orders_mirror
   WHERE tenant_id = $1 AND intent_key = $2 AND deleted_at IS NULL
`;

// --------------------------------- KAM-178: as duas leituras da porta

/** Quantos dias se mostra um aviso que não pode sair, se a encomenda não mudar. *Proposta*. */
export const DIAS_POR_AVISAR = 7;

/**
 * O cliente está por avisar desta encomenda (KAM-475)? Há um aviso guardado, ou um que não pode
 * sair e que a loja tem de dar. Uma encomenda que terminou já não o pede, nem um artigo em falta
 * que se resolveu. O dinheiro que entrou e não pagou a encomenda (KAM-554) pede-o em qualquer
 * estado, enquanto a devolução dele estiver por resolver.
 */
export const clientePorAvisar = (o: string): string => `(EXISTS (
           SELECT 1 FROM platform.held_notices h
            WHERE h.tenant_id = ${o}.tenant_id AND h.order_id = ${o}.id AND h.destinatario = 'cliente'
              AND (h.estado = 'guardado'
                   OR (h.estado = 'por_avisar' AND h.mudado_at > now() - make_interval(days => ${DIAS_POR_AVISAR})))
              AND ((h.tipo = 'order.exception' AND ${excedentePorResolver("h")})
                   OR (NOT (${o}.estado IN ('entregue', 'reembolsada')) AND (h.tipo <> 'order.exception' OR EXISTS (
                    SELECT 1 FROM platform.order_missing_items m
                     WHERE m.tenant_id = h.tenant_id AND m.order_id = h.order_id AND m.resolucao IS NULL)
                   OR EXISTS (
                    SELECT 1 FROM platform.order_cancel_requests c
                     WHERE c.tenant_id = h.tenant_id AND c.order_id = h.order_id AND c.decidido_at <= h.criado_at)
                   OR ${correccaoProposta(o)} OR (${o}.estado = 'aguarda_pagamento' AND ${o}.prolongada_ate > now()))))))`;

/** O aviso `h` pode ser o de um pagamento a mais, ou depois de cancelar, e a loja ainda não resolveu a devolução. */
const excedentePorResolver = (h: string): string => `EXISTS (
                    SELECT 1 FROM platform.refund_cases f
                     WHERE f.tenant_id = ${h}.tenant_id AND f.order_id = ${h}.order_id
                       AND f.motivo IN ('pagamento_apos_cancelamento', 'pagamento_duplicado')
                       AND f.fechado_at IS NULL AND f.criado_at <= ${h}.criado_at)`;

/** A loja propôs uma versão nova, e espera pelo cliente (KAM-411). */
export const correccaoProposta = (o: string): string => `(${o}.estado IN ('criada', 'aguarda_pagamento') AND EXISTS (
           SELECT 1 FROM platform.order_corrections k
            WHERE k.tenant_id = ${o}.tenant_id AND k.order_id = ${o}.id AND k.estado = 'proposta'))`;

/** O pedido do cliente para cancelar uma encomenda paga, à espera da loja (KAM-399). `null` se não há. */
export const cancelamentoPedido = (o: string): string => `(SELECT r.id FROM platform.order_cancel_requests r
           WHERE r.tenant_id = ${o}.tenant_id AND r.order_id = ${o}.id AND r.decisao IS NULL)`;

const devolvidoEmFaltas = (o: string): string => `(SELECT coalesce(sum(m.valor_minor), 0) FROM platform.order_missing_items m
           WHERE m.tenant_id = ${o}.tenant_id AND m.order_id = ${o}.id
             AND m.resolucao = 'seguir_sem_ele' AND m.devolvida_at IS NOT NULL)`;

/** As partes que a loja disse que devolvia ao corrigir a encomenda (KAM-411), menos as que foram engano. */
export const devolucoesPedidas = (o: string): string => `(SELECT coalesce(sum(k.valor_minor), 0) FROM platform.order_corrections k
           WHERE k.tenant_id = ${o}.tenant_id AND k.order_id = ${o}.id AND k.tipo = 'reembolso_parcial'
             AND NOT EXISTS (
                   SELECT 1 FROM platform.refund_cases r
                     JOIN platform.refund_decisions d ON d.tenant_id = r.tenant_id AND d.refund_case_id = r.id
                    WHERE r.tenant_id = k.tenant_id AND r.pedido_evento_id = k.pedido_evento_id AND d.desfecho = 'engano'))`;

/**
 * O que quem aceita cancelar tem de descontar: os artigos que faltaram e a loja já devolveu (KAM-406),
 * e as partes pedidas ao corrigir, também as que ainda estão por devolver, porque o caso delas segue.
 */
export const aDescontar = (o: string): string => `(${devolvidoEmFaltas(o)} + ${devolucoesPedidas(o)})`;

/** O que a loja já devolveu desta encomenda sem a desfazer. */
export const jaDevolvido = (o: string): string => `(${devolvidoEmFaltas(o)}
         + (SELECT coalesce(sum(k.valor_minor), 0) FROM platform.order_corrections k
              JOIN platform.refund_cases r ON r.tenant_id = k.tenant_id AND r.pedido_evento_id = k.pedido_evento_id
              JOIN platform.refund_decisions d ON d.tenant_id = r.tenant_id AND d.refund_case_id = r.id
             WHERE k.tenant_id = ${o}.tenant_id AND k.order_id = ${o}.id AND d.desfecho IN ('reembolsado', 'credito')))`;

/**
 * O que a loja já confirmou de um pagamento que ainda não fechou (KAM-510). `null` sem cobrança por
 * fechar, ou com ela expirada: aí já não se confirma o resto. É o que o dono escreveu, e por isso pode mostrar-se-lhe; o que falta diria o total (KAM-403).
 */
export const recebidoPorConcluir = (o: string): string => `(SELECT x.recebido_minor
            FROM (SELECT p.id FROM platform.payment_charges p
                   WHERE p.tenant_id = ${o}.tenant_id AND p.order_id = ${o}.id
                     AND ${o}.estado IN ('aguarda_pagamento', 'pendente_confirmacao')
                   ORDER BY p.tentativa DESC LIMIT 1) u
           CROSS JOIN LATERAL platform.cobranca_situacao(u.id) x WHERE x.situacao <> 'expirado')`;

/** Até quando a loja responde, enquanto a encomenda espera por ela (KAM-432). `null` no resto. */
export const aprovacaoAte = (o: string): string => `(CASE WHEN ${o}.estado = 'criada' AND ${o}.confirmacao_dono = 'pendente'
           THEN ${o}.confirmacao_dono_ate END)`;

/** Onde vai a entrega (KAM-408): `em_transito`, `falhada` ou `entregue`. `null` se ainda não saiu. */
export const entregaDaEncomenda = (o: string): string => `(SELECT d.estado FROM platform.order_deliveries d
           WHERE d.tenant_id = ${o}.tenant_id AND d.order_id = ${o}.id)`;

/**
 * Os estados em que ainda se pergunta se recebeu (KAM-675). Paga ao receber, a encomenda pode estar entregue e
 * por pagar. Numa cancelada ou a devolver o dinheiro já não se pergunta.
 */
export const ONDE_AINDA_SE_PERGUNTA = `'aguarda_pagamento', 'pendente_confirmacao', 'paga', 'em_entrega', 'entregue'`;
export const AINDA_SE_PERGUNTA: readonly string[] = ONDE_AINDA_SE_PERGUNTA.match(/\w+/g) ?? [];

/** Entregue, e o cliente ainda não disse que a recebeu (KAM-675): por responder, ou com um «não». */
export const recepcaoPorConfirmar = (o: string): string => `(${o}.estado IN (${ONDE_AINDA_SE_PERGUNTA})
           AND EXISTS (SELECT 1 FROM platform.order_deliveries d
                        WHERE d.tenant_id = ${o}.tenant_id AND d.order_id = ${o}.id AND d.estado = 'entregue' AND d.recebeu IS NOT TRUE))`;

/**
 * Em dinheiro na entrega, por pagar e já em preparação: o dono vê o contacto e a morada (KAM-401).
 * Depois de entregue deixam de ser precisos, mesmo com o dinheiro por confirmar (KAM-408).
 */
export const contactoAntesDePaga = (o: string): string => `(${o}.estado = 'aguarda_pagamento' AND ${o}.meio_pagamento = 'numerario_entrega'
           AND EXISTS (SELECT 1 FROM platform.order_preparations p WHERE p.tenant_id = ${o}.tenant_id AND p.order_id = ${o}.id)
           AND NOT EXISTS (SELECT 1 FROM platform.order_deliveries d WHERE d.tenant_id = ${o}.tenant_id AND d.order_id = ${o}.id AND d.estado = 'entregue'))`;

/**
 * A `OrderView` do §3.2, para o método `getOrder` da porta.
 *
 * **Não é o `SQL_LER`**, e a diferença é uma coluna: o `criado_at`, que a
 * `OrderView` tem e o `EstadoDaEncomenda` não. Acrescentá-la ao `SQL_LER` punha
 * uma coluna a mais em todos os caminhos da transição — que lê para decidir, e
 * não para apresentar — e mudava o texto que o *gate* 8 já confronta para a
 * primitiva do KAM-044. São duas leituras com dois consumidores, e não uma com
 * um campo opcional.
 */
export const SQL_VISTA = `
  SELECT id, numero_publico, estado, version, total_minor, currency,
         ${contactoVigente("orders_mirror")} AS contact_id, lines_snapshot, criado_at, levantamento_ponto_nome,
         entrega_zona_nome, entrega_minor,
         ${contactoAntesDePaga("orders_mirror")} AS contacto_antes_de_paga,
         (SELECT p.estado FROM platform.order_preparations p
           WHERE p.tenant_id = orders_mirror.tenant_id AND p.order_id = orders_mirror.id) AS preparacao,
         ${entregaDaEncomenda("orders_mirror")} AS entrega_estado,
         ${clientePorAvisar("orders_mirror")} AS cliente_por_avisar,
         ${cancelamentoPedido("orders_mirror")} AS cancelamento_pedido,
         ${aDescontar("orders_mirror")} AS devolvido_minor,
         ${recebidoPorConcluir("orders_mirror")} AS recebido_por_concluir,
         ${aprovacaoAte("orders_mirror")} AS aprovacao_ate
    FROM platform.orders_mirror
   WHERE tenant_id = $1 AND id = $2 AND deleted_at IS NULL
`;

/**
 * A mesma vista, pelo `numero_publico`: é o que o cliente tem na mensagem do
 * pagamento, e o `id` nunca lhe chega (KAM-426). Único por tenant na base
 * (`orders_mirror_numero_uq`, revisão `0030`).
 */
export const SQL_VISTA_POR_NUMERO = `
  SELECT id, numero_publico, estado, version, total_minor, currency,
         ${contactoVigente("orders_mirror")} AS contact_id, lines_snapshot, criado_at, levantamento_ponto_nome,
         entrega_zona_nome, entrega_minor,
         ${contactoAntesDePaga("orders_mirror")} AS contacto_antes_de_paga,
         (SELECT p.estado FROM platform.order_preparations p
           WHERE p.tenant_id = orders_mirror.tenant_id AND p.order_id = orders_mirror.id) AS preparacao,
         ${entregaDaEncomenda("orders_mirror")} AS entrega_estado,
         ${clientePorAvisar("orders_mirror")} AS cliente_por_avisar,
         ${cancelamentoPedido("orders_mirror")} AS cancelamento_pedido,
         ${aDescontar("orders_mirror")} AS devolvido_minor,
         ${recebidoPorConcluir("orders_mirror")} AS recebido_por_concluir,
         ${aprovacaoAte("orders_mirror")} AS aprovacao_ate
    FROM platform.orders_mirror
   WHERE tenant_id = $1 AND numero_publico = $2 AND deleted_at IS NULL
`;

/**
 * A página do `listOrders`, com os filtros do ISO-10 e o cursor de *keyset*.
 *
 * ## Cada `$n` aparece **uma só vez**, e é o que obriga aos `COALESCE`
 *
 * O `ConsultaDoTypeScript` da suite do *gate* 8 recusa um marcador repetido —
 * não há equivalente posicional para o mesmo argumento usado duas vezes no
 * `pg8000`, e é a razão que o `SQL_TRANSITAR` já escreve. Por isso um filtro
 * ausente **não** é `($2 IS NULL OR estado = $2)`: é
 * `estado = COALESCE($2::text, estado)`, que compara a coluna consigo mesma
 * quando não há filtro.
 *
 * A mesma forma serve o cursor. Sem cursor, a posição de partida é
 * `('infinity', o maior UUID)`: nenhuma linha tem `criado_at` infinito, pelo
 * que a comparação de linhas é verdadeira para todas e a primeira página sai
 * inteira. **Com um `OFFSET` isto não funcionava** — uma linha inserida entre
 * duas páginas desloca todas as seguintes, e o cliente via a mesma encomenda
 * duas vezes ou nenhuma.
 *
 * ## A ordem é `(criado_at DESC, id DESC)` e o `id` não é enfeite
 *
 * Duas encomendas podem nascer no mesmo microssegundo — a `criado_at` é
 * `timestamptz` e o nascimento de duas sagas concorrentes cabe lá. Com a ordem
 * só pelo instante, o cursor não sabia por qual delas continuar e saltava uma.
 * O índice `orders_mirror_estado_idx` é `(tenant_id, estado, criado_at DESC)`, e
 * o desempate pelo `id` lê-se da *heap* — é o preço de uma paginação que não
 * perde linhas.
 *
 * ## O intervalo de criação é da base e não da página (KAM-190)
 *
 * `$6` inclusive e `$7` exclusive, com a mesma forma dos `COALESCE`: sem
 * intervalo, `-infinity` e `infinity` deixam passar todas as linhas. O painel do
 * dono filtrava por data **a página que esta consulta devolvia** (até cem), e
 * uma encomenda do dia pedido que estivesse na página seguinte não aparecia; com
 * o predicado aqui, o `LIMIT` conta só as linhas do intervalo. O índice
 * `orders_mirror_estado_idx` — `(tenant_id, estado, criado_at DESC)` — serve o
 * intervalo pelo mesmo prefixo.
 *
 * ## Só as não concluídas (KAM-409)
 *
 * `$9` a `true` deixa de fora os `ESTADOS_CONCLUIDOS`. É da base e não de quem lê a
 * página: cinco encomendas em aberto atrás de vinte concluídas não chegavam à página.
 *
 * ## O prazo de pagamento já passou? (KAM-471)
 *
 * A `situacao` e os três números dela são da última cobrança (KAM-403), e só enquanto a
 * encomenda não está paga.
 *
 * A `cobranca_vencida` olha para a última cobrança, e só com a encomenda por pagar. O tempo que a loja
 * deu a mais (`prolongada_ate`, KAM-411) conta, como no `tentar_ate`. Em
 * numerário é sempre falsa: paga-se ao levantar ou ao receber. Conta a cobrança (`cod`) e a
 * escolha do cliente, que pode já ter mudado sem a cobrança a ter seguido.
 *
 * O `tenant_id = $1` imediatamente depois do `WHERE` é o que o repo-base exige;
 * sem ele a consulta não chega à base (`com_repo_filtro_em_falta_total`).
 */
export const SQL_LISTAR = `
  SELECT id, numero_publico, estado, version, total_minor, currency,
         ${contactoVigente("orders_mirror")} AS contact_id, lines_snapshot, criado_at, levantamento_ponto_nome,
         entrega_zona_nome, entrega_minor,
         estado = 'aguarda_pagamento'
         AND COALESCE(meio_pagamento, '') NOT IN ('numerario_loja', 'numerario_entrega')
         AND COALESCE((
           SELECT c.estado = 'emitida' AND c.metodo <> 'cod'
                  AND greatest(c.valid_until, CASE WHEN c.provider = 'manual' THEN orders_mirror.prolongada_ate END) <= now()
             FROM platform.payment_charges c
            WHERE c.tenant_id = orders_mirror.tenant_id AND c.order_id = orders_mirror.id
            ORDER BY c.tentativa DESC
            LIMIT 1
         ), false) AS cobranca_vencida,
         (SELECT p.estado FROM platform.order_preparations p
           WHERE p.tenant_id = orders_mirror.tenant_id AND p.order_id = orders_mirror.id) AS preparacao,
         ${entregaDaEncomenda("orders_mirror")} AS entrega_estado,
         ${clientePorAvisar("orders_mirror")} AS cliente_por_avisar,
         ${cancelamentoPedido("orders_mirror")} AS cancelamento_pedido,
         ${correccaoProposta("orders_mirror")} AS correccao_proposta,
         ${recepcaoPorConfirmar("orders_mirror")} AS recepcao_por_confirmar,
         ${aprovacaoAte("orders_mirror")} AS aprovacao_ate,
         s.situacao, s.recebido_minor, s.falta_minor, greatest(s.tentar_ate, s.dada) AS tentar_ate
    FROM platform.orders_mirror
    LEFT JOIN LATERAL (
      SELECT x.situacao, x.recebido_minor, x.falta_minor, x.tentar_ate,
             -- O prazo que a loja deu (KAM-411) não passa para uma referência.
             CASE WHEN u.provider = 'manual' THEN orders_mirror.prolongada_ate END AS dada
        FROM (SELECT p.id, p.provider
                FROM platform.payment_charges p
               WHERE p.tenant_id = orders_mirror.tenant_id AND p.order_id = orders_mirror.id
               ORDER BY p.tentativa DESC
               LIMIT 1) u
       CROSS JOIN LATERAL platform.cobranca_situacao(u.id) x
       WHERE orders_mirror.estado IN ('criada', 'aguarda_pagamento', 'expirada')
    ) s ON true
   WHERE tenant_id = $1
     AND deleted_at IS NULL
     AND estado = COALESCE($2::text, estado)
     AND COALESCE(${contactoVigente("orders_mirror")} = $3::uuid, true)
     AND (criado_at, id) < (
           COALESCE($4::timestamptz, 'infinity'::timestamptz),
           COALESCE($5::uuid, 'ffffffff-ffff-ffff-ffff-ffffffffffff'::uuid)
         )
     AND criado_at >= COALESCE($6::timestamptz, '-infinity'::timestamptz)
     AND criado_at < COALESCE($7::timestamptz, 'infinity'::timestamptz)
     AND (NOT $9::boolean
          OR estado NOT IN ('expirada', 'entregue', 'reembolsada', 'cancelada'))
   ORDER BY criado_at DESC, id DESC
   LIMIT $8
`;
