/**
 * O SQL do serviço de pagamentos (KAM-278).
 *
 * Constantes exportadas, e não cadeias dentro das funções, pela razão do
 * `hooks.ts` do KAM-053: a suite de base de dados lê **este** texto
 * (`db/tests_pagamentos/test_servico_pay.py`, pelo `ConsultaDoTypeScript`) e
 * corre-o com o papel que o serviço usa. Uma cópia provaria que a cópia funciona.
 *
 * Os papéis são os do KAM-288 (revisão `0097`): `kamba_pay_encomendas` para
 * cobrar, ler e escrever pela porta do *ledger*, sob RLS e com o contexto do
 * tenant; `kamba_pay_hooks` para o *inbox* e a resolução do *token* (as três
 * cadeias desse papel são as do `hooks.ts`, e não se repetem aqui).
 */

/**
 * A encomenda que o `order.created` anuncia, com o papel do serviço no tenant dela. O
 * `meio_pagamento` é o que o cliente escolheu (KAM-400), e nulo quando ninguém perguntou.
 *
 * O `cobravel_desde` é de onde se conta o prazo: a criação, ou a aceitação da loja se a encomenda
 * esperou por ela (KAM-432). A reserva do stock também só nasce aí.
 */
export const SQL_ENCOMENDA_A_COBRAR = `
  SELECT id, total_minor, currency, estado, confirmacao_dono, numero_publico, meio_pagamento,
         coalesce(confirmacao_dono_at, criado_at) AS cobravel_desde, prazo_reserva_min
    FROM platform.orders_mirror
   WHERE id = $1
`;

/**
 * A conta do facilitador da loja que pode cobrar. Os estados vêm do chamador
 * (`ESTADOS_QUE_OCUPAM` do `estados.ts`), e não de um literal aqui: são os do
 * índice único parcial da `0027`, pelo que há no máximo uma.
 */
export const SQL_CONTA_DA_LOJA = `
  SELECT id, credenciais_ref, entidade, pos_id, estado, com_instrucoes
    FROM platform.payment_accounts
   WHERE tenant_id = $1 AND provider = $2 AND estado = ANY($3::text[])
`;

/**
 * Até quanto esta encomenda se pode cobrar: o que o *trigger* `payment_charges_dentro_do_tecto` decide (`0065` e `0234`).
 *
 * É o tecto de confiança da loja. Com o limite do pago e por entregar (KAM-676), quem paga ao receber (`$2`) não leva tecto, e
 * quem paga antes tem de caber nele: se não cabe, o tecto é zero. `$3` é o total e `$4` a encomenda, que não conta duas vezes.
 */
export const SQL_TECTO_DA_LOJA = `
  SELECT CASE WHEN por_entregar_max_minor IS NULL THEN tecto_pedido_minor
              WHEN $2::boolean THEN 9223372036854775807
              WHEN platform.por_entregar_cabe($3::bigint, $4::uuid, NULL, false) = 'cabe' THEN tecto_pedido_minor
              ELSE 0 END AS tecto_pedido_minor,
         currency
    FROM platform.trust_level
   WHERE tenant_id = $1
`;

/**
 * O tecto `manual_max_minor` da loja (M-2), pela mesma função que o
 * `checkCeiling` chama: `NULL` quando nenhum módulo activo o declara, e o
 * `ManualProvider` lê isso como recusa (KAM-318).
 */
export const SQL_TECTO_MANUAL_DA_LOJA = `
  SELECT platform.ten_tecto($1::uuid, 'manual_max_minor') AS manual_max_minor
`;

/**
 * A última cobrança da encomenda. Há mais do que uma só quando o cliente mudou de meio
 * de pagamento (KAM-400): as anteriores ficam `cancelada`, e a que conta é a última.
 */
export const SQL_COBRANCA_DA_ENCOMENDA = `
  SELECT id, account_id, provider, referencia, amount_minor, valid_until, estado, tentativa, metodo,
         (SELECT p.valid_until FROM platform.payment_charges p
           WHERE p.order_id = $1 AND p.tentativa = 1) AS prazo_da_primeira
    FROM platform.payment_charges
   WHERE order_id = $1
   ORDER BY tentativa DESC
   LIMIT 1
`;

/** A cobrança pelo seu id: a memória do `ReferenciasEmitidas` do `rps.ts`. */
export const SQL_COBRANCA_POR_ID = `
  SELECT id, account_id, referencia, amount_minor, valid_until, estado
    FROM platform.payment_charges
   WHERE id = $1
`;

