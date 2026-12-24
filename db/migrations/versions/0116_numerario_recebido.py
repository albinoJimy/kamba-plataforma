"""Numerario recebido: a funcao numerario_receber (KAM-401).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## Porque e que a `manual_confirmar` nao chega

A `0032` so confirma uma cobranca que o cliente declarou paga: e da declaracao que ela le
quem o cliente e. Uma transferencia comeca pelo cliente; **o numerario comeca por quem o
recebe**, e exigir o «paguei» de quem acabou de pagar ao balcao era inventar uma mensagem. A
`numerario_receber` le o cliente na encomenda, e corre as mesmas portas, pela mesma ordem:
M-1 (quem), M-4 (o valor), M-3 (as janelas) e M-5 (a segunda aprovacao).

## O que cada decisao faz a cobranca

```text
confirma         escreve a fase e o pagamento_confirmado: `paga`
exige_segunda    `emitida` passa a `pendente_confirmacao`: o dinheiro ja esta na loja, e a
retem            cobranca deixa de expirar e de se trocar por outro meio
rejeita          escreve a fase, e a cobranca fica como estava: um engano no valor corrige-se
                 com outra mensagem, sem pedir nada ao cliente
```

So `metodo = 'cod'`, e so de `emitida` ou de `pendente_confirmacao`. Uma cobranca paga,
expirada ou cancelada recusa: duas confirmacoes do mesmo dinheiro dao um pagamento.

## A janela por contacto

A `manual_janela` conta as cobrancas que o contacto **declarou**. Aqui contam-se as que a
base confirmou de encomendas dele, com ou sem declaracao, que as inclui.

## O `downgrade`

Larga a funcao, e recusa enquanto houver uma cobranca `cod` em `pendente_confirmacao` sem
declaracao do cliente: sem ela, nenhuma funcao da `0032` a confirma nem a devolve. **Desliga-se
antes** a `KAMBA_NUMERARIO`.
"""

from __future__ import annotations

from alembic import op

revision = "0116"
down_revision = "0115"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao chama a funcao.
fase = "expand"

