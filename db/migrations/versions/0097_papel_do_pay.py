"""Papel proprio do servico de pagamentos (KAM-288).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## Porque

Ate aqui o `services/pay` (KAM-278) cobrava, lia o *ledger* e consumia o
`order.created` como `kamba_app` (decisao 4A do KAM-277, so `staging`). O
`kamba_app` e o papel dos turnos do agente e do COM: no tenant em que esta le
oitenta e quatro tabelas, escreve encomendas e cria cobrancas de assinatura. O
fundador decidiu a 2026-12-03 (respostas 1A, 2A e 3A do bloco) um papel so para
as cobrancas de encomenda, o `kamba_pay_encomendas`, criado pelo `bootstrap`
(o `kamba_migrator` nao tem `CREATEROLE`) e sem herdar de ninguem. O `kamba_pay`
nao ganha nada.

## O que o papel alcanca (1A)

Por coluna, e so o que as consultas do servico leem (`services/pay/src/sql.ts`,
`reconciliacao.ts`) e os gatilhos `SECURITY INVOKER` que um `INSERT` de cobranca
dispara (o G-1 le o `beneficiary_kind`; o do tecto, a `0065`, le o tecto e o total
da encomenda):

* `orders_mirror`: le sete colunas, **nao escreve**;
* `payment_accounts`: le oito, sem o `webhook_token`, o `checklist`, o `iec`, a
  `liquidacao_destino` e as `manual_instrucoes`;
* `trust_level`: le tres;
* `payment_charges`: le doze e insere onze, **sem o `billing_cycle_id`**;
* `payment_events`: le as quatro do G7;
* o consumo do `order.created`, igual ao do `kamba_pay` da `0051`: `events_log`,
  `events_consumed` e a DLQ com as tres colunas do `ON CONFLICT`;
* `EXECUTE` na `append_payment_event`, a unica porta de escrita do *ledger*.

E uma politica **restritiva**, `pay_encomendas_sem_ciclos`, na `payment_charges`
e na `payment_events`: a `tenant_iso` (que e `TO public`) mostrava-lhe as
cobrancas de assinatura da propria loja, e a politica tira-as. O *ledger* de um
ciclo ja estava fechado pelo `payment_events_billing_papel` (so o `kamba_pay`).

## As lojas a reconciliar (2A)

A reconciliacao atravessa lojas. A funcao `pay_lojas_a_reconciliar` e
`SECURITY DEFINER` e devolve **so** o `tenant_id` das lojas com conta `pme` desse
facilitador num estado que pode cobrar (`ativo` ou `teste_sandbox_ok`, os do
`ESTADOS_QUE_OCUPAM` e do indice unico parcial da `0027`). **Os estados sao da
funcao e nao de quem chama**: com eles livres, o papel listava as lojas com conta
em qualquer estado, e escolhia depois o contexto de cada uma. O servico le cada
conta depois, como sempre, sob a RLS. E o padrao D1-A do KAM-236 e da
`0084`: o dono das tabelas esta sob `FORCE`, e so ve as contas de todos com a
politica `pay_lojas_busca`, so dele, so de leitura e so com a variavel
`app.pay_lojas_busca` que a funcao liga antes da consulta e desliga depois. A
variavel ligada a mao por outro papel nao lhe abre nada (a politica nao e dele).
O que ela abriria e codigo do dono a ler a `payment_accounts` na mesma
transaccao: uma funcao `SECURITY DEFINER` ou uma vista sem `security_invoker` que
a leia, ou que chegue a uma funcao ou gatilho que a le (hoje o G-1 da
`payment_charges` e a `resolve_webhook_token`). O `test_papel_do_pay` fixa as
funcoes que leem a conta e recusa uma `SECURITY DEFINER` que lhes chegue.

**Por extenso e nao num `for`**: o gate 3b le a revisao sem a correr.

## O `downgrade` (3A)

Repoe a `0096` exacta, instrucao a instrucao, na ordem inversa. O papel continua
a existir, porque nasce do `bootstrap`, mas sem privilegio nenhum: numa base em
`0096` o servico volta a cadeia do `kamba_app`.

## Numero

`0097`, sobre a `0096` do KAM-286.
"""

from __future__ import annotations

from alembic import op

