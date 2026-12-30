"""A mensalidade da loja cobra-se, avisa-se e regulariza-se (KAM-534).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que faltava

A cobranca (`0055`) e a regua (`0062`) estavam escritas e ninguem as corria. Nao havia fim do teste, preco, valor por loja, conta onde
a KAMBA recebe, nem por onde duas pessoas aprovassem uma transferencia. E a regua suspendia a loja, que deixava de avisar clientes que ja
tinham pago: a decisao do fundador (2026-12-27) e parar so o assistente.

## O que muda

```text
subscriptions              ganha o fim do teste, o dia a partir do qual se cobra, a paragem do assistente e o valor ja avisado
subscription_items         o que uma loja paga por cima da base: um acordo, ou um modulo com preco decidido
billing_cycle_items        as parcelas de um mes, presas quando ele abre; somam o `valor_minor` ao centimo
billing_cycles.pagar_para  a conta para onde se transfere, como estava quando o mes abriu
billing_dunning_steps      ganha o `pedido` e a `paragem`, e quando o aviso chegou ao dono
billing_ops_approvals      ganha a pessoa: o codigo da chave dela
billing_account_changes    a conta onde a KAMBA recebe: uma pessoa propoe, outra confirma
billing_checks             quando correu cada uma das tres tarefas, e quando correu bem
price_book                 a base, 45 000 Kz, decidida pelo fundador
mensalidade_parcelas       o unico sitio que diz o que uma loja paga num mes
```

E as sete funcoes da consola, que so o `kamba_breakglass` executa.

**Uma parcela nunca e negativa nem zero** (`subscription_items_valor_ck`): nenhuma loja paga menos do que a base.

**O `kamba_app` le e nao escreve**: nem o dono nem os processos da loja mudam o que ela paga.

**A `suspensao` da `0062` fica no dominio** e ninguem a escreve: e `expand`, e a versao anterior da aplicacao continua a servir.

## O `downgrade`

Recusa se ja houver passos dos nomes novos ou parcelas: apagava o que se cobrou e o que se avisou.
"""

from __future__ import annotations

import rls
from alembic import op

revision = "0208"
down_revision = "0205"
branch_labels = None
depends_on = None
# So acrescenta.
fase = "expand"

SUBSCRICOES = "platform.subscriptions"
CICLOS = "platform.billing_cycles"
COBRANCAS = "platform.payment_charges"
APROVACOES = "platform.billing_ops_approvals"
PASSOS = "platform.billing_dunning_steps"
PRECARIO = "platform.price_book"
CONTAS = "platform.payment_accounts"
ITENS = "platform.subscription_items"
PARCELAS_DO_CICLO = "platform.billing_cycle_items"
CONTAS_PROPOSTAS = "platform.billing_account_changes"
VOLTAS = "platform.billing_checks"

PARCELAS = "platform.mensalidade_parcelas(uuid, date)"
PROXIMO = "platform.mensalidade_proximo_inicio(uuid, date)"
SOMA = "platform.billing_parcelas_somam()"
LER = "platform.mensalidades_ler()"
APROVAR = "platform.mensalidade_aprovar(uuid, uuid, bigint, text, text)"
ACRESCENTAR = "platform.mensalidade_acrescentar(uuid, text, bigint, date, bigint, text, text)"
ACABAR = "platform.mensalidade_acabar(uuid, uuid, text, text)"
AVISADO = "platform.mensalidade_avisado(uuid, uuid, text, text)"
PROPOR_CONTA = "platform.mensalidade_conta_propor(text, text, text, text)"
CONFIRMAR_CONTA = "platform.mensalidade_conta_confirmar(uuid, text, text)"

OPERADOR = "'^[a-z][a-z0-9-]{1,31}$'"
#: Nem telefone nem IBAN num motivo, como na `payment_anomalies`.
NEM_TELEFONE_NEM_IBAN = "'([0-9][ .-]*){9}'"


def upgrade() -> None:
    _subscricoes()
    _itens()
    rls.enable_tenant_rls("subscription_items")
    _parcelas_do_ciclo()
    rls.enable_tenant_rls("billing_cycle_items")
    _passos()
    _aviso_entregue()
    _gatilho()
    _aprovacoes()
    _contas()
    _voltas()
    _preco()
    _o_que_se_paga()
    _ler()
    _aprovar()
    _acrescentar()
    _acabar()
    _avisado()
    _conta_propor()
    _conta_confirmar()


# ---------------------------------------------------------------- tabelas


def _subscricoes() -> None:
    op.execute(
        f"""
        ALTER TABLE {SUBSCRICOES}
          ADD COLUMN teste_ate date,
          ADD COLUMN cobrar_desde date,
          ADD COLUMN assistente_parado_em timestamptz,
          ADD COLUMN avisado_valor_minor bigint,
          ADD COLUMN avisado_desde date,
          ADD CONSTRAINT subscriptions_cobrar_desde_ck CHECK (cobrar_desde >= teste_ate),
          ADD CONSTRAINT subscriptions_avisado_ck CHECK (num_nonnulls(avisado_valor_minor, avisado_desde) IN (0, 2))
        """
    )
    for coluna, texto in {
        "teste_ate": "O primeiro dia que se paga: 30 dias depois de a loja ficar activa, em Luanda (KAM-534).",
        "cobrar_desde": "Nenhum mes comeca antes deste dia: o fim do teste, ou o dia em que o assistente voltou (KAM-534).",
        "assistente_parado_em": "Desde quando o assistente nao responde por falta da mensalidade; nulo: responde (KAM-534).",
        "avisado_valor_minor": "O valor novo que ja se disse ao dono, e que vale desde avisado_desde (KAM-534).",
        "avisado_desde": "O primeiro mes com o valor de avisado_valor_minor (KAM-534).",
    }.items():
        op.execute(f"COMMENT ON COLUMN {SUBSCRICOES}.{coluna} IS '{texto}'")


