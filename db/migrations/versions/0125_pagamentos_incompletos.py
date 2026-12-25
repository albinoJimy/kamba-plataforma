"""Pagamento recusado, parcial, sem resposta e tardio na conta manual (KAM-403).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## Porque nao ha estados novos na `payment_charges`

Uma cobranca recusada ou parcial **continua por pagar**: expira, muda de meio e confirma-se
como uma `emitida`. Um estado novo pedia arestas novas a cada uma dessas funcoes, e a que
faltasse prendia a encomenda. O que aconteceu ja esta escrito na `manual_confirmations`, que
e so de acrescentar: a `cobranca_situacao` le-o, e e a unica leitura.

```text
em_processamento  `emitida`, sem nada que diga outra coisa
em_verificacao    `pendente_confirmacao`: o cliente disse que pagou, ou falta a segunda pessoa
recusado          a loja disse que nao recebeu
sem_resposta      a loja nao respondeu em 23 h: a janela do WhatsApp do cliente fecha as 24
parcial           a loja recebeu uma parte
expirado          passou o prazo; o que se recebeu fica por devolver
```

## `pagamento_manual_receber`

A `numerario_receber` da `0117` para os dois meios da conta manual, com as mesmas portas e pela
mesma ordem: M-1 (quem), M-4 (o valor), M-3 (as janelas) e M-5 (a segunda aprovacao). Compara
com **o que falta**, e nao com o total. O que muda e o valor que nao bate:

```text
a primeira vez        nada se move, e a loja ouve que escreva outra vez
a mesma mensagem      menos do que falta: fica `parcial`, e o cliente ouve o que falta
outra vez, em 24 h    mais do que falta: paga, e o que sobra abre um caso de devolucao (KAM-404)
```

Repetir e o que separa um engano de um valor que chegou mesmo assim. A soma do que se recebeu
nunca passa o dobro do total: dai para cima e um engano na escrita. A segunda pessoa
diz o valor que a primeira disse.

Uma cobranca `expirada` ainda se confirma, durante sete dias e so pelo valor inteiro: quem
pagou no prazo e o ouviu tarde e um pagamento tardio (KAM-050), e o COM decide se ainda ha
stock. Acima do limiar das duas pessoas nao, porque ja nao ha onde a cobranca espere.

## `pagamento_manual_recusar` e `confirmacao_manual_sem_resposta`

A primeira e a loja a dizer que o dinheiro nao chegou. A segunda e a
`manual_expirar_confirmacao` da `0032`, que ninguem chamava, com o aviso ao cliente. Nao corre
quando a loja ja confirmou e falta outra pessoa, nem quando um limite reteve o pagamento.

## O `downgrade`

**Recusa** se ha pagamentos parciais: o dinheiro que a loja ja recebeu so esta neles.
**Desliga-se antes** a `KAMBA_PAGAMENTOS_INCOMPLETOS`.
"""

from __future__ import annotations

from alembic import op

revision = "0125"
down_revision = "0124"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao chama as funcoes nem escreve a decisao nova.
fase = "expand"

CONFIRMACOES = "platform.manual_confirmations"
DECISOES_DA_0032 = "'confirma', 'exige_segunda', 'retem', 'rejeita'"
DECISOES = "'confirma', 'exige_segunda', 'retem', 'rejeita', 'parcial'"

SITUACAO = "platform.cobranca_situacao(uuid)"
RECEBER = "platform.pagamento_manual_receber(uuid, uuid, text, bigint)"
RECUSAR = "platform.pagamento_manual_recusar(uuid, uuid, text)"
SEM_RESPOSTA = "platform.confirmacao_manual_sem_resposta(uuid)"
POR_RESPONDER = "platform.confirmacao_manual_por_responder(uuid)"
COM_RECEBIDO = "platform.cobranca_com_recebido(uuid)"