/**
 * A cobrança **já com a referência** (KAM-277, «a ordem das chamadas só pode ser
 * uma»): nenhum papel tem `UPDATE` na `payment_charges`, pelo que a referência
 * entra no `INSERT` ou não entra.
 *
 * `ON CONFLICT DO NOTHING` sem alvo: um segundo `INSERT` da mesma encomenda
 * (`UNIQUE (order_id, tentativa)`) ou uma cobrança activa já existente não
 * levantam, e quem chama relê a que ficou. O *trigger* do tecto e o do
 * beneficiário **levantam** na mesma — não são conflitos de unicidade.
 *
 * **Só sobre uma encomenda `criada`** (KAM-289, 2A). O COM cancela a encomenda
 * que ficou sem cobrança, e esta condição, lida **depois** da tranca da
 * encomenda (`SQL_TRANCAR_COBRANCA_DA_ENCOMENDA`, na mesma transacção), é a
 * metade do serviço da barreira: com a encomenda já cancelada não entra nada, e
 * quem chama lê-o como recusa. **A segunda tentativa em diante** (KAM-400, o cliente que
 * mudou de meio) também entra em `aguarda_pagamento`, que é onde a primeira deixou a
 * encomenda; a primeira continua a exigir a `criada`. Os moldes são explícitos porque num
 * `INSERT … SELECT` os parâmetros não herdam o tipo das colunas.
 */
export const SQL_INSERIR_COBRANCA = `
  INSERT INTO platform.payment_charges
    (id, tenant_id, order_id, tentativa, account_id, provider, metodo,
     referencia, amount_minor, currency, valid_until)
  SELECT $1::uuid, $2::uuid, $3::uuid, $10::int, $4::uuid, $5::text, $9::text,
         $6::text, $7::bigint, 'AOA', $8::timestamptz
   WHERE EXISTS (
     SELECT 1 FROM platform.orders_mirror
      WHERE id = $3::uuid
        AND (estado = 'criada' OR ($10::int > 1 AND estado = 'aguarda_pagamento'))
   )
  ON CONFLICT DO NOTHING
`;

/** G3: a cobrança nossa para `(conta, referência)`. */
export const SQL_COBRANCA_POR_REFERENCIA = `
  SELECT id, account_id, referencia, amount_minor, currency, estado,
         EXISTS (SELECT 1 FROM platform.orders_mirror o
                  WHERE o.id = payment_charges.order_id AND o.estado = 'cancelada') AS encomenda_cancelada
    FROM platform.payment_charges
   WHERE account_id = $1 AND referencia = $2
`;

/** G7: esta entrega já está no *ledger*? É o predicado do `payment_events_entrega_uq`. */
export const SQL_JA_REGISTADO = `
  SELECT EXISTS (
    SELECT 1 FROM platform.payment_events
     WHERE provider = $1 AND account_id = $2 AND provider_event_id = $3
       AND tipo_evento = 'pagamento_recebido'
  ) AS registado
`;

/**
 * A referência da chave da conta que o *token* resolveu (achado do KAM-277): o
 * papel dos *hooks* não vê esta coluna, e lê-se com o papel do serviço no tenant dela.
 */
export const SQL_SEGREDOS_DA_CONTA = `
  SELECT credenciais_ref
    FROM platform.payment_accounts
   WHERE id = $1
`;

/**
 * As cobranças de encomenda vencidas de uma loja (KAM-289, 1A): `emitida`, com o
 * `valid_until` antes do limite que quem chama dá (o instante menos a folga de
 * 15 min do `03` §6.4). Com o papel do serviço (`kamba_pay_encomendas`,
 * KAM-288), no tenant da loja; as mais antigas primeiro, e um lote por volta.
 */
export const SQL_COBRANCAS_VENCIDAS = `
  SELECT id, account_id, amount_minor, valid_until
    FROM platform.payment_charges
   WHERE tenant_id = $1 AND provider = $2 AND estado = 'emitida'
     AND order_id IS NOT NULL AND valid_until < $3::timestamptz
   ORDER BY valid_until, id
   LIMIT $4
`;

/**
 * As da conta manual (KAM-401). **Não expira a que teve uma declaração ou uma resposta da loja
 * nas últimas 24 h**: a recusa do dono devolve a transferência a `emitida`, e sem esta espera o
 * minuto seguinte fechava o pedido de quem já pagou. As 24 h são *proposta*, as do F-18.
 */
export const SQL_COBRANCAS_MANUAIS_VENCIDAS = `
  SELECT c.id, c.account_id, c.amount_minor, c.valid_until
    FROM platform.payment_charges c
   WHERE c.tenant_id = $1 AND c.provider = $2 AND c.estado = 'emitida'
     AND c.order_id IS NOT NULL AND c.valid_until < $3::timestamptz
     AND NOT platform.cobranca_manual_em_conversa(c.id)
   ORDER BY c.valid_until, c.id
   LIMIT $4
`;