def _itens() -> None:
    op.execute(
        f"""
        CREATE TABLE {ITENS} (
          id             uuid CONSTRAINT subscription_items_pkey PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id      uuid NOT NULL CONSTRAINT subscription_items_tenant_fk REFERENCES platform.tenants (id),
          tipo           text NOT NULL CONSTRAINT subscription_items_tipo_ck CHECK (tipo IN ('acordo', 'modulo')),
          modulo         text,
          -- Um modulo paga o preco dele, lido quando o mes abre; so o acordo tem valor proprio.
          valor_minor    bigint CONSTRAINT subscription_items_valor_ck CHECK (valor_minor > 0),
          valido_de      date NOT NULL,
          -- Exclusivo. Nulo: ate alguem o acabar.
          valido_ate     date,
          motivo         text NOT NULL CONSTRAINT subscription_items_motivo_ck CHECK (length(btrim(motivo)) BETWEEN 5 AND 300 AND motivo !~ {NEM_TELEFONE_NEM_IBAN}),
          criado_por     text NOT NULL CONSTRAINT subscription_items_criado_por_ck CHECK (criado_por ~ {OPERADOR}),
          criado_at      timestamptz NOT NULL DEFAULT now(),
          acabado_por    text CONSTRAINT subscription_items_acabado_por_ck CHECK (acabado_por ~ {OPERADOR}),
          acabado_motivo text,
          acabado_at     timestamptz,
          CONSTRAINT subscription_items_forma_ck CHECK (
            (tipo = 'acordo' AND modulo IS NULL AND valor_minor IS NOT NULL)
            -- O `servicos` espera pela ordem do fundador, e o `vendedor` e a base.
            OR (tipo = 'modulo' AND modulo ~ '^[a-z][a-z0-9_]*$' AND modulo NOT IN ('servicos', 'vendedor')
                AND valor_minor IS NULL)),
          -- Igual: acabou antes de comecar, e nunca se cobra.
          CONSTRAINT subscription_items_validade_ck CHECK (valido_ate >= valido_de),
          CONSTRAINT subscription_items_acabado_ck CHECK (
            num_nonnulls(acabado_por, acabado_motivo, acabado_at) IN (0, 3)
            AND (acabado_motivo IS NULL OR (length(btrim(acabado_motivo)) BETWEEN 5 AND 300 AND acabado_motivo !~ {NEM_TELEFONE_NEM_IBAN})))
        )
        """
    )
    op.execute(f"CREATE INDEX subscription_items_tenant_idx ON {ITENS} (tenant_id, valido_de)")
    op.execute(
        f"COMMENT ON TABLE {ITENS} IS "
        "'O que uma loja paga por cima da base (KAM-534): um acordo, ou um modulo com preco decidido, com quem o pos, porque e desde "
        "quando. Escreve-se so pela mensalidade_acrescentar e pela mensalidade_acabar.'"
    )
    op.execute(f"REVOKE ALL ON {ITENS} FROM PUBLIC")
    op.execute(f"GRANT SELECT ON {ITENS} TO kamba_app, kamba_pay, kamba_batch, kamba_audit")


def _parcelas_do_ciclo() -> None:
    op.execute(f"ALTER TABLE {CICLOS} ADD COLUMN pagar_para text")
    op.execute(
        f"COMMENT ON COLUMN {CICLOS}.pagar_para IS "
        "'O banco, o titular e o IBAN da KAMBA para onde se transfere, como estavam quando o mes abriu (KAM-534). A loja nao le a "
        "conta: le isto.'"
    )
    op.execute(
        f"""
        CREATE TABLE {PARCELAS_DO_CICLO} (
          id               uuid CONSTRAINT billing_cycle_items_pkey PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id        uuid NOT NULL,
          billing_cycle_id uuid NOT NULL,
          tipo             text NOT NULL CONSTRAINT billing_cycle_items_tipo_ck CHECK (tipo IN ('base', 'acordo', 'modulo')),
          modulo           text,
          valor_minor      bigint NOT NULL CONSTRAINT billing_cycle_items_valor_ck CHECK (valor_minor > 0),
          item_id          uuid CONSTRAINT billing_cycle_items_item_fk REFERENCES {ITENS} (id),
          CONSTRAINT billing_cycle_items_ciclo_fk
              FOREIGN KEY (tenant_id, billing_cycle_id) REFERENCES {CICLOS} (tenant_id, id),
          CONSTRAINT billing_cycle_items_uma_uq UNIQUE NULLS NOT DISTINCT (billing_cycle_id, tipo, item_id),
          CONSTRAINT billing_cycle_items_forma_ck CHECK (
            (tipo = 'base') = (item_id IS NULL) AND (tipo = 'modulo') = (modulo IS NOT NULL))
        )
        """
    )
    op.execute(f"CREATE INDEX billing_cycle_items_tenant_idx ON {PARCELAS_DO_CICLO} (tenant_id, billing_cycle_id)")
    op.execute(
        f"COMMENT ON TABLE {PARCELAS_DO_CICLO} IS "
        "'De que e feito o valor de um mes (KAM-534): a base, cada modulo e o acordo, como estavam quando abriu. Somam o "
        "billing_cycles.valor_minor (billing_cycle_items_somam). So se acrescenta.'"
    )
    op.execute(f"REVOKE ALL ON {PARCELAS_DO_CICLO} FROM PUBLIC")
    op.execute(f"GRANT SELECT, INSERT ON {PARCELAS_DO_CICLO} TO kamba_pay")
    op.execute(f"GRANT SELECT ON {PARCELAS_DO_CICLO} TO kamba_app, kamba_batch, kamba_audit")
    op.execute(
        f"""
        CREATE FUNCTION {SOMA} RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog, platform AS $func$
        BEGIN
          IF (SELECT sum(i.valor_minor) FROM {PARCELAS_DO_CICLO} i WHERE i.billing_cycle_id = NEW.billing_cycle_id)
             IS DISTINCT FROM (SELECT c.valor_minor FROM {CICLOS} c WHERE c.id = NEW.billing_cycle_id) THEN
            RAISE EXCEPTION 'billing_cycle_items: as parcelas do ciclo % nao somam o valor dele', NEW.billing_cycle_id
              USING ERRCODE = 'check_violation';
          END IF;
          RETURN NULL;
        END $func$
        """
    )
    op.execute(f"REVOKE ALL ON FUNCTION {SOMA} FROM PUBLIC")
    # No fim da transaccao: as parcelas entram uma a uma.
    op.execute(
        f"""
        CREATE CONSTRAINT TRIGGER billing_cycle_items_somam
          AFTER INSERT ON {PARCELAS_DO_CICLO} DEFERRABLE INITIALLY DEFERRED
          FOR EACH ROW EXECUTE FUNCTION {SOMA}
        """
    )
    op.execute(f"ALTER TABLE {PARCELAS_DO_CICLO} ENABLE ALWAYS TRIGGER billing_cycle_items_somam")


def _largar_os_check_dos_passos() -> None:
    op.execute(
        f"""
        ALTER TABLE {PASSOS}
          DROP CONSTRAINT billing_dunning_steps_passo_ck,
          DROP CONSTRAINT billing_dunning_steps_resultado_ck,
          DROP CONSTRAINT billing_dunning_steps_resultado_do_passo_ck,
          DROP CONSTRAINT billing_dunning_steps_canal_ck,
          DROP CONSTRAINT billing_dunning_steps_canal_do_resultado_ck
        """
    )


