"""KAM-044: uma encomenda so fica paga com o pagamento dela no registo do PAY.

A `0030` exige, no `COMMIT`, um evento com recibo de consumo neste tenant. Faltava-lhe duas coisas, por escrito na
verificacao do bloco: que o recibo fosse **desta** encomenda, e que o pagamento tivesse sido autenticado. Com o recibo
de outra encomenda da mesma loja, a transicao passava.

A `0035` pos a FK que faltava (`payment_events.order_id` para a `orders_mirror`), e desde ai a prova le-se:

| O que se exige | Onde |
|---|---|
| o recibo do evento e o desta encomenda | `events_consumed.agregado_tipo` e `agregado_id` |
| ha um `pagamento_confirmado` dela | `payment_events`, que so a `append_payment_event` escreve |
| confirmado pela via que a causa diz | `hmac` ou `consulta` no `payment.confirmed`, `manual` no `payment.manual_confirmed` |

**O `authn_ok` nao se volta a ler aqui**: o `CHECK` `confirmar_exige_autenticacao` da `0029` ja recusa um
`pagamento_confirmado` sem ele.

## Porque e um *trigger* a parte

Pela razao da `0071`: o `downgrade` e um `DROP`, sem copiar o corpo do `order_estado_exige_log`. Le como quem escreveu
a encomenda (`SECURITY INVOKER`): o `kamba_app` ja le as duas tabelas, dentro da RLS da loja.

## O que nao prova

O `events_consumed` e do `kamba_app`, que o pode escrever. O que ele nao escreve a mao e o `payment_events`, e e essa
a metade que vale contra um erro no consumidor.
"""

from __future__ import annotations

from alembic import op

revision = "0221"
down_revision = "0220"
branch_labels = None
depends_on = None
# O consumidor da versao anterior ja cumpre as tres: o registo escreve-se antes do evento.
fase = "expand"

ENCOMENDAS = "platform.orders_mirror"
VOLTAS = "platform.payment_checks"
EVENTOS = "platform.payment_events"


def upgrade() -> None:
    # A FK da `0035` nao cria indice, e a pergunta corre em cada encomenda que fica paga.
    op.execute(
        f"CREATE INDEX payment_events_confirmado_idx ON {EVENTOS} (tenant_id, order_id) "
        "WHERE tipo_evento = 'pagamento_confirmado'"
    )
    op.execute(
        """
        CREATE FUNCTION platform.order_paga_exige_prova() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE v_log platform.order_state_log;
        BEGIN
          SELECT * INTO v_log
            FROM platform.order_state_log l
           WHERE l.tenant_id = NEW.tenant_id AND l.order_id = NEW.id AND l.version = NEW.version;
          IF NOT FOUND THEN
            RAISE EXCEPTION
              'orders_mirror: a passagem a paga da version % nao tem order_state_log (KAM-044)', NEW.version
              USING ERRCODE = 'KA005';
          END IF;
          IF NOT EXISTS (
               SELECT 1 FROM platform.events_consumed c
                WHERE c.tenant_id = NEW.tenant_id
                  AND c.event_id::text = btrim(v_log.evento_id)
                  AND c.agregado_tipo = 'order' AND c.agregado_id = NEW.id::text) THEN
            RAISE EXCEPTION
              'orders_mirror: o evento % que paga esta encomenda nao e dela (criterio 3 do KAM-044)', v_log.evento_id
              USING ERRCODE = 'KA006';
          END IF;
          IF NOT EXISTS (
               SELECT 1 FROM platform.payment_events p
                WHERE p.tenant_id = NEW.tenant_id AND p.order_id = NEW.id
                  AND p.tipo_evento = 'pagamento_confirmado'
                  AND (p.authn_method = 'manual') = (v_log.causa = 'payment.manual_confirmed')) THEN
            RAISE EXCEPTION
              'orders_mirror: paga por % sem o pagamento confirmado no registo do PAY (criterio 3 do KAM-044, ADR-013)',
              v_log.causa
              USING ERRCODE = 'KA006';
          END IF;
          RETURN NULL;
        END $$
        """
    )
    op.execute(
        "COMMENT ON FUNCTION platform.order_paga_exige_prova() IS "
        "'No COMMIT, uma encomenda que passa a paga tem o recibo do evento dela e um pagamento_confirmado dela no "
        "registo do PAY, pela via que a causa diz (KAM-044 criterio 3, ADR-013).'"
    )
    op.execute("REVOKE ALL ON FUNCTION platform.order_paga_exige_prova() FROM PUBLIC")
    op.execute(
        f"""
        CREATE CONSTRAINT TRIGGER order_paga_exige_prova
          AFTER UPDATE ON {ENCOMENDAS}
          DEFERRABLE INITIALLY DEFERRED
          FOR EACH ROW
          WHEN (NEW.estado = 'paga' AND OLD.estado IS DISTINCT FROM NEW.estado)
          EXECUTE FUNCTION platform.order_paga_exige_prova()
        """
    )
    op.execute(f"ALTER TABLE {ENCOMENDAS} ENABLE ALWAYS TRIGGER order_paga_exige_prova")


    # A hora da ultima reconciliacao que correu bem (criterio 7), ao lado das outras duas tarefas da `0173`.
    op.execute(f"ALTER TABLE {VOLTAS} DROP CONSTRAINT payment_checks_verificacao_ck")
    op.execute(
        f"ALTER TABLE {VOLTAS} ADD CONSTRAINT payment_checks_verificacao_ck "
        "CHECK (verificacao IN ('registo', 'anomalias', 'encomendas'))"
    )
    op.execute(f"INSERT INTO {VOLTAS} (verificacao) VALUES ('encomendas')")
    op.execute(
        f"COMMENT ON TABLE {VOLTAS} IS "
        "'Quando correu pela ultima vez a verificacao do registo dos pagamentos, a procura de anomalias (KAM-533) e a "
        "reconciliacao das encomendas (KAM-044), e quando correu sem falhas. Uma linha por tarefa, posta pela revisao. "
        "Encontrar uma anomalia nao e falhar.'"
    )


def downgrade() -> None:
    op.execute(f"DELETE FROM {VOLTAS} WHERE verificacao = 'encomendas'")
    op.execute(f"ALTER TABLE {VOLTAS} DROP CONSTRAINT payment_checks_verificacao_ck")
    op.execute(
        f"ALTER TABLE {VOLTAS} ADD CONSTRAINT payment_checks_verificacao_ck CHECK (verificacao IN ('registo', 'anomalias'))"
    )
    op.execute(
        f"COMMENT ON TABLE {VOLTAS} IS "
        "'Quando correu pela ultima vez a verificacao do registo dos pagamentos e a procura de anomalias, e quando correu "
        "sem falhas (KAM-533). Uma linha por tarefa, posta pela revisao. Encontrar uma anomalia nao e falhar.'"
    )
    op.execute(f"DROP TRIGGER order_paga_exige_prova ON {ENCOMENDAS}")
    op.execute("DROP FUNCTION platform.order_paga_exige_prova()")
    op.execute("DROP INDEX platform.payment_events_confirmado_idx")