#: O que o AGR passa a receber: `(consumer, tipo, versao_max, finalidade, exige_ordem)`, na forma
#: da `0052`. E a subscricao nova do `registry/vendedor.yaml`.
LINHAS = (("agr_vendedor", "payment.not_completed", "1", "transacao", "true"),)


def upgrade() -> None:
    _decisao(DECISOES)
    op.execute(
        f"COMMENT ON COLUMN {CONFIRMACOES}.valor_bate IS "
        "'O desafio do valor do M-4: o valor declarado e o que falta pagar, sem tolerancia. Desde o "
        "KAM-403 e tambem verdadeiro num valor acima do que falta, dito duas vezes pela mesma pessoa: "
        "o que sobra abre um caso de devolucao. Nulo na declaracao_cliente, que nao tem valor.'"
    )
    _situacao()
    _receber()
    _recusar()
    _omissao()
    _recebido()
    for consumer, tipo, versao_max, finalidade, exige_ordem in LINHAS:
        op.execute(
            f"""
            INSERT INTO platform.evt_subscricoes
                   (consumer, tipo, versao_max, finalidade, exige_ordem, activo)
            VALUES ('{consumer}', '{tipo}', {versao_max}, '{finalidade}', {exige_ordem}, true)
            """
        )


def _decisao(decisoes: str) -> None:
    op.execute(f"ALTER TABLE {CONFIRMACOES} DROP CONSTRAINT manual_confirmations_decisao_ck")
    op.execute(
        f"ALTER TABLE {CONFIRMACOES} ADD CONSTRAINT manual_confirmations_decisao_ck "
        f"CHECK (decisao IN ({decisoes}))"
    )