def _passos() -> None:
    _largar_os_check_dos_passos()
    op.execute(
        f"""
        ALTER TABLE {PASSOS}
          ADD CONSTRAINT billing_dunning_steps_passo_ck
              CHECK (passo IN ('pedido', 'lembrete', 'aviso', 'paragem', 'suspensao')),
          ADD CONSTRAINT billing_dunning_steps_resultado_ck
              CHECK (resultado IN ('notificado', 'saltado', 'cancelado', 'parado', 'suspenso', 'sem_transicao')),
          ADD CONSTRAINT billing_dunning_steps_resultado_do_passo_ck CHECK (
              (passo NOT IN ('suspensao', 'paragem') AND resultado IN ('notificado', 'saltado', 'cancelado'))
              OR (passo = 'suspensao' AND resultado IN ('suspenso', 'sem_transicao', 'cancelado'))
              OR (passo = 'paragem' AND resultado IN ('parado', 'cancelado'))),
          ADD CONSTRAINT billing_dunning_steps_canal_ck CHECK (canal IN ('ops', 'dono')),
          ADD CONSTRAINT billing_dunning_steps_canal_do_resultado_ck
              CHECK ((canal IS NOT NULL) = (resultado IN ('notificado', 'suspenso', 'parado')))
        """
    )


def _passos_da_0062() -> None:
    _largar_os_check_dos_passos()
    op.execute(
        f"""
        ALTER TABLE {PASSOS}
          ADD CONSTRAINT billing_dunning_steps_passo_ck CHECK (passo IN ('lembrete', 'aviso', 'suspensao')),
          ADD CONSTRAINT billing_dunning_steps_resultado_ck
              CHECK (resultado IN ('notificado', 'saltado', 'cancelado', 'suspenso', 'sem_transicao')),
          ADD CONSTRAINT billing_dunning_steps_resultado_do_passo_ck CHECK (
              (passo <> 'suspensao' AND resultado IN ('notificado', 'saltado', 'cancelado'))
              OR (passo = 'suspensao' AND resultado IN ('suspenso', 'sem_transicao', 'cancelado'))),
          ADD CONSTRAINT billing_dunning_steps_canal_ck CHECK (canal IN ('ops', 'dono')),
          ADD CONSTRAINT billing_dunning_steps_canal_do_resultado_ck
              CHECK ((canal IS NOT NULL) = (resultado IN ('notificado', 'suspenso')))
        """
    )


def _aviso_entregue() -> None:
    op.execute(
        f"""
        ALTER TABLE {PASSOS}
          ADD COLUMN entregue_at timestamptz,
          ADD COLUMN entregue_por text,
          ADD CONSTRAINT billing_dunning_steps_entregue_ck CHECK (
            (entregue_at IS NULL OR canal IS NOT NULL)
            AND (entregue_por IS NULL OR (entregue_at IS NOT NULL AND entregue_por ~ {OPERADOR})))
        """
    )
    op.execute(f"GRANT UPDATE (executado_at, canal, entregue_at, entregue_por) ON {PASSOS} TO kamba_batch")
    # O painel diz ate que dia se pode pagar, que se conta do ultimo aviso que chegou.
    op.execute(f"GRANT SELECT (tenant_id, billing_cycle_id, passo, entregue_at) ON {PASSOS} TO kamba_app")
    op.execute(
        f"COMMENT ON COLUMN {PASSOS}.entregue_at IS "
        "'Quando o dono foi avisado (KAM-534): o fornecedor aceitou o SMS, ou uma pessoa da KAMBA disse que lho disse "
        "(entregue_por). Sem isto o assistente nao para.'"
    )


def _gatilho() -> None:
    op.execute("ALTER TABLE platform.owner_notices DROP CONSTRAINT owner_notices_gatilho_ck")
    op.execute(
        """
        ALTER TABLE platform.owner_notices ADD CONSTRAINT owner_notices_gatilho_ck
          CHECK (gatilho IN ('canal_desligado', 'inactividade', 'qualidade_restrita',
                             'sem_pagamento', 'painel_indisponivel', 'avisos_por_dar', 'mensalidade'))
        """
    )


def _gatilho_da_0132() -> None:
    op.execute("ALTER TABLE platform.owner_notices DROP CONSTRAINT owner_notices_gatilho_ck")
    op.execute(
        """
        ALTER TABLE platform.owner_notices ADD CONSTRAINT owner_notices_gatilho_ck
          CHECK (gatilho IN ('canal_desligado', 'inactividade', 'qualidade_restrita',
                             'sem_pagamento', 'painel_indisponivel', 'avisos_por_dar'))
        """
    )


def _aprovacoes() -> None:
    op.execute(
        f"ALTER TABLE {APROVACOES} ADD COLUMN pessoa text "
        f"CONSTRAINT billing_ops_approvals_pessoa_ck CHECK (pessoa ~ {OPERADOR})"
    )
    op.execute(
        f"COMMENT ON COLUMN {APROVACOES}.pessoa IS "
        "'O codigo da chave de quem aprovou, na consola (KAM-534). O actor_id deriva dele: a mesma pessoa da sempre o mesmo.'"
    )
    # O papel de billing procura o que ja tem duas aprovacoes, em todas as lojas. So le, e so o que e de um mes.
    op.execute(f"CREATE POLICY pay_billing_aprovacoes ON {APROVACOES} FOR SELECT TO kamba_pay USING (true)")
    op.execute(
        f"CREATE POLICY pay_billing_cobrancas ON {COBRANCAS} FOR SELECT TO kamba_pay USING (billing_cycle_id IS NOT NULL)"
    )