/** As declarações a que a loja não respondeu em 23 h (KAM-403). Quem decide é a função da base. */
export const SQL_DECLARACOES_POR_RESPONDER = `
  SELECT c.id
    FROM platform.payment_charges c
   WHERE c.tenant_id = $1 AND c.provider = $2 AND c.estado = 'pendente_confirmacao'
     AND c.order_id IS NOT NULL AND platform.confirmacao_manual_por_responder(c.id)
   ORDER BY c.valid_until, c.id
   LIMIT $3
`;

/** Volta a cobrança a por pagar e avisa o cliente. `false` se já não era preciso. */
export const SQL_CONFIRMACAO_SEM_RESPOSTA = `SELECT platform.confirmacao_manual_sem_resposta($1) AS voltou`;

/** Se a loja já confirmou uma parte: o papel do serviço não lê quanto (KAM-403). */
export const SQL_COBRANCA_COM_RECEBIDO = `SELECT platform.cobranca_com_recebido($1) AS ha`;

/**
 * O estado de uma cobrança, relido antes de escrever a expiração. Numa da conta manual, relê também
 * `cobranca_manual_em_conversa`: a KAMBÁ pode ter parado as confirmações a meio da volta (KAM-495).
 */
export const SQL_ESTADO_DA_COBRANCA = `
  SELECT estado, amount_minor, order_id,
         (provider = 'manual' AND platform.cobranca_manual_em_conversa(id)) AS em_conversa
    FROM platform.payment_charges
   WHERE id = $1
`;

/**
 * As cobranças de encomenda que ainda se podem pagar numa loja (KAM-297): o
 * comando do pagamento simulado da *sandbox* paga a única, e recusa se houver
 * zero ou mais do que uma. Só com as colunas que a `0097` dá ao papel do
 * serviço: o `criado_at` não é delas, e o prazo (`valid_until`) diz o mesmo.
 */
export const SQL_COBRANCAS_PAGAVEIS = `
  SELECT id, referencia, amount_minor, estado
    FROM platform.payment_charges
   WHERE tenant_id = $1 AND provider = $2 AND estado = 'emitida'
     AND order_id IS NOT NULL AND referencia IS NOT NULL
     AND valid_until > $3::timestamptz
   ORDER BY valid_until, id
`;

/**
 * O `payment.reference_failed` de uma recusa definitiva (KAM-343, critério 12; decisão A
 * do fundador de 2026-12-13), na transacção do consumo do `order.created` e no contexto
 * do tenant; e a falha técnica (decisão «avaria técnica A»), numa transacção própria
 * depois de o consumo abrir a DLQ. `$1` o tenant, `$2` a encomenda, `$3` o *payload*;
 * o `produtor` é o `application_name` da ligação (`pay`). O `evt_emitir` corre como
 * quem chama: o papel precisa do `INSERT` no *outbox* e no contador (revisão `0103`).
 * Na `v3`, a única com o motivo `falha_tecnica` (revisão `0104`): o `VERSAO_DA_RECUSA` do
 * `consumo.ts`, e um ensaio cruza os dois.
 */
export const SQL_EMITIR_RECUSA = `
  SELECT platform.evt_emitir(
    'payment.reference_failed', 3::smallint, $1::uuid, 'order', $2, $3::jsonb,
    'P0', ARRAY['transacao']::text[]
  ) AS event_id
`;

/** Os nomes que a suite de base de dados exercita, nos dois sentidos. */
export const CADEIAS_DO_PAY = [
  "SQL_ENCOMENDA_A_COBRAR",
  "SQL_CONTA_DA_LOJA",
  "SQL_TECTO_DA_LOJA",
  "SQL_TECTO_MANUAL_DA_LOJA",
  "SQL_COBRANCA_DA_ENCOMENDA",
  "SQL_COBRANCA_POR_ID",
  "SQL_INSERIR_COBRANCA",
  "SQL_COBRANCA_POR_REFERENCIA",
  "SQL_JA_REGISTADO",
  "SQL_SEGREDOS_DA_CONTA",
  "SQL_COBRANCAS_VENCIDAS",
  "SQL_COBRANCAS_MANUAIS_VENCIDAS",
  "SQL_DECLARACOES_POR_RESPONDER",
  "SQL_CONFIRMACAO_SEM_RESPOSTA",
  "SQL_COBRANCA_COM_RECEBIDO",
  "SQL_ESTADO_DA_COBRANCA",
  "SQL_COBRANCAS_PAGAVEIS",
  "SQL_EMITIR_RECUSA",
] as const;