def _situacao() -> None:
    op.execute(
        """
        CREATE FUNCTION platform.cobranca_situacao(p_charge_id uuid)
        RETURNS TABLE (
          situacao text, recebido_minor bigint, falta_minor bigint, tentar_ate timestamptz)
        LANGUAGE sql STABLE SECURITY INVOKER
        SET search_path = pg_catalog, platform
        AS $func$
          SELECT CASE
                   WHEN c.estado = 'expirada' THEN 'expirado'
                   WHEN c.estado = 'pendente_confirmacao' THEN 'em_verificacao'
                   WHEN u.motivo = 'nao_recebido' THEN 'recusado'
                   WHEN u.motivo = 'silencio_do_dono' THEN 'sem_resposta'
                   WHEN r.recebido > 0 THEN 'parcial'
                   ELSE 'em_processamento' END,
                 r.recebido,
                 c.amount_minor - r.recebido,
                 -- O `pay` nao expira nas 24 h a seguir a uma mensagem do cliente ou da loja.
                 greatest(c.valid_until, r.ultima + interval '24 hours')
            FROM platform.payment_charges c
            CROSS JOIN LATERAL (
              SELECT coalesce(sum(m.valor_declarado_minor)
                       FILTER (WHERE m.decisao = 'parcial'), 0)::bigint AS recebido,
                     max(m.criado_at) AS ultima
                FROM platform.manual_confirmations m
               WHERE m.tenant_id = c.tenant_id AND m.charge_id = c.id) r
            LEFT JOIN LATERAL (
              SELECT m.motivo
                FROM platform.manual_confirmations m
               WHERE m.tenant_id = c.tenant_id AND m.charge_id = c.id
                 AND (m.fase = 'declaracao_cliente' OR m.decisao = 'parcial'
                      OR m.motivo IN ('nao_recebido', 'silencio_do_dono'))
               ORDER BY m.criado_at DESC, m.id DESC LIMIT 1) u ON true
           WHERE c.id = p_charge_id
             AND c.estado IN ('emitida', 'pendente_confirmacao', 'expirada')
        $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {SITUACAO} IS "
        "'Em que ponto esta um pagamento por concluir (KAM-403), lido do estado da cobranca e da "
        "manual_confirmations. Sem linha, ja nao esta por concluir. SECURITY INVOKER: a RLS de quem "
        "chama continua a valer.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {SITUACAO} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {SITUACAO} TO kamba_app")


def _receber() -> None:
    op.execute(
        """
        CREATE FUNCTION platform.pagamento_manual_receber(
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
          v_primeira  platform.manual_confirmations;
          v_conf      platform.payment_confirmers;
          v_cliente   uuid;
          v_recebido  bigint;
          v_parcial_em timestamptz;
          v_falta     bigint;
          v_outra_vez boolean;
          v_mesma_parte boolean;
          v_tardia    boolean;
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
              'pagamento_manual_receber: sem actor (%), sem canal_msg_id (%) ou sem '
              'valor (%) nao ha acto humano para auditar (M-6)',
              p_actor_contact_id, p_canal_msg_id, p_valor_declarado_minor
              USING ERRCODE = 'check_violation';
          END IF;

          SELECT * INTO v_charge FROM platform.payment_charges
            WHERE id = p_charge_id FOR UPDATE;
          IF NOT FOUND THEN
            RAISE EXCEPTION
              'pagamento_manual_receber: a cobranca % nao existe ou nao e visivel no '
              'contexto desta transaccao (RLS)', p_charge_id
              USING ERRCODE = 'check_violation';
          END IF;
          IF v_charge.provider IS DISTINCT FROM 'manual' THEN
            RAISE EXCEPTION
              'pagamento_manual_receber: a cobranca % nao e da conta manual (%)',
              p_charge_id, v_charge.provider
              USING ERRCODE = 'check_violation';
          END IF;

          -- A mesma mensagem da a decisao que ficou gravada, como na 0032.
          SELECT * INTO v_existente FROM platform.manual_confirmations m
            WHERE m.charge_id = p_charge_id AND m.canal_msg_id = p_canal_msg_id;
          IF FOUND THEN
            IF v_existente.decisao IS NULL THEN
              RAISE EXCEPTION
                'pagamento_manual_receber: o canal_msg_id % desta cobranca pertence a '
                'fase %, que nao e uma confirmacao', p_canal_msg_id, v_existente.fase
                USING ERRCODE = 'check_violation';
            END IF;
            RETURN QUERY SELECT
              v_existente.id, NULL::bigint, v_charge.estado,
              v_existente.decisao, v_existente.motivo, v_existente.valor_bate,
              NULL::bigint, true;
            RETURN;
          END IF;

          SELECT coalesce(sum(m.valor_declarado_minor), 0), max(m.criado_at)
            INTO v_recebido, v_parcial_em
            FROM platform.manual_confirmations m
            WHERE m.charge_id = p_charge_id AND m.decisao = 'parcial';
          v_falta := v_charge.amount_minor - v_recebido;

          v_tardia := v_charge.estado = 'expirada';
          IF v_tardia AND (
               v_charge.valid_until < now() - interval '7 days'
               OR v_recebido > 0
               OR EXISTS (
                 SELECT 1 FROM platform.payment_charges o
                  WHERE o.tenant_id = v_charge.tenant_id AND o.order_id = v_charge.order_id
                    AND o.id <> v_charge.id AND o.estado NOT IN ('expirada', 'cancelada'))
             ) OR v_charge.estado NOT IN ('emitida', 'pendente_confirmacao', 'expirada') THEN
            RAISE EXCEPTION
              'pagamento_manual_receber: a cobranca % esta em % e ja nao espera '
              'pagamento', p_charge_id, v_charge.estado
              USING ERRCODE = 'check_violation';
          END IF;

          SELECT o.contact_id INTO v_cliente FROM platform.orders_mirror o
            WHERE o.tenant_id = v_charge.tenant_id AND o.id = v_charge.order_id;
          IF v_cliente IS NULL THEN
            RAISE EXCEPTION
              'pagamento_manual_receber: a encomenda da cobranca % nao diz quem e o '
              'cliente, e a guarda do M-1 nao pode correr', p_charge_id
              USING ERRCODE = 'check_violation';
          END IF;

          -- A primeira aprovacao, so da ronda a correr: fecham a anterior uma declaracao
          -- nova, uma parte registada, a recusa da loja, o silencio dela, e a recusa de um retido
          -- pelas operacoes (KAM-433). A ultima, porque quem
          -- a deu pode te-la corrigido.
          SELECT m.* INTO v_primeira
            FROM platform.manual_confirmations m
            WHERE m.charge_id = p_charge_id AND m.fase = 'confirmacao'
              AND m.decisao = 'exige_segunda' AND m.valor_bate
              AND NOT EXISTS (
                SELECT 1 FROM platform.manual_confirmations r
                 WHERE r.charge_id = p_charge_id
                   AND ((r.fase = 'declaracao_cliente' AND r.criado_at > m.criado_at)
                        OR ((r.decisao = 'parcial'
                             OR r.motivo IN (
                               'silencio_do_dono', 'nao_recebido', 'recusado_pela_kamba'))
                            AND r.criado_at >= m.criado_at)))
            ORDER BY m.criado_at DESC, m.id DESC LIMIT 1;
          -- Quem deu a primeira e escreve outro valor corrige-se: decide-se de novo, e continua
          -- a faltar outra pessoa.
          IF v_primeira.actor_contact_id = p_actor_contact_id
             AND p_valor_declarado_minor <> v_primeira.valor_declarado_minor THEN
            v_primeira := NULL;
          END IF;

          -- O mesmo valor, da mesma pessoa, que ja tinha sido recusado por nao bater.
          SELECT EXISTS (
            SELECT 1 FROM platform.manual_confirmations m
             WHERE m.charge_id = p_charge_id
               AND m.actor_contact_id = p_actor_contact_id
               AND m.motivo = 'valor_nao_bate'
               AND m.valor_declarado_minor = p_valor_declarado_minor
               AND m.criado_at > now() - interval '24 hours'
               AND m.criado_at > coalesce(v_parcial_em, '-infinity'))
            INTO v_outra_vez;
          -- O valor da ultima parte, sem o cliente ter dito que pagou mais: pode ser insistencia, e
          -- com metade paga era tambem o que falta. Pede-se outra vez, como a um engano.
          SELECT EXISTS (
            SELECT 1 FROM platform.manual_confirmations m
             WHERE m.charge_id = p_charge_id AND m.decisao = 'parcial'
               AND m.criado_at = v_parcial_em
               AND m.valor_declarado_minor = p_valor_declarado_minor)
            AND NOT EXISTS (
            SELECT 1 FROM platform.manual_confirmations d
             WHERE d.charge_id = p_charge_id AND d.fase = 'declaracao_cliente'
               AND d.criado_at > v_parcial_em)
            INTO v_mesma_parte;

          IF v_primeira.id IS NOT NULL THEN
            v_bate := p_valor_declarado_minor = v_primeira.valor_declarado_minor;
          ELSIF v_mesma_parte AND NOT v_outra_vez THEN
            v_bate := false;
          ELSE
            v_bate := p_valor_declarado_minor = v_falta
              OR (NOT v_tardia AND v_outra_vez AND p_valor_declarado_minor > v_falta
                  AND v_recebido + p_valor_declarado_minor <= 2 * v_charge.amount_minor);
          END IF;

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
          ELSIF v_primeira.actor_contact_id = p_actor_contact_id THEN
            v_decisao := 'rejeita'; v_motivo := 'mesmo_confirmador';
          ELSIF v_primeira.id IS NOT NULL AND NOT v_conf.pode_segunda_aprovacao THEN
            v_decisao := 'rejeita'; v_motivo := 'sem_segunda_aprovacao';
          ELSIF NOT v_bate AND v_outra_vez AND NOT v_tardia AND v_primeira.id IS NULL
                AND p_valor_declarado_minor > 0 AND p_valor_declarado_minor < v_falta THEN
            v_decisao := 'parcial';
          ELSIF NOT v_bate THEN
            v_decisao := 'rejeita';
            -- Acima do dobro nunca se aceita, e insistir nao muda nada: diz-se ao dono.
            v_motivo := CASE
              WHEN v_primeira.id IS NULL AND NOT v_tardia
                   AND v_recebido + p_valor_declarado_minor > 2 * v_charge.amount_minor
                THEN 'valor_acima_do_dobro'
              ELSE 'valor_nao_bate' END;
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
            ELSIF v_primeira.id IS NULL
               AND (v_tecto IS NULL OR v_charge.amount_minor > v_tecto) THEN
              IF v_tardia THEN
                v_decisao := 'rejeita'; v_motivo := 'fora_do_prazo';
              ELSE
                v_decisao := 'exige_segunda';
              END IF;
            ELSE
              v_decisao := 'confirma';
            END IF;
          END IF;

          v_fase := CASE
            WHEN v_decisao = 'rejeita' THEN 'rejeicao'
            WHEN v_decisao = 'confirma' AND v_primeira.id IS NOT NULL
              THEN 'segunda_aprovacao'
            ELSE 'confirmacao' END;

          INSERT INTO platform.manual_confirmations (
              tenant_id, charge_id, fase, actor_contact_id, canal_msg_id,
              valor_declarado_minor, valor_bate, motivo, decisao, criado_at)
            VALUES (
              v_charge.tenant_id, p_charge_id, v_fase, p_actor_contact_id,
              p_canal_msg_id, p_valor_declarado_minor, v_bate, v_motivo, v_decisao,
              -- O `now()` e o inicio da transaccao, que pode ter esperado pela tranca: a ordem das
              -- fases e a de quem a teve.
              clock_timestamp())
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
            IF p_valor_declarado_minor > v_falta THEN
              PERFORM platform.evt_emitir(
                'order.refund_requested', 1::smallint, v_charge.tenant_id, 'order',
                v_charge.order_id::text,
                jsonb_build_object(
                  'order_id', v_charge.order_id, 'motivo', 'pagamento_duplicado',
                  'valor_minor', p_valor_declarado_minor - v_falta,
                  'currency', v_charge.currency));
            END IF;
          ELSIF v_decisao = 'parcial' THEN
            IF v_charge.estado = 'pendente_confirmacao' THEN
              SELECT a.event_id, a.estado_novo INTO v_event, v_estado
                FROM platform.append_payment_event(
                  p_charge_id => p_charge_id,
                  p_tipo_evento => 'confirmacao_manual_rejeitada',
                  p_account_id => v_charge.account_id,
                  p_valor_minor => p_valor_declarado_minor,
                  p_authn_method => 'manual',
                  p_authn_ok => true,
                  p_decisao => 'rejeitada',
                  p_motivo => 'valor_parcial',
                  p_actor_kind => 'dono',
                  p_actor_id => p_actor_contact_id,
                  p_payload => jsonb_build_object(
                    'confirmacao_id', v_id, 'fase', v_fase)) a;
            END IF;
            PERFORM platform.evt_emitir(
              'payment.not_completed', 1::smallint, v_charge.tenant_id, 'order',
              v_charge.order_id::text,
              jsonb_build_object('order_id', v_charge.order_id, 'desfecho', 'parcial'));
          ELSIF v_decisao IN ('exige_segunda', 'retem') AND v_charge.estado = 'emitida' THEN
            SELECT a.event_id, a.estado_novo INTO v_event, v_estado
              FROM platform.append_payment_event(
                p_charge_id => p_charge_id,
                p_tipo_evento => 'confirmacao_manual_pedida',
                p_account_id => v_charge.account_id,
                p_valor_minor => v_charge.amount_minor,
                p_authn_method => 'manual',
                p_authn_ok => true,
                p_decisao => 'informativo',
                p_motivo => 'recebido_por_concluir',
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
        f"COMMENT ON FUNCTION {RECEBER} IS "
        "'A loja diz quanto recebeu numa cobranca da conta manual (KAM-403). As portas da "
        "numerario_receber pela mesma ordem (M-1, M-4, M-3, M-5), sobre o que falta pagar. Um valor "
        "que nao bate, dito outra vez pela mesma pessoa, fica parcial ou paga com sobra. SECURITY "
        "DEFINER porque escreve em manual_confirmations, onde nenhum papel de aplicacao tem INSERT.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {RECEBER} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {RECEBER} TO kamba_app")


def _recusar() -> None:
    op.execute(
        """
        CREATE FUNCTION platform.pagamento_manual_recusar(
          p_charge_id uuid,
          p_actor_contact_id uuid,
          p_canal_msg_id text)
        RETURNS TABLE (recusada boolean, repetida boolean)
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_charge  platform.payment_charges;
          v_cliente uuid;
          v_id      uuid;
          v_em_silencio boolean;
        BEGIN
          IF p_actor_contact_id IS NULL OR p_canal_msg_id IS NULL THEN
            RAISE EXCEPTION
              'pagamento_manual_recusar: sem actor (%) ou sem canal_msg_id (%) nao ha '
              'acto humano para auditar (M-6)', p_actor_contact_id, p_canal_msg_id
              USING ERRCODE = 'check_violation';
          END IF;
          SELECT * INTO v_charge FROM platform.payment_charges
            WHERE id = p_charge_id AND provider = 'manual' FOR UPDATE;
          IF NOT FOUND THEN
            RAISE EXCEPTION
              'pagamento_manual_recusar: a cobranca % nao e da conta manual, nao existe '
              'ou nao e visivel no contexto desta transaccao (RLS)', p_charge_id
              USING ERRCODE = 'check_violation';
          END IF;
          IF EXISTS (SELECT 1 FROM platform.manual_confirmations m
                      WHERE m.charge_id = p_charge_id AND m.canal_msg_id = p_canal_msg_id
                        AND m.motivo = 'nao_recebido') THEN
            RETURN QUERY SELECT true, true;
            RETURN;
          END IF;
          SELECT o.contact_id INTO v_cliente FROM platform.orders_mirror o
            WHERE o.tenant_id = v_charge.tenant_id AND o.id = v_charge.order_id;
          -- So ha o que recusar quando alguem disse que pagou, e a loja pode responder tarde; e
          -- quem recusa e quem confirma.
          v_em_silencio := v_charge.estado = 'emitida' AND coalesce(
            (SELECT s.situacao = 'sem_resposta'
               FROM platform.cobranca_situacao(p_charge_id) s), false);
          IF NOT (v_charge.estado = 'pendente_confirmacao' OR v_em_silencio)
             OR p_actor_contact_id IS NOT DISTINCT FROM v_cliente
             OR EXISTS (SELECT 1 FROM platform.manual_confirmations d
                         WHERE d.charge_id = p_charge_id AND d.fase = 'declaracao_cliente'
                           AND d.actor_contact_id = p_actor_contact_id)
             OR NOT EXISTS (SELECT 1 FROM platform.payment_confirmers p
                             WHERE p.tenant_id = v_charge.tenant_id
                               AND p.contact_id = p_actor_contact_id AND p.ativo) THEN
            RETURN QUERY SELECT false, false;
            RETURN;
          END IF;

          INSERT INTO platform.manual_confirmations (
              tenant_id, charge_id, fase, actor_contact_id, canal_msg_id,
              valor_bate, motivo, decisao, criado_at)
            VALUES (
              v_charge.tenant_id, p_charge_id, 'rejeicao', p_actor_contact_id,
              p_canal_msg_id, false, 'nao_recebido', 'rejeita', clock_timestamp())
            RETURNING id INTO v_id;
          IF NOT v_em_silencio THEN
            PERFORM platform.append_payment_event(
              p_charge_id => p_charge_id,
              p_tipo_evento => 'confirmacao_manual_rejeitada',
              p_account_id => v_charge.account_id,
              p_valor_minor => v_charge.amount_minor,
              p_authn_method => 'manual',
              p_authn_ok => true,
              p_decisao => 'rejeitada',
              p_motivo => 'nao_recebido',
              p_actor_kind => 'dono',
              p_actor_id => p_actor_contact_id,
              p_payload => jsonb_build_object('confirmacao_id', v_id, 'fase', 'rejeicao'));
          END IF;
          PERFORM platform.evt_emitir(
            'payment.not_completed', 1::smallint, v_charge.tenant_id, 'order',
            v_charge.order_id::text,
            jsonb_build_object('order_id', v_charge.order_id, 'desfecho', 'recusado'));
          RETURN QUERY SELECT true, false;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {RECUSAR} IS "
        "'A loja diz que o dinheiro nao chegou, a espera dela ou depois do silencio (KAM-403): "
        "volta a emitida, com o motivo nao_recebido, e o cliente e avisado. So um confirmador "
        "activo, e nunca o cliente (M-1). SECURITY DEFINER porque escreve em manual_confirmations.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {RECUSAR} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {RECUSAR} TO kamba_app")


def _omissao() -> None:
    # Duas funcoes porque o `pay` escolhe as cobrancas numa lista e escreve uma a uma: a primeira
    # so diz sim ou nao, porque o papel dele nao le a `manual_confirmations`.
    op.execute(
        """
        CREATE FUNCTION platform.confirmacao_manual_por_responder(p_charge_id uuid)
        RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $func$
          SELECT coalesce((
            SELECT d.criado_at <= now() - interval '23 hours'
                   AND NOT EXISTS (
                     SELECT 1 FROM platform.manual_confirmations m
                      WHERE m.charge_id = p_charge_id AND m.criado_at >= d.criado_at
                        AND m.decisao IN ('exige_segunda', 'retem'))
              FROM platform.manual_confirmations d
             WHERE d.charge_id = p_charge_id AND d.fase = 'declaracao_cliente'
             ORDER BY d.criado_at DESC, d.id DESC LIMIT 1), false)
        $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {POR_RESPONDER} IS "
        "'Se o cliente disse que pagou ha 23 h e a loja nao confirmou (KAM-403). Falso se ja "
        "confirmou e falta outra pessoa, ou se um limite reteve o pagamento. SECURITY DEFINER para "
        "devolver so um booleano ao papel do pay, que nao le a manual_confirmations.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {POR_RESPONDER} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {POR_RESPONDER} TO kamba_pay_encomendas")
    op.execute(
        """
        CREATE FUNCTION platform.confirmacao_manual_sem_resposta(p_charge_id uuid)
        RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_charge platform.payment_charges;
        BEGIN
          SELECT * INTO v_charge FROM platform.payment_charges
            WHERE id = p_charge_id AND provider = 'manual' AND order_id IS NOT NULL FOR UPDATE;
          IF NOT FOUND OR v_charge.estado <> 'pendente_confirmacao'
             OR NOT platform.confirmacao_manual_por_responder(p_charge_id) THEN
            RETURN false;
          END IF;
          PERFORM platform.manual_expirar_confirmacao(p_charge_id, 23);
          IF NOT FOUND THEN
            RETURN false;
          END IF;
          PERFORM platform.evt_emitir(
            'payment.not_completed', 1::smallint, v_charge.tenant_id, 'order',
            v_charge.order_id::text,
            jsonb_build_object('order_id', v_charge.order_id, 'desfecho', 'sem_resposta'));
          RETURN true;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {SEM_RESPOSTA} IS "
        "'A manual_expirar_confirmacao da 0032 com o aviso ao cliente (KAM-403). Devolve se a "
        "cobranca voltou a emitida: ainda-nao nao e erro. SECURITY DEFINER porque escreve em "
        "manual_confirmations.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {SEM_RESPOSTA} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {SEM_RESPOSTA} TO kamba_pay_encomendas")


def _recebido() -> None:
    op.execute(
        """
        CREATE FUNCTION platform.cobranca_com_recebido(p_charge_id uuid)
        RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $func$
          SELECT EXISTS (
            SELECT 1 FROM platform.manual_confirmations m
             WHERE m.charge_id = p_charge_id AND m.decisao = 'parcial')
        $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {COM_RECEBIDO} IS "
        "'Se a loja ja recebeu uma parte desta cobranca (KAM-403): o pay nao a anula para mudar de "
        "meio. SECURITY DEFINER para devolver so um booleano ao papel dele.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {COM_RECEBIDO} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {COM_RECEBIDO} TO kamba_pay_encomendas")


def downgrade() -> None:
    """Desce, e **recusa** se ha pagamentos parciais ou a meio sem o cliente os ter declarado."""
    # Com o `FORCE`, o dono ve zero linhas e a guarda passava sempre (KAM-050).
    op.execute(f"ALTER TABLE {CONFIRMACOES} NO FORCE ROW LEVEL SECURITY")
    parciais = (
        op.get_bind()
        .exec_driver_sql(f"SELECT count(*) FROM {CONFIRMACOES} WHERE decisao = 'parcial'")
        .scalar_one()
    )
    op.execute("ALTER TABLE platform.payment_charges NO FORCE ROW LEVEL SECURITY")
    presas = (
        op.get_bind()
        .exec_driver_sql(
            "SELECT count(*) FROM platform.payment_charges c WHERE c.provider = 'manual' "
            "AND c.estado = 'pendente_confirmacao' AND c.metodo <> 'cod' AND EXISTS ("
            f"SELECT 1 FROM {CONFIRMACOES} a WHERE a.charge_id = c.id AND a.fase = 'confirmacao') "
            f"AND NOT EXISTS ("
            f"SELECT 1 FROM {CONFIRMACOES} m WHERE m.charge_id = c.id AND m.fase = 'declaracao_cliente')"
        )
        .scalar_one()
    )
    op.execute("ALTER TABLE platform.payment_charges FORCE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {CONFIRMACOES} FORCE ROW LEVEL SECURITY")
    if presas:
        raise RuntimeError(
            f"downgrade da {revision} recusado: ha {presas} pagamento(s) por concluir sem o "
            "cliente os ter declarado, e a funcao antiga nao os confirma. Conclua-os antes de descer."
        )
    if parciais:
        raise RuntimeError(
            f"downgrade da {revision} recusado: ha {parciais} pagamento(s) parcial(is), e o que a "
            "loja ja recebeu so esta neles. Conclua-os ou exporte-os antes de descer."
        )
    op.execute(
        "DELETE FROM platform.evt_subscricoes "
        "WHERE consumer = 'agr_vendedor' AND tipo = 'payment.not_completed'"
    )
    op.execute(f"DROP FUNCTION {COM_RECEBIDO}")
    op.execute(f"DROP FUNCTION {SEM_RESPOSTA}")
    op.execute(f"DROP FUNCTION {POR_RESPONDER}")
    op.execute(f"DROP FUNCTION {RECUSAR}")
    op.execute(f"DROP FUNCTION {RECEBER}")
    op.execute(f"DROP FUNCTION {SITUACAO}")
    op.execute(
        f"COMMENT ON COLUMN {CONFIRMACOES}.valor_bate IS "
        "'O desafio do valor do M-4: valor_declarado_minor = "
        "payment_charges.amount_minor, sem tolerancia. Anulavel porque a fase "
        "declaracao_cliente nao tem valor declarado nenhum.'"
    )
    _decisao(DECISOES_DA_0032)