def _contas() -> None:
    op.execute(
        f"""
        CREATE TABLE {CONTAS_PROPOSTAS} (
          id             uuid CONSTRAINT billing_account_changes_pkey PRIMARY KEY DEFAULT gen_random_uuid(),
          -- Os tamanhos da `payment_accounts`, para onde vao ao confirmar.
          banco          text NOT NULL CONSTRAINT billing_account_changes_banco_ck CHECK (length(btrim(banco)) BETWEEN 2 AND 60),
          titular        text NOT NULL CONSTRAINT billing_account_changes_titular_ck CHECK (length(btrim(titular)) BETWEEN 2 AND 120),
          iban           text NOT NULL CONSTRAINT billing_account_changes_iban_ck CHECK (platform.iban_angolano(iban)),
          estado         text NOT NULL DEFAULT 'proposta'
                         CONSTRAINT billing_account_changes_estado_ck CHECK (estado IN ('proposta', 'confirmada', 'desistida')),
          proposta_por   text NOT NULL CONSTRAINT billing_account_changes_proposta_por_ck CHECK (proposta_por ~ {OPERADOR}),
          proposta_at    timestamptz NOT NULL DEFAULT now(),
          confirmada_por text CONSTRAINT billing_account_changes_confirmada_por_ck CHECK (confirmada_por ~ {OPERADOR}),
          confirmada_at  timestamptz,
          account_id     uuid CONSTRAINT billing_account_changes_conta_fk REFERENCES {CONTAS} (id),
          CONSTRAINT billing_account_changes_confirmada_ck CHECK (
            num_nonnulls(confirmada_por, confirmada_at, account_id) = CASE WHEN estado = 'confirmada' THEN 3 ELSE 0 END
            AND (confirmada_por IS NULL OR confirmada_por <> proposta_por))
        )
        """
    )
    op.execute(
        f"CREATE UNIQUE INDEX billing_account_changes_uma_uq ON {CONTAS_PROPOSTAS} (estado) WHERE estado = 'proposta'"
    )
    op.execute(
        f"COMMENT ON TABLE {CONTAS_PROPOSTAS} IS "
        "'As mudancas da conta onde a KAMBA recebe a mensalidade, com as duas pessoas (KAM-534). A que vale esta na "
        "payment_accounts.'"
    )
    op.execute(f"REVOKE ALL ON {CONTAS_PROPOSTAS} FROM PUBLIC")
    op.execute(f"GRANT SELECT ON {CONTAS_PROPOSTAS} TO kamba_audit")
    # O dono das funcoes e NOBYPASSRLS: escreve so a conta da KAMBA, e so dentro delas.
    propria = "beneficiary_kind = 'plataforma_receita_propria' AND current_setting('app.conta_da_kamba', true) = 'on'"
    op.execute(f"CREATE POLICY conta_da_kamba ON {CONTAS} FOR ALL TO kamba_migrator USING ({propria}) WITH CHECK ({propria})")
    # A politica `pay_receita_propria` (`0055`) mostra-lhe a linha; estas tres sao o que se escreve em `pagar_para`.
    op.execute(f"GRANT SELECT (banco, titular, iban, criado_at) ON {CONTAS} TO kamba_pay")