revision = "0097"
down_revision = "0096"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("GRANT USAGE ON SCHEMA platform TO kamba_pay_encomendas")

    # A encomenda a cobrar, e o total que o gatilho do tecto compara.
    op.execute(
        "GRANT SELECT (id, tenant_id, total_minor, currency, estado, confirmacao_dono, "
        "numero_publico) ON platform.orders_mirror TO kamba_pay_encomendas"
    )
    # A conta da loja: sem o segredo do callback nem os dados de liquidacao.
    op.execute(
        "GRANT SELECT (id, tenant_id, provider, estado, beneficiary_kind, entidade, pos_id, "
        "credenciais_ref) ON platform.payment_accounts TO kamba_pay_encomendas"
    )
    op.execute(
        "GRANT SELECT (tenant_id, tecto_pedido_minor, currency) ON platform.trust_level "
        "TO kamba_pay_encomendas"
    )
    # A cobranca de encomenda, com a referencia ja no `INSERT`; sem `billing_cycle_id`.
    op.execute(
        "GRANT SELECT (id, tenant_id, order_id, tentativa, account_id, provider, metodo, "
        "referencia, amount_minor, currency, valid_until, estado) "
        "ON platform.payment_charges TO kamba_pay_encomendas"
    )
    op.execute(
        "GRANT INSERT (id, tenant_id, order_id, tentativa, account_id, provider, metodo, "
        "referencia, amount_minor, currency, valid_until) "
        "ON platform.payment_charges TO kamba_pay_encomendas"
    )
    # O G7: esta entrega ja esta no ledger?
    op.execute(
        "GRANT SELECT (provider, account_id, provider_event_id, tipo_evento) "
        "ON platform.payment_events TO kamba_pay_encomendas"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION platform.append_payment_event(uuid, text, uuid, bigint, "
        "text, boolean, text, text, text, uuid, text, jsonb, timestamptz) "
        "TO kamba_pay_encomendas"
    )

    # O consumo do `order.created`, como o do `kamba_pay` (0051).
    op.execute("GRANT SELECT ON platform.events_log TO kamba_pay_encomendas")
    op.execute("GRANT SELECT, INSERT ON platform.events_consumed TO kamba_pay_encomendas")
    op.execute("GRANT INSERT ON platform.events_dlq TO kamba_pay_encomendas")
    op.execute(
        "GRANT SELECT (consumer, event_id, estado) ON platform.events_dlq "
        "TO kamba_pay_encomendas"
    )

    # As cobrancas de assinatura da propria loja ficam de fora.
    op.execute(
        "CREATE POLICY pay_encomendas_sem_ciclos ON platform.payment_charges "
        "AS RESTRICTIVE FOR ALL TO kamba_pay_encomendas "
        "USING (billing_cycle_id IS NULL) WITH CHECK (billing_cycle_id IS NULL)"
    )
    op.execute(
        "CREATE POLICY pay_encomendas_sem_ciclos ON platform.payment_events "
        "AS RESTRICTIVE FOR ALL TO kamba_pay_encomendas "
        "USING (billing_cycle_id IS NULL) WITH CHECK (billing_cycle_id IS NULL)"
    )

    # As lojas a reconciliar: so o tenant, pela porta do dono (0084).
    op.execute(
        "CREATE POLICY pay_lojas_busca ON platform.payment_accounts FOR SELECT "
        "TO kamba_migrator USING (current_setting('app.pay_lojas_busca', true) = 'on')"
    )
    op.execute(
        """
        CREATE FUNCTION platform.pay_lojas_a_reconciliar(p_provider text)
          RETURNS SETOF uuid
          LANGUAGE plpgsql SECURITY DEFINER
          SET search_path = pg_catalog, platform AS $func$
        BEGIN
          PERFORM set_config('app.pay_lojas_busca', 'on', true);
          RETURN QUERY
            SELECT DISTINCT a.tenant_id FROM platform.payment_accounts a
             WHERE a.provider = p_provider AND a.estado IN ('ativo', 'teste_sandbox_ok')
               AND a.beneficiary_kind = 'pme' AND a.tenant_id IS NOT NULL
             ORDER BY a.tenant_id;
          PERFORM set_config('app.pay_lojas_busca', 'off', true);
          RETURN;
        END
        $func$
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION platform.pay_lojas_a_reconciliar(text) FROM PUBLIC"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION platform.pay_lojas_a_reconciliar(text) "
        "TO kamba_pay_encomendas"
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION platform.pay_lojas_a_reconciliar(text)")
    op.execute("DROP POLICY pay_lojas_busca ON platform.payment_accounts")
    op.execute("DROP POLICY pay_encomendas_sem_ciclos ON platform.payment_events")
    op.execute("DROP POLICY pay_encomendas_sem_ciclos ON platform.payment_charges")

    op.execute("REVOKE ALL ON platform.events_dlq FROM kamba_pay_encomendas")
    op.execute("REVOKE ALL ON platform.events_consumed FROM kamba_pay_encomendas")
    op.execute("REVOKE ALL ON platform.events_log FROM kamba_pay_encomendas")

    op.execute(
        "REVOKE EXECUTE ON FUNCTION platform.append_payment_event(uuid, text, uuid, bigint, "
        "text, boolean, text, text, text, uuid, text, jsonb, timestamptz) "
        "FROM kamba_pay_encomendas"
    )
    op.execute("REVOKE ALL ON platform.payment_events FROM kamba_pay_encomendas")
    op.execute("REVOKE ALL ON platform.payment_charges FROM kamba_pay_encomendas")
    op.execute("REVOKE ALL ON platform.trust_level FROM kamba_pay_encomendas")
    op.execute("REVOKE ALL ON platform.payment_accounts FROM kamba_pay_encomendas")
    op.execute("REVOKE ALL ON platform.orders_mirror FROM kamba_pay_encomendas")
    op.execute("REVOKE USAGE ON SCHEMA platform FROM kamba_pay_encomendas")