ASSINATURA = "platform.numerario_receber(uuid, uuid, text, bigint)"
EM_CONVERSA = "platform.cobranca_manual_em_conversa(uuid)"
TABELAS_DA_GUARDA = ("platform.payment_charges", "platform.manual_confirmations")


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION platform.numerario_receber(
          p_charge_id uuid,
          p_actor_contact_id uuid,
          p_canal_msg_id text,
          p_valor_declarado_minor bigint)
        RETURNS TABLE (
          confirmacao_id uuid, event_id bigint, estado_novo text,
          decisao text, motivo text, valor_bate boolean, sinal_id bigint,
          repetida boolean)
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_charge    platform.payment_charges;
          v_existente platform.manual_confirmations;
          v_conf      platform.payment_confirmers;
          v_cliente   uuid;
          v_primeira  uuid;
          v_bate      boolean;
          v_decisao   text;
          v_motivo    text;
          v_fase      text;
          v_tecto     bigint;
          v_janela    record;
          v_contagem  bigint;
          v_id        uuid;
          v_sinal     bigint;
          v_event     bigint;
          v_estado    text;
        BEGIN
          IF p_actor_contact_id IS NULL OR p_canal_msg_id IS NULL
             OR p_valor_declarado_minor IS NULL THEN
            RAISE EXCEPTION
              'numerario_receber: sem actor (%), sem canal_msg_id (%) ou sem valor '
              '(%) nao ha acto humano para auditar (M-6)',
              p_actor_contact_id, p_canal_msg_id, p_valor_declarado_minor
              USING ERRCODE = 'check_violation';
          END IF;

          SELECT * INTO v_charge FROM platform.payment_charges
            WHERE id = p_charge_id FOR UPDATE;
          IF NOT FOUND THEN
            RAISE EXCEPTION
              'numerario_receber: a cobranca % nao existe ou nao e visivel no '
              'contexto desta transaccao (RLS)', p_charge_id
              USING ERRCODE = 'check_violation';
          END IF;
          IF v_charge.metodo IS DISTINCT FROM 'cod' THEN
            RAISE EXCEPTION
              'numerario_receber: a cobranca % nao e em numerario (metodo %)',
              p_charge_id, v_charge.metodo
              USING ERRCODE = 'check_violation';
          END IF;

          -- A mesma mensagem da a decisao que ficou gravada, como na 0032.
          SELECT * INTO v_existente FROM platform.manual_confirmations
            WHERE charge_id = p_charge_id AND canal_msg_id = p_canal_msg_id;
          IF FOUND THEN
            IF v_existente.decisao IS NULL THEN
              RAISE EXCEPTION
                'numerario_receber: o canal_msg_id % desta cobranca pertence a '
                'fase %, que nao e uma confirmacao', p_canal_msg_id, v_existente.fase
                USING ERRCODE = 'check_violation';
            END IF;
            RETURN QUERY SELECT
              v_existente.id, NULL::bigint, v_charge.estado,
              v_existente.decisao, v_existente.motivo, v_existente.valor_bate,
              NULL::bigint, true;
            RETURN;
          END IF;

          IF v_charge.estado NOT IN ('emitida', 'pendente_confirmacao') THEN
            RAISE EXCEPTION
              'numerario_receber: a cobranca % esta em % e ja nao espera '
              'pagamento', p_charge_id, v_charge.estado
              USING ERRCODE = 'check_violation';
          END IF;

          SELECT o.contact_id INTO v_cliente FROM platform.orders_mirror o
            WHERE o.tenant_id = v_charge.tenant_id AND o.id = v_charge.order_id;
          IF v_cliente IS NULL THEN
            RAISE EXCEPTION
              'numerario_receber: a encomenda da cobranca % nao diz quem e o '
              'cliente, e a guarda do M-1 nao pode correr', p_charge_id
              USING ERRCODE = 'check_violation';
          END IF;

          -- A primeira aprovacao, so da ronda a correr: a omissao do dono (F-18)
          -- fecha a anterior.
          SELECT m.actor_contact_id INTO v_primeira
            FROM platform.manual_confirmations m
            WHERE m.charge_id = p_charge_id AND m.fase = 'confirmacao'
              AND m.decisao = 'exige_segunda' AND m.valor_bate
              AND NOT EXISTS (
                SELECT 1 FROM platform.manual_confirmations r
                 WHERE r.charge_id = p_charge_id AND r.fase = 'rejeicao'
                   AND r.motivo = 'silencio_do_dono' AND r.criado_at >= m.criado_at)
            ORDER BY m.criado_at, m.id LIMIT 1;

          v_bate := (p_valor_declarado_minor = v_charge.amount_minor);

          SELECT * INTO v_conf FROM platform.payment_confirmers
            WHERE tenant_id = v_charge.tenant_id AND contact_id = p_actor_contact_id;
          -- O cliente primeiro, mesmo que esteja na tabela de confirmadores; e
          -- tambem quem declarou o pagamento, se nao foi o da encomenda.
          IF p_actor_contact_id = v_cliente OR EXISTS (
               SELECT 1 FROM platform.manual_confirmations d
                WHERE d.charge_id = p_charge_id AND d.fase = 'declaracao_cliente'
                  AND d.actor_contact_id = p_actor_contact_id) THEN
            v_decisao := 'rejeita'; v_motivo := 'cliente_nao_confirma';
          ELSIF v_conf.ativo IS NOT TRUE THEN
            v_decisao := 'rejeita'; v_motivo := 'sem_confirmador';
          ELSIF v_primeira = p_actor_contact_id THEN
            v_decisao := 'rejeita'; v_motivo := 'mesmo_confirmador';
          ELSIF v_primeira IS NOT NULL AND NOT v_conf.pode_segunda_aprovacao THEN
            v_decisao := 'rejeita'; v_motivo := 'sem_segunda_aprovacao';
          ELSIF NOT v_bate THEN
            v_decisao := 'rejeita'; v_motivo := 'valor_nao_bate';
          ELSE
            SELECT * INTO v_janela FROM platform.manual_janela(
              v_charge.tenant_id, v_cliente, now());
            SELECT count(DISTINCT m.charge_id) INTO v_contagem
              FROM platform.manual_confirmations m
              JOIN platform.payment_charges c
                ON c.tenant_id = m.tenant_id AND c.id = m.charge_id
              JOIN platform.orders_mirror o
                ON o.tenant_id = c.tenant_id AND o.id = c.order_id
             WHERE m.tenant_id = v_charge.tenant_id AND o.contact_id = v_cliente
               AND m.decisao = 'confirma' AND m.valor_bate
               AND m.criado_at > now() - interval '24 hours';
            v_tecto := platform.ten_tecto(
              v_charge.tenant_id, 'manual_dupla_acima_minor');
            -- `NULL` nega, nos tres tectos, como na 0032.
            IF v_janela.tecto_diario_minor IS NULL
               OR v_janela.soma_do_dia_minor + v_charge.amount_minor
                  > v_janela.tecto_diario_minor THEN
              v_decisao := 'retem'; v_motivo := 'limite_diario';
            ELSIF v_janela.tecto_do_contacto IS NULL
               OR v_contagem + 1 > v_janela.tecto_do_contacto THEN
              v_decisao := 'retem'; v_motivo := 'limite_por_contacto';
            ELSIF v_primeira IS NULL
               AND (v_tecto IS NULL OR v_charge.amount_minor > v_tecto) THEN
              v_decisao := 'exige_segunda';
            ELSE
              v_decisao := 'confirma';
            END IF;
          END IF;

          v_fase := CASE
            WHEN v_decisao = 'rejeita' THEN 'rejeicao'
            WHEN v_decisao = 'confirma' AND v_primeira IS NOT NULL
              THEN 'segunda_aprovacao'
            ELSE 'confirmacao' END;

          INSERT INTO platform.manual_confirmations (
              tenant_id, charge_id, fase, actor_contact_id, canal_msg_id,
              valor_declarado_minor, valor_bate, motivo, decisao)
            VALUES (
              v_charge.tenant_id, p_charge_id, v_fase, p_actor_contact_id,
              p_canal_msg_id, p_valor_declarado_minor, v_bate, v_motivo, v_decisao)
            RETURNING id INTO v_id;

          IF v_decisao = 'retem' THEN
            INSERT INTO platform.fraud_signals (
                tenant_id, contact_id, charge_id, regra, severidade, accao, detalhe)
              VALUES (
                v_charge.tenant_id, v_cliente, p_charge_id,
                CASE v_motivo WHEN 'limite_diario' THEN 'manual_limite_diario'
                  ELSE 'manual_limite_por_contacto_24h' END,
                3, 'reter_confirmacao',
                jsonb_build_object(
                  'confirmacao_id', v_id, 'motivo', v_motivo,
                  'soma_do_dia_minor', v_janela.soma_do_dia_minor,
                  'tecto_diario_minor', v_janela.tecto_diario_minor,
                  'confirmacoes_do_contacto', v_contagem,
                  'tecto_do_contacto', v_janela.tecto_do_contacto))
              RETURNING id INTO v_sinal;
          END IF;

          -- Cada tentativa fica no ledger, tambem a recusada, e nenhuma destas
          -- move a cobranca.
          SELECT a.event_id, a.estado_novo INTO v_event, v_estado
            FROM platform.append_payment_event(
              p_charge_id => p_charge_id,
              p_tipo_evento => 'confirmacao_manual_registada',
              p_account_id => v_charge.account_id,
              p_valor_minor => p_valor_declarado_minor,
              p_authn_method => 'manual',
              p_authn_ok => coalesce(v_motivo, '') NOT IN (
                'cliente_nao_confirma', 'sem_confirmador', 'sem_segunda_aprovacao'),
              p_decisao => CASE v_decisao
                WHEN 'rejeita' THEN 'rejeitada' ELSE 'informativo' END,
              p_motivo => coalesce(v_motivo, v_decisao),
              p_actor_kind => 'dono',
              p_actor_id => p_actor_contact_id,
              p_payload => jsonb_build_object(
                'confirmacao_id', v_id, 'fase', v_fase, 'decisao', v_decisao,
                'valor_bate', v_bate)) a;

          IF v_decisao = 'confirma' THEN
            SELECT a.event_id, a.estado_novo INTO v_event, v_estado
              FROM platform.append_payment_event(
                p_charge_id => p_charge_id,
                p_tipo_evento => 'pagamento_confirmado',
                p_account_id => v_charge.account_id,
                p_valor_minor => v_charge.amount_minor,
                p_authn_method => 'manual',
                p_authn_ok => true,
                p_decisao => 'aceite',
                p_motivo => NULL,
                p_actor_kind => 'dono',
                p_actor_id => p_actor_contact_id,
                p_payload => jsonb_build_object(
                  'confirmacao_id', v_id, 'fase', v_fase)) a;
          ELSIF v_decisao <> 'rejeita' AND v_charge.estado = 'emitida' THEN
            SELECT a.event_id, a.estado_novo INTO v_event, v_estado
              FROM platform.append_payment_event(
                p_charge_id => p_charge_id,
                p_tipo_evento => 'confirmacao_manual_pedida',
                p_account_id => v_charge.account_id,
                p_valor_minor => v_charge.amount_minor,
                p_authn_method => 'manual',
                p_authn_ok => true,
                p_decisao => 'informativo',
                p_motivo => 'numerario_recebido_por_concluir',
                p_actor_kind => 'dono',
                p_actor_id => p_actor_contact_id,
                p_payload => jsonb_build_object(
                  'confirmacao_id', v_id, 'fase', v_fase)) a;
          END IF;

          RETURN QUERY SELECT
            v_id, v_event, v_estado, v_decisao, v_motivo, v_bate, v_sinal, false;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {ASSINATURA} IS "
        "'O dono diz que recebeu o dinheiro de uma cobranca em numerario, com o valor "
        "(KAM-401; docs/tecnica/04 secao 4.2). As portas da manual_confirmar pela mesma "
        "ordem (M-1, M-4, M-3, M-5), sem declaracao do cliente: o cliente le-se na "
        "encomenda. So metodo cod. SECURITY DEFINER porque escreve em "
        "manual_confirmations, onde nenhum papel de aplicacao tem INSERT.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {ASSINATURA} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {ASSINATURA} TO kamba_app")
    # O `pay` nao expira a cobranca que a loja acabou de recusar. Pergunta por uma funcao que so
    # diz sim ou nao: o papel dele continua sem ler o ledger por cobranca (0097) nem quem
    # confirma. A RLS vale na mesma, porque as tabelas tem FORCE.
    op.execute(
        """
        CREATE FUNCTION platform.cobranca_manual_em_conversa(p_charge_id uuid)
        RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $func$
          SELECT EXISTS (
            SELECT 1 FROM platform.manual_confirmations m
             WHERE m.charge_id = p_charge_id
               AND m.criado_at > now() - interval '24 hours')
        $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {EM_CONVERSA} IS "
        "'Se o cliente declarou ou a loja respondeu nas ultimas 24 h (KAM-401): o pay nao "
        "expira essa cobranca. SECURITY DEFINER para devolver so um booleano ao papel dele, "
        "que nao le a manual_confirmations.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {EM_CONVERSA} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {EM_CONVERSA} TO kamba_pay_encomendas")


def downgrade() -> None:
    # Com o `FORCE`, o dono ve zero linhas e a guarda passava sempre (KAM-050).
    for tabela in TABELAS_DA_GUARDA:
        op.execute(f"ALTER TABLE {tabela} NO FORCE ROW LEVEL SECURITY")
    presas = (
        op.get_bind()
        .exec_driver_sql(
            """
            SELECT count(*) FROM platform.payment_charges c
             WHERE c.metodo = 'cod' AND c.estado = 'pendente_confirmacao'
               AND NOT EXISTS (
                 SELECT 1 FROM platform.manual_confirmations m
                  WHERE m.charge_id = c.id AND m.fase = 'declaracao_cliente')
            """
        )
        .scalar_one()
    )
    for tabela in TABELAS_DA_GUARDA:
        op.execute(f"ALTER TABLE {tabela} FORCE ROW LEVEL SECURITY")
    if presas:
        raise RuntimeError(
            f"downgrade da 0116 recusado: ha {presas} cobranca(s) com numerario recebido por "
            "concluir, que so a numerario_receber sabe fechar. Conclua-as antes de descer."
        )
    op.execute(f"DROP FUNCTION {EM_CONVERSA}")
    op.execute(f"DROP FUNCTION {ASSINATURA}")