def _voltas() -> None:
    op.execute(
        f"""
        CREATE TABLE {VOLTAS} (
          tarefa       text CONSTRAINT billing_checks_pkey PRIMARY KEY
                       CONSTRAINT billing_checks_tarefa_ck CHECK (tarefa IN ('abertura', 'aprovacoes', 'regua')),
          ultima_at    timestamptz,
          ultima_ok_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(f"INSERT INTO {VOLTAS} (tarefa) VALUES ('abertura'), ('aprovacoes'), ('regua')")
    op.execute(
        f"COMMENT ON TABLE {VOLTAS} IS "
        "'Quando correu, e quando correu bem, cada tarefa da mensalidade (KAM-534): abrir os meses, dar por pago o que duas "
        "pessoas aprovaram, e a regua. A regua nao para ninguem com as outras duas em baixo.'"
    )
    op.execute(f"REVOKE ALL ON {VOLTAS} FROM PUBLIC")
    op.execute(f"GRANT SELECT, UPDATE (ultima_at, ultima_ok_at) ON {VOLTAS} TO kamba_pay, kamba_batch")


def _preco() -> None:
    # O painel mostra a base antes de haver mes aberto. O preco e igual para todas as lojas, e nao diz nada de nenhuma.
    op.execute(f"GRANT SELECT ON {PRECARIO} TO kamba_app")
    # O gatilho do precario escreve no `audit_log`. O rasto desta linha e a propria revisao, com a decisao citada: uma linha
    # de auditoria numa base acabada de criar impedia a `0006` de descer.
    op.execute(f"ALTER TABLE {PRECARIO} DISABLE TRIGGER price_book_auditado")
    op.execute(
        f"""
        INSERT INTO {PRECARIO} (plano, valor_minor, valido_de, nota)
        VALUES ('vendedor', 4500000, DATE '2026-12-23',
                'Mensalidade de base do Piloto, 45 000 Kz ao todo, com o IVA dentro quando o houver: decisao do fundador de '
                '2026-12-23 e 2026-12-27 (KAM-439 e KAM-534). O iva_pct fica por confirmar com contabilista.')
        """
    )
    op.execute(f"ALTER TABLE {PRECARIO} ENABLE ALWAYS TRIGGER price_book_auditado")


# ---------------------------------------------------------------- o que se paga


def _o_que_se_paga() -> None:
    # `INVOKER`: cada papel ve o que a RLS lhe deixa, e quem chama poe o contexto da loja.
    op.execute(
        f"""
        CREATE FUNCTION platform.mensalidade_parcelas(p_tenant uuid, p_inicio date)
        RETURNS TABLE (tipo text, modulo text, valor_minor bigint, item_id uuid)
        LANGUAGE sql STABLE SECURITY INVOKER
        SET search_path = pg_catalog, platform AS $func$
          WITH precos AS (
            -- A linha mais nova de cada plano decide. Se ja acabou, nao ha preco: a de antes dela nao volta.
            SELECT DISTINCT ON (p.plano) p.plano, p.valor_minor, p.valido_ate
              FROM {PRECARIO} p WHERE p.valido_de <= p_inicio ORDER BY p.plano, p.valido_de DESC
          ), em_vigor AS (
            SELECT p.plano, p.valor_minor FROM precos p
             WHERE (p.valido_ate IS NULL OR p.valido_ate > p_inicio) AND p.valor_minor > 0
          )
          SELECT 'base', NULL::text, p.valor_minor, NULL::uuid
            FROM {SUBSCRICOES} s JOIN em_vigor p ON p.plano = s.plano
           WHERE s.tenant_id = p_tenant
          UNION ALL
          SELECT i.tipo, i.modulo, coalesce(i.valor_minor, p.valor_minor), i.id
            FROM {ITENS} i LEFT JOIN em_vigor p ON p.plano = 'modulo_' || i.modulo
           WHERE i.tenant_id = p_tenant AND i.valido_de <= p_inicio AND (i.valido_ate IS NULL OR i.valido_ate > p_inicio)
             AND coalesce(i.valor_minor, p.valor_minor) IS NOT NULL
        $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {PARCELAS} IS "
        "'De que e feito o mes de uma loja que comeca neste dia (KAM-534): a base do plano, os modulos com preco e o acordo. Sem a "
        "linha base nao ha preco, e nao se abre mes. E o unico sitio que o diz: cobram, mostram e avisam por aqui.'"
    )
    op.execute(
        f"""
        CREATE FUNCTION platform.mensalidade_proximo_inicio(p_tenant uuid, p_hoje date) RETURNS date
        LANGUAGE sql STABLE SECURITY INVOKER
        SET search_path = pg_catalog, platform AS $func$
          SELECT d.dia + CASE WHEN d.dia < d.desde THEN interval '1 month' ELSE interval '0' END
            FROM (SELECT greatest(p_hoje + 1, coalesce(s.cobrar_desde, p_hoje + 1)) AS desde,
                         date_trunc('month', greatest(p_hoje + 1, coalesce(s.cobrar_desde, p_hoje + 1)))::date
                           + (s.periodo_dia - 1) AS dia
                    FROM {SUBSCRICOES} s WHERE s.tenant_id = p_tenant) d
        $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {PROXIMO} IS "
        "'O primeiro mes que comeca depois de hoje, e nunca antes do cobrar_desde (KAM-534). E dai que conta o que se muda hoje.'"
    )
    for funcao in (PARCELAS, PROXIMO):
        op.execute(f"REVOKE ALL ON FUNCTION {funcao} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {funcao} TO kamba_app, kamba_pay, kamba_batch")


# ---------------------------------------------------------------- a consola

HOJE = "(now() AT TIME ZONE 'Africa/Luanda')::date"
#: A chave da pessoa e um codigo, e o `actor_id` e um uuid: o mesmo codigo da sempre o mesmo.
ACTOR = "md5('kamba-ops:' || v_operador)::uuid"
EM_DIVIDA = "'cobranca_emitida', 'em_atraso'"


def _ler() -> None:
    op.execute(
        f"""
        CREATE FUNCTION {LER} RETURNS jsonb
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_loja  record;
          v_uma   jsonb;
          v_lojas jsonb := '[]'::jsonb;
          v_conta jsonb;
        BEGIN
          PERFORM set_config('app.leitura_breakglass', 'on', true);
          FOR v_loja IN SELECT t.id, t.nome FROM platform.tenants t ORDER BY t.nome, t.id LOOP
            PERFORM set_config('app.tenant_id', v_loja.id::text, true);
            SELECT jsonb_build_object(
                     'loja', v_loja.id, 'nome', v_loja.nome, 'estado', s.estado, 'teste_ate', s.teste_ate,
                     'parada', extract(epoch FROM now() - s.assistente_parado_em)::bigint,
                     'proximo', n.inicio, 'proximo_minor', v.total,
                     'por_avisar', v.total IS DISTINCT FROM u.valor_minor AND u.valor_minor IS NOT NULL
                                   AND (s.avisado_valor_minor, s.avisado_desde) IS DISTINCT FROM (v.total, n.inicio),
                     'itens', (SELECT jsonb_agg(jsonb_build_object(
                                        'id', i.id, 'tipo', i.tipo, 'modulo', i.modulo, 'valor_minor', i.valor_minor,
                                        'de', i.valido_de, 'ate', i.valido_ate, 'motivo', i.motivo, 'por', i.criado_por)
                                        ORDER BY i.criado_at)
                                 FROM {ITENS} i WHERE i.tenant_id = s.tenant_id
                                  AND (i.valido_ate IS NULL OR (i.valido_ate > {HOJE} AND i.valido_ate > i.valido_de))),
                     'cobrancas', (SELECT jsonb_agg(jsonb_build_object(
                                            'id', p.id, 'valor_minor', p.amount_minor, 'inicio', lower(c.periodo), 'fim', upper(c.periodo),
                                            'segundos', extract(epoch FROM now() - p.criado_at)::bigint,
                                            'aprovou', (SELECT jsonb_agg(coalesce(a.pessoa, a.actor_id::text) ORDER BY a.criado_at)
                                                          FROM {APROVACOES} a WHERE a.charge_id = p.id),
                                            'avisos', (SELECT jsonb_agg(jsonb_build_object(
                                                                'id', d.id, 'passo', d.passo,
                                                                'segundos', extract(epoch FROM now() - d.executado_at)::bigint)
                                                                ORDER BY d.executado_at)
                                                         FROM {PASSOS} d
                                                        WHERE d.billing_cycle_id = c.id AND d.canal IS NOT NULL AND d.entregue_at IS NULL))
                                            ORDER BY p.criado_at)
                                     FROM {CICLOS} c JOIN {COBRANCAS} p ON p.billing_cycle_id = c.id AND p.tenant_id = c.tenant_id
                                    WHERE c.tenant_id = s.tenant_id AND c.estado IN ({EM_DIVIDA})))
              INTO v_uma
              FROM {SUBSCRICOES} s
              CROSS JOIN LATERAL (SELECT platform.mensalidade_proximo_inicio(s.tenant_id, {HOJE}) AS inicio) n
              -- Sem a base nao ha preco, e o total fica nulo.
              CROSS JOIN LATERAL (SELECT CASE WHEN bool_or(m.tipo = 'base') THEN sum(m.valor_minor)::bigint END AS total
                                    FROM platform.mensalidade_parcelas(s.tenant_id, n.inicio) m) v
              LEFT JOIN LATERAL (SELECT c.valor_minor FROM {CICLOS} c WHERE c.tenant_id = s.tenant_id
                                  ORDER BY lower(c.periodo) DESC LIMIT 1) u ON true
             WHERE s.tenant_id = v_loja.id AND s.estado <> 'cancelada';
            IF FOUND THEN
              v_lojas := v_lojas || v_uma;
            END IF;
          END LOOP;
          PERFORM set_config('app.tenant_id', '', true);
          PERFORM set_config('app.leitura_breakglass', 'off', true);
          SELECT jsonb_agg(jsonb_build_object(
                   'id', c.id, 'estado', c.estado, 'banco', c.banco, 'titular', c.titular, 'fim', right(c.iban, 4),
                   'propos', c.proposta_por, 'confirmou', c.confirmada_por,
                   'segundos', extract(epoch FROM now() - coalesce(c.confirmada_at, c.proposta_at))::bigint) ORDER BY c.proposta_at)
            INTO v_conta FROM {CONTAS_PROPOSTAS} c
           WHERE c.estado = 'proposta'
              OR c.id = (SELECT x.id FROM {CONTAS_PROPOSTAS} x WHERE x.estado = 'confirmada' ORDER BY x.confirmada_at DESC LIMIT 1);
          RETURN jsonb_build_object('lojas', v_lojas, 'conta', coalesce(v_conta, '[]'::jsonb));
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {LER} IS "
        "'O que cada loja paga, o que esta por pagar, quem ja aprovou, os avisos que nao chegaram ao dono e a conta onde a KAMBA "
        "recebe (KAM-534). Do IBAN so o fim: quem confirma escreve-o inteiro. SECURITY DEFINER porque o kamba_breakglass nao le tabelas.'"
    )
    _so_para_a_consola(LER)


