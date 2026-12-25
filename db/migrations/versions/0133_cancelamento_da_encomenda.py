"""O cliente cancela uma encomenda: a aresta, os pedidos das pagas e a versao do evento (KAM-399).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

Tres coisas, e nenhuma muda o que ja corre enquanto a `COM_CANCELAMENTO` estiver desligada:

* a aresta `aguarda_pagamento -> cancelada`. Uma encomenda por pagar so saia dali paga ou
  expirada. O `criada -> cancelada` ja existe desde a `0030`;
* a `order_cancel_requests`: o pedido de cancelar uma encomenda **paga**, que e o dono que decide.
  Um por decidir de cada vez, e a decisao nao se reescreve;
* o `agr_vendedor` passa a receber a `v4` do `order.exception`, que diz o pedido ao dono e a
  decisao ao cliente. E a subscricao da `0120`: so sobe a versao, e por isso o `desde` da `0131`
  nao muda. Ninguem emite a `v4` com a flag desligada.

## O `downgrade`

**Recusa** se ha pedidos guardados, porque os apagava, ou se alguma encomenda ja passou de
`aguarda_pagamento` a `cancelada`: o registo dela ficava com um passo que o grafo nao tem.

Assenta na `0131`. **Se a `0132` (KAM-483) entrar primeiro, e nela que passa a assentar.**
"""

from __future__ import annotations

import rls
from alembic import op

revision = "0133"
down_revision = "0132"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao le a tabela nem pede a aresta.
fase = "expand"

PEDIDOS = "platform.order_cancel_requests"
ENCOMENDAS = "platform.orders_mirror"
INSERT_DO_PEDIDO = ("tenant_id", "order_id", "decisao", "decidido_at", "decidido_por")
UPDATE_DO_PEDIDO = ("decisao", "decidido_at", "decidido_por")

#: O que o AGR passa a receber, na forma da `0052`: a `v4` no lugar da `v3` da `0120`.
LINHAS = (("agr_vendedor", "order.exception", "4", "transacao", "false"),)


def upgrade() -> None:
    op.execute(
        "INSERT INTO platform.order_state_graph (de, para, flag) "
        "VALUES ('aguarda_pagamento', 'cancelada', NULL)"
    )
    op.execute(
        f"""
        CREATE TABLE {PEDIDOS} (
          id            uuid NOT NULL DEFAULT gen_random_uuid()
                        CONSTRAINT order_cancel_requests_pkey PRIMARY KEY,
          tenant_id     uuid NOT NULL
                        CONSTRAINT order_cancel_requests_tenant_fk REFERENCES platform.tenants (id),
          order_id      uuid NOT NULL,
          pedido_at     timestamptz NOT NULL DEFAULT now(),
          decisao       text
                        CONSTRAINT order_cancel_requests_decisao_ck CHECK (decisao IN ('aceite', 'recusado')),
          decidido_at   timestamptz,
          decidido_por  text
                        CONSTRAINT order_cancel_requests_por_ck CHECK (decidido_por <> ''),
          CONSTRAINT order_cancel_requests_decidido_ck
            CHECK ((decisao IS NULL) = (decidido_at IS NULL) AND (decisao IS NULL) = (decidido_por IS NULL)),
          CONSTRAINT order_cancel_requests_order_fk FOREIGN KEY (tenant_id, order_id)
            REFERENCES {ENCOMENDAS} (tenant_id, id)
        )
        """
    )
    op.execute(
        f"CREATE UNIQUE INDEX order_cancel_requests_aberto_uq ON {PEDIDOS} (tenant_id, order_id) "
        "WHERE decisao IS NULL"
    )
    op.execute(f"CREATE INDEX order_cancel_requests_order_idx ON {PEDIDOS} (tenant_id, order_id, pedido_at)")
    op.execute(
        f"COMMENT ON TABLE {PEDIDOS} IS "
        "'O cliente pediu para cancelar uma encomenda paga (KAM-399). Sem decisao, espera pelo dono. Aceite, "
        "a encomenda passa a reembolso_pendente na mesma transaccao. A plataforma nao move dinheiro "
        "(ADR-004).'"
    )
    op.execute(
        f"COMMENT ON COLUMN {PEDIDOS}.decidido_por IS "
        "'Quem decidiu: dono:<id>, ops:<id>, ou regra_da_loja quando a definicao dela ja o permitia.'"
    )
    rls.enable_tenant_rls("order_cancel_requests")
    op.execute(f"REVOKE ALL ON {PEDIDOS} FROM PUBLIC")
    op.execute(
        f"GRANT SELECT, INSERT ({', '.join(INSERT_DO_PEDIDO)}), "
        f"UPDATE ({', '.join(UPDATE_DO_PEDIDO)}) ON {PEDIDOS} TO kamba_app"
    )
    op.execute(f"GRANT SELECT ON {PEDIDOS} TO kamba_batch")
    op.execute(
        "UPDATE platform.evt_subscricoes SET versao_max = 4 "
        "WHERE consumer = 'agr_vendedor' AND tipo = 'order.exception'"
    )


def _contar(tabela: str, condicao: str) -> int:
    # Com o `FORCE`, o dono das tabelas ve zero linhas, e o `downgrade` apagava em silencio (KAM-050).
    op.execute(f"ALTER TABLE {tabela} NO FORCE ROW LEVEL SECURITY")
    quantas = op.get_bind().exec_driver_sql(f"SELECT count(*) FROM {tabela} WHERE {condicao}").scalar_one()
    op.execute(f"ALTER TABLE {tabela} FORCE ROW LEVEL SECURITY")
    return int(quantas)


def downgrade() -> None:
    """Desce, e **recusa** se ha pedidos guardados ou encomendas canceladas por esta aresta."""
    pedidos = _contar(PEDIDOS, "true")
    canceladas = _contar("platform.order_state_log", "de = 'aguarda_pagamento' AND para = 'cancelada'")
    if pedidos or canceladas:
        raise RuntimeError(
            f"downgrade da {revision} recusado: ha {pedidos} pedido(s) de cancelamento e {canceladas} "
            "encomenda(s) canceladas a partir de aguarda_pagamento. Descer apagava os pedidos e deixava no "
            "registo um passo que o grafo nao tem."
        )
    op.execute(
        "UPDATE platform.evt_subscricoes SET versao_max = 3 "
        "WHERE consumer = 'agr_vendedor' AND tipo = 'order.exception'"
    )
    op.execute(f"DROP TABLE {PEDIDOS}")
    op.execute("DELETE FROM platform.order_state_graph WHERE de = 'aguarda_pagamento' AND para = 'cancelada'")
