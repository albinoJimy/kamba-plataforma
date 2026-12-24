"""O meio de pagamento que o cliente escolheu, na encomenda (KAM-400).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## A coluna

`orders_mirror.meio_pagamento` diz por onde o cliente quer pagar: `transferencia`,
`multicaixa_express`, `numerario_loja` ou `numerario_entrega`. **Nula** quando
ninguem perguntou, que e o caso de todas as encomendas de antes: o servico de
pagamentos usa entao a regra antiga, em que a conta do facilitador ganha.

Nao e o `metodo` da `payment_charges`. O `metodo` e como a cobranca foi feita; o
meio e a escolha, e muda enquanto a encomenda nao esta paga. Por isso o `kamba_app`
tem `UPDATE` nesta coluna, e quem a muda emite `order.payment_method_changed` na
mesma transaccao.

**O numerario na entrega so existe numa encomenda para entregar**, e e a base que o
diz (`orders_mirror_meio_na_entrega_ck`).

## Quem le

O `kamba_pay_encomendas` ganha o `SELECT` da coluna, a somar as
sete que a `0097` lhe deu, e mais nada.

## O `downgrade`

**Recusa** se ha encomendas com meio: sem a coluna, a cobranca que ainda nao saiu
ia pelo meio que o cliente nao escolheu.
"""

from __future__ import annotations

from alembic import op

revision = "0114"
down_revision = "0111"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao conhece a coluna.
fase = "expand"

ENCOMENDAS = "platform.orders_mirror"


def upgrade() -> None:
    op.execute(
        f"""
        ALTER TABLE {ENCOMENDAS}
          ADD COLUMN meio_pagamento text,
          ADD CONSTRAINT orders_mirror_meio_pagamento_ck
            CHECK (meio_pagamento IN ('transferencia', 'multicaixa_express', 'numerario_loja', 'numerario_entrega')),
          ADD CONSTRAINT orders_mirror_meio_na_entrega_ck
            CHECK (meio_pagamento IS DISTINCT FROM 'numerario_entrega' OR entrega_modo = 'entrega')
        """
    )
    op.execute(
        f"COMMENT ON COLUMN {ENCOMENDAS}.meio_pagamento IS "
        "'Por onde o cliente escolheu pagar (KAM-400). Nulo quando ninguem perguntou: a conta do "
        "facilitador ganha. Muda ate a encomenda estar paga, com order.payment_method_changed.'"
    )
    op.execute(f"GRANT UPDATE (meio_pagamento) ON {ENCOMENDAS} TO kamba_app")
    op.execute(f"GRANT SELECT (meio_pagamento) ON {ENCOMENDAS} TO kamba_pay_encomendas")


def downgrade() -> None:
    """Desce, e **recusa** se ha encomendas com meio escolhido."""
    # Com o `FORCE`, o dono ve zero linhas e a guarda passava sempre (KAM-050).
    op.execute(f"ALTER TABLE {ENCOMENDAS} NO FORCE ROW LEVEL SECURITY")
    linhas = (
        op.get_bind()
        .exec_driver_sql(f"SELECT count(*) FROM {ENCOMENDAS} WHERE meio_pagamento IS NOT NULL")
        .scalar_one()
    )
    op.execute(f"ALTER TABLE {ENCOMENDAS} FORCE ROW LEVEL SECURITY")
    if linhas:
        raise RuntimeError(
            f"downgrade da 0114 recusado: ha {linhas} encomenda(s) com o meio de pagamento escolhido, e sem a "
            "coluna a cobranca delas voltava a ir pela regra antiga. Decida o que lhes fazer antes de descer."
        )
    op.execute(
        f"""
        ALTER TABLE {ENCOMENDAS}
          DROP CONSTRAINT orders_mirror_meio_na_entrega_ck,
          DROP CONSTRAINT orders_mirror_meio_pagamento_ck,
          DROP COLUMN meio_pagamento
        """
    )