#: A cabeca das funcoes de uma loja: quem, porque, e o contexto dela.
CABECA = """
          IF v_operador IS NULL OR v_operador !~ '^[a-z][a-z0-9-]{1,31}$' THEN
            RAISE EXCEPTION 'quem decide tem de ter identidade' USING ERRCODE = 'check_violation';
          ELSIF p_motivo IS NULL OR NOT (length(btrim(p_motivo)) BETWEEN 5 AND 300 AND p_motivo !~ '([0-9][ .-]*){9}') THEN
            RAISE EXCEPTION 'o motivo leva 5 a 300 letras, sem telefone nem IBAN' USING ERRCODE = 'check_violation';
          END IF;
          PERFORM set_config('app.tenant_id', p_loja::text, true);"""


def _aprovar() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.mensalidade_aprovar(p_loja uuid, p_cobranca uuid, p_valor_minor bigint, p_motivo text, p_operador text)
        RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_operador text := lower(btrim(p_operador));
          v_ciclo    uuid;
          v_estado   text;
          v_valor    bigint;
          v_n        integer;
        BEGIN{CABECA}
          SELECT c.id INTO v_ciclo FROM {CICLOS} c JOIN {COBRANCAS} p ON p.billing_cycle_id = c.id AND p.tenant_id = c.tenant_id
           WHERE p.id = p_cobranca AND p.tenant_id = p_loja FOR UPDATE OF c;
          IF v_ciclo IS NULL THEN
            RETURN 'mensalidade_desconhecida';
          END IF;
          -- Relidos com a tranca: outra pessoa pode ter aprovado entretanto.
          SELECT p.estado, p.amount_minor INTO v_estado, v_valor FROM {COBRANCAS} p WHERE p.id = p_cobranca;
          IF v_estado = 'paga' THEN
            RETURN 'mensalidade_ja_paga';
          ELSIF p_valor_minor IS DISTINCT FROM v_valor THEN
            RETURN 'mensalidade_valor_nao_bate';
          END IF;
          INSERT INTO {APROVACOES} (tenant_id, charge_id, actor_id, motivo, valor_minor, pessoa)
          VALUES (p_loja, p_cobranca, {ACTOR}, btrim(p_motivo), v_valor, v_operador)
          ON CONFLICT (charge_id, actor_id) DO NOTHING;
          IF NOT FOUND THEN
            RETURN 'mensalidade_mesma_pessoa';
          END IF;
          -- A linha no `audit_log`, na transaccao da decisao.
          PERFORM platform.audit_append(p_loja, 'staff', v_operador, 'payment.manual_confirm', 'billing_ops_approvals', p_cobranca::text, NULL,
              sha256(convert_to(p_cobranca::text || chr(31) || v_valor::text || chr(31) || btrim(p_motivo), 'UTF8')));
          SELECT count(DISTINCT a.actor_id) INTO v_n FROM {APROVACOES} a WHERE a.charge_id = p_cobranca AND a.valor_minor = v_valor;
          RETURN CASE WHEN v_n >= 2 THEN 'mensalidade_paga' ELSE 'mensalidade_falta_outra' END;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {APROVAR} IS "
        "'Uma pessoa da KAMBA diz que viu no extracto o dinheiro de um mes (KAM-534). Com a segunda, o servico de pagamentos da-o por "
        "pago: o registo de pagamentos so ele o escreve. So o kamba_breakglass a executa.'"
    )
    _so_para_a_consola(APROVAR)


def _acrescentar() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.mensalidade_acrescentar(p_loja uuid, p_modulo text, p_valor_minor bigint, p_ate date,
                                                          p_total_visto bigint, p_motivo text, p_operador text)
        RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_operador text := lower(btrim(p_operador));
          v_inicio   date;
          v_preco    bigint;
          v_item     uuid;
          v_total    bigint;
        BEGIN{CABECA}
          PERFORM 1 FROM {SUBSCRICOES} s WHERE s.tenant_id = p_loja AND s.estado <> 'cancelada' FOR UPDATE;
          IF NOT FOUND THEN
            RETURN 'mensalidade_sem_loja';
          END IF;
          v_inicio := platform.mensalidade_proximo_inicio(p_loja, {HOJE});
          IF p_ate <= v_inicio THEN
            RETURN 'mensalidade_acaba_cedo';
          ELSIF p_modulo IS NULL AND coalesce(p_valor_minor, 0) <= 0 THEN
            RETURN 'mensalidade_so_para_cima';
          ELSIF p_modulo IS NOT NULL THEN
            IF p_modulo IN ('servicos', 'vendedor') THEN
              RETURN 'mensalidade_modulo_fechado';
            END IF;
            SELECT CASE WHEN p.valido_ate IS NULL OR p.valido_ate > v_inicio THEN p.valor_minor END INTO v_preco FROM {PRECARIO} p
             WHERE p.plano = 'modulo_' || p_modulo AND p.valido_de <= v_inicio ORDER BY p.valido_de DESC LIMIT 1;
            IF coalesce(v_preco, 0) <= 0 THEN
              RETURN 'mensalidade_modulo_sem_preco';
            ELSIF EXISTS (SELECT 1 FROM {ITENS} i WHERE i.tenant_id = p_loja AND i.modulo = p_modulo
                           AND (i.valido_ate IS NULL OR i.valido_ate > v_inicio)) THEN
              RETURN 'mensalidade_modulo_ja_ligado';
            END IF;
          END IF;
          BEGIN
            -- Um acordo novo substitui o que houver, a partir do mesmo mes: nunca se somam dois.
            UPDATE {ITENS} i
               SET valido_ate = greatest(i.valido_de, v_inicio), acabado_por = v_operador, acabado_motivo = btrim(p_motivo),
                   acabado_at = now()
             WHERE p_modulo IS NULL AND i.tenant_id = p_loja AND i.tipo = 'acordo' AND (i.valido_ate IS NULL OR i.valido_ate > v_inicio);
            INSERT INTO {ITENS} (tenant_id, tipo, modulo, valor_minor, valido_de, valido_ate, motivo, criado_por)
            VALUES (p_loja, CASE WHEN p_modulo IS NULL THEN 'acordo' ELSE 'modulo' END, p_modulo,
                    CASE WHEN p_modulo IS NULL THEN p_valor_minor END, v_inicio, p_ate, btrim(p_motivo), v_operador)
            RETURNING id INTO v_item;
            SELECT CASE WHEN bool_or(m.tipo = 'base') THEN sum(m.valor_minor)::bigint END INTO v_total
              FROM platform.mensalidade_parcelas(p_loja, v_inicio) m;
            -- Quem decide viu um total. Se nao e este, alguma coisa mudou entretanto, e nada fica.
            IF v_total IS DISTINCT FROM p_total_visto THEN
              RAISE EXCEPTION USING ERRCODE = 'KT534';
            END IF;
          EXCEPTION WHEN SQLSTATE 'KT534' THEN
            RETURN 'mensalidade_total_nao_bate';
          END;
          IF p_modulo IS NOT NULL THEN
            INSERT INTO platform.entitlements (tenant_id, modulo, ativo) VALUES (p_loja, p_modulo, true)
            ON CONFLICT (tenant_id, modulo) DO UPDATE SET ativo = true;
          END IF;
          -- A linha no `audit_log`, na transaccao da decisao.
          PERFORM platform.audit_append(p_loja, 'staff', v_operador, 'price.update', 'subscription_items', v_item::text, NULL,
              sha256(convert_to(coalesce(p_modulo, 'acordo') || chr(31) || v_total::text || chr(31) || btrim(p_motivo), 'UTF8')));
          RETURN CASE WHEN p_modulo IS NULL THEN 'mensalidade_acordo' ELSE 'mensalidade_modulo' END;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {ACRESCENTAR} IS "
        "'Uma pessoa da KAMBA poe um acordo, ou liga um modulo com preco decidido, a contar do mes seguinte (KAM-534). O total que "
        "viu vai com a decisao. O mes aberto nao muda. So o kamba_breakglass a executa.'"
    )
    _so_para_a_consola(ACRESCENTAR)


def _acabar() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.mensalidade_acabar(p_loja uuid, p_item uuid, p_motivo text, p_operador text)
        RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_operador text := lower(btrim(p_operador));
          v_inicio   date;
        BEGIN{CABECA}
          PERFORM 1 FROM {SUBSCRICOES} s WHERE s.tenant_id = p_loja FOR UPDATE;
          v_inicio := platform.mensalidade_proximo_inicio(p_loja, {HOJE});
          UPDATE {ITENS} i
             SET valido_ate = greatest(i.valido_de, v_inicio), acabado_por = v_operador, acabado_motivo = btrim(p_motivo),
                 acabado_at = now()
           WHERE i.id = p_item AND i.tenant_id = p_loja AND (i.valido_ate IS NULL OR i.valido_ate > greatest(i.valido_de, v_inicio));
          IF NOT FOUND THEN
            RETURN 'mensalidade_item_desconhecido';
          END IF;
          -- A linha no `audit_log`, na transaccao da decisao.
          PERFORM platform.audit_append(p_loja, 'staff', v_operador, 'price.update', 'subscription_items', p_item::text, NULL,
              sha256(convert_to('acabou' || chr(31) || v_inicio::text || chr(31) || btrim(p_motivo), 'UTF8')));
          RETURN 'mensalidade_acabada';
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {ACABAR} IS "
        "'Uma pessoa da KAMBA acaba um acordo ou desliga um modulo, a contar do mes seguinte (KAM-534). O modulo continua ligado ate "
        "la; desliga-o a volta da regua. So o kamba_breakglass a executa.'"
    )
    _so_para_a_consola(ACABAR)


def _avisado() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.mensalidade_avisado(p_loja uuid, p_passo uuid, p_motivo text, p_operador text)
        RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_operador text := lower(btrim(p_operador));
        BEGIN{CABECA}
          IF p_passo IS NULL THEN
            -- O valor novo, dito de viva voz.
            UPDATE {SUBSCRICOES} s
               SET avisado_desde = v.inicio, avisado_valor_minor = v.total
              FROM (SELECT n.inicio, (SELECT sum(m.valor_minor)::bigint FROM platform.mensalidade_parcelas(p_loja, n.inicio) m
                                      HAVING bool_or(m.tipo = 'base')) AS total
                      FROM (SELECT platform.mensalidade_proximo_inicio(p_loja, {HOJE}) AS inicio) n) v
             WHERE s.tenant_id = p_loja AND v.total IS NOT NULL;
          ELSE
            UPDATE {PASSOS} d SET entregue_at = now(), entregue_por = v_operador
             WHERE d.id = p_passo AND d.tenant_id = p_loja AND d.canal IS NOT NULL AND d.entregue_at IS NULL;
          END IF;
          IF NOT FOUND THEN
            RETURN 'mensalidade_aviso_desconhecido';
          END IF;
          -- A linha no `audit_log`, na transaccao da decisao.
          PERFORM platform.audit_append(p_loja, 'staff', v_operador, 'review.acesso', 'billing_dunning_steps', coalesce(p_passo, p_loja)::text || '-avisado', NULL,
              sha256(convert_to(coalesce(p_passo, p_loja)::text || chr(31) || btrim(p_motivo), 'UTF8')));
          RETURN 'mensalidade_avisado';
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {AVISADO} IS "
        "'Uma pessoa da KAMBA diz que avisou o dono, porque o SMS nao lhe chegou (KAM-534): de um passo da regua, ou, sem passo, do "
        "valor novo. A paragem so conta a partir daqui. So o kamba_breakglass a executa.'"
    )
    _so_para_a_consola(AVISADO)


def _conta_propor() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.mensalidade_conta_propor(p_banco text, p_titular text, p_iban text, p_operador text)
        RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        BEGIN
          PERFORM pg_advisory_xact_lock(hashtextextended('{CONTAS_PROPOSTAS}', 0));
          UPDATE {CONTAS_PROPOSTAS} SET estado = 'desistida' WHERE estado = 'proposta';
          INSERT INTO {CONTAS_PROPOSTAS} (banco, titular, iban, proposta_por)
          VALUES (btrim(p_banco), btrim(p_titular), upper(replace(p_iban, ' ', '')), lower(btrim(p_operador)));
          RETURN 'conta_proposta';
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {PROPOR_CONTA} IS "
        "'Uma pessoa propoe a conta onde a KAMBA recebe a mensalidade (KAM-534). Nada muda ate outra a confirmar. So o "
        "kamba_breakglass a executa.'"
    )
    _so_para_a_consola(PROPOR_CONTA)


def _conta_confirmar() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.mensalidade_conta_confirmar(p_mudanca uuid, p_iban text, p_operador text)
        RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_operador text := lower(btrim(p_operador));
          v_mudanca  {CONTAS_PROPOSTAS};
          v_conta    uuid;
        BEGIN
          PERFORM pg_advisory_xact_lock(hashtextextended('{CONTAS_PROPOSTAS}', 0));
          SELECT * INTO v_mudanca FROM {CONTAS_PROPOSTAS} c WHERE c.id = p_mudanca AND c.estado = 'proposta' FOR UPDATE;
          IF NOT FOUND THEN
            RETURN 'conta_desconhecida';
          ELSIF v_mudanca.proposta_por = v_operador THEN
            RETURN 'conta_mesma_pessoa';
          ELSIF upper(replace(p_iban, ' ', '')) IS DISTINCT FROM v_mudanca.iban THEN
            RETURN 'conta_nao_bate';
          END IF;
          PERFORM set_config('app.conta_da_kamba', 'on', true);
          UPDATE {CONTAS} SET estado = 'revogado' WHERE beneficiary_kind = 'plataforma_receita_propria' AND estado = 'ativo';
          INSERT INTO {CONTAS} (beneficiary_kind, provider, webhook_token, estado, banco, titular, iban)
          -- A conta manual nao tem avisos do banco; a coluna pede um token, e este nao se diz a ninguem.
          VALUES ('plataforma_receita_propria', 'manual',
                  encode(sha256(convert_to(gen_random_uuid()::text || gen_random_uuid()::text, 'UTF8')), 'hex'),
                  'ativo', v_mudanca.banco, v_mudanca.titular, v_mudanca.iban)
          RETURNING id INTO v_conta;
          PERFORM set_config('app.conta_da_kamba', 'off', true);
          UPDATE {CONTAS_PROPOSTAS} SET estado = 'confirmada', confirmada_por = v_operador, confirmada_at = now(), account_id = v_conta
           WHERE id = v_mudanca.id;
          RETURN 'conta_confirmada';
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {CONFIRMAR_CONTA} IS "
        "'Outra pessoa, que escreve o IBAN inteiro, poe em uso a conta onde a KAMBA recebe (KAM-534). Os meses abertos ficam com a "
        "conta que mostraram. So o kamba_breakglass a executa.'"
    )
    _so_para_a_consola(CONFIRMAR_CONTA)


def _so_para_a_consola(funcao: str) -> None:
    op.execute(f"REVOKE ALL ON FUNCTION {funcao} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {funcao} TO kamba_breakglass")


# ---------------------------------------------------------------- downgrade


def downgrade() -> None:
    # Sob `FORCE` sem contexto, o dono conta zero (a licao do KAM-050).
    for tabela in (PASSOS, ITENS, PARCELAS_DO_CICLO):
        op.execute(f"ALTER TABLE {tabela} NO FORCE ROW LEVEL SECURITY")
    op.execute(
        f"""
        DO $guarda$
        BEGIN
          IF EXISTS (SELECT 1 FROM {PASSOS} WHERE passo IN ('pedido', 'paragem') OR entregue_at IS NOT NULL)
             OR EXISTS (SELECT 1 FROM {ITENS}) OR EXISTS (SELECT 1 FROM {PARCELAS_DO_CICLO}) THEN
            RAISE EXCEPTION 'downgrade da mensalidade recusado: ha avisos ou parcelas de lojas, e apagavam-se (KAM-534)'
              USING ERRCODE = 'object_not_in_prerequisite_state';
          END IF;
        END $guarda$
        """
    )
    op.execute(f"ALTER TABLE {PASSOS} FORCE ROW LEVEL SECURITY")
    for funcao in (CONFIRMAR_CONTA, PROPOR_CONTA, AVISADO, ACABAR, ACRESCENTAR, APROVAR, LER, PROXIMO, PARCELAS):
        op.execute(f"DROP FUNCTION {funcao}")
    op.execute(f"DELETE FROM {PRECARIO} WHERE plano = 'vendedor' AND valido_de = DATE '2026-12-23'")
    op.execute(f"REVOKE SELECT ON {PRECARIO} FROM kamba_app")
    op.execute(f"DROP TABLE {VOLTAS}")
    op.execute(f"REVOKE SELECT (banco, titular, iban, criado_at) ON {CONTAS} FROM kamba_pay")
    op.execute(f"DROP POLICY conta_da_kamba ON {CONTAS}")
    op.execute(f"DROP TABLE {CONTAS_PROPOSTAS}")
    op.execute(f"DROP POLICY pay_billing_cobrancas ON {COBRANCAS}")
    op.execute(f"DROP POLICY pay_billing_aprovacoes ON {APROVACOES}")
    op.execute(f"ALTER TABLE {APROVACOES} DROP COLUMN pessoa")
    # Os avisos do gatilho novo saem com ele: sao registo de envio, e nao de dinheiro.
    op.execute("ALTER TABLE platform.owner_notices NO FORCE ROW LEVEL SECURITY")
    op.execute("DELETE FROM platform.owner_notices WHERE gatilho = 'mensalidade'")
    op.execute("ALTER TABLE platform.owner_notices FORCE ROW LEVEL SECURITY")
    _gatilho_da_0132()
    op.execute(f"REVOKE UPDATE (executado_at, canal, entregue_at, entregue_por) ON {PASSOS} FROM kamba_batch")
    op.execute(f"REVOKE SELECT (tenant_id, billing_cycle_id, passo, entregue_at) ON {PASSOS} FROM kamba_app")
    op.execute(f"ALTER TABLE {PASSOS} DROP COLUMN entregue_at, DROP COLUMN entregue_por")
    _passos_da_0062()
    rls.disable_tenant_rls("billing_cycle_items")
    op.execute(f"DROP TABLE {PARCELAS_DO_CICLO}")
    op.execute(f"DROP FUNCTION {SOMA}")
    op.execute(f"ALTER TABLE {CICLOS} DROP COLUMN pagar_para")
    rls.disable_tenant_rls("subscription_items")
    op.execute(f"DROP TABLE {ITENS}")
    op.execute(
        f"""
        ALTER TABLE {SUBSCRICOES}
          DROP CONSTRAINT subscriptions_cobrar_desde_ck, DROP CONSTRAINT subscriptions_avisado_ck,
          DROP COLUMN teste_ate, DROP COLUMN cobrar_desde, DROP COLUMN assistente_parado_em,
          DROP COLUMN avisado_valor_minor, DROP COLUMN avisado_desde
        """
    )
