"""O prazo que a loja deu a encomenda para ser paga (KAM-398).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## A coluna

`orders_mirror.prazo_reserva_min` e quantos minutos a encomenda guarda o stock a
espera do pagamento, a contar da criacao. Vem da definicao da loja para o meio que
o cliente escolheu (`reserva.prazo_*_min`), e grava-se na encomenda para que mudar a
definicao so valha para as seguintes. **Nula quer dizer as 24 h de sempre**: e o
caso de todas as encomendas de antes e de todas as lojas que nada escolheram.

Os limites sao os da decisao 9(a) do fundador (2026-12-22): 30 minutos a 72 horas.

O `kamba_app` tem `UPDATE` na coluna porque o cliente pode mudar de meio de
pagamento antes de pagar, e fica com o maior dos dois prazos.

## Quem le

O `kamba_pay_encomendas` ganha o `SELECT` desta coluna e do `criado_at`: e o
servico de pagamentos que poe o prazo na cobranca, e o tecto de 72 h conta-se da
criacao. O `kamba_batch` ja le a tabela inteira.

## O `downgrade`

**Recusa** se ha encomendas com prazo proprio: sem a coluna, a cobranca que ainda
nao saiu levava as 24 h, e nao o que o cliente leu antes de confirmar.
"""

from __future__ import annotations

from alembic import op

revision = "0116"
down_revision = "0115"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao conhece a coluna.
fase = "expand"

ENCOMENDAS = "platform.orders_mirror"


def upgrade() -> None:
    op.execute(
        f"""
        ALTER TABLE {ENCOMENDAS}
          ADD COLUMN prazo_reserva_min integer,
          ADD CONSTRAINT orders_mirror_prazo_reserva_ck
            CHECK (prazo_reserva_min BETWEEN 30 AND 4320)
        """
    )
    op.execute(
        f"COMMENT ON COLUMN {ENCOMENDAS}.prazo_reserva_min IS "
        "'Minutos que a encomenda guarda o stock a espera do pagamento, a contar da criacao (KAM-398). "
        "Nulo sao as 24 h de omissao. Copia da definicao da loja no momento da compra.'"
    )
    op.execute(f"GRANT UPDATE (prazo_reserva_min) ON {ENCOMENDAS} TO kamba_app")
    op.execute(f"GRANT SELECT (prazo_reserva_min, criado_at) ON {ENCOMENDAS} TO kamba_pay_encomendas")


def downgrade() -> None:
    """Desce, e **recusa** se ha encomendas com prazo proprio."""
    # Com o `FORCE`, o dono ve zero linhas e a guarda passava sempre (KAM-050).
    op.execute(f"ALTER TABLE {ENCOMENDAS} NO FORCE ROW LEVEL SECURITY")
    linhas = (
        op.get_bind()
        .exec_driver_sql(f"SELECT count(*) FROM {ENCOMENDAS} WHERE prazo_reserva_min IS NOT NULL")
        .scalar_one()
    )
    op.execute(f"ALTER TABLE {ENCOMENDAS} FORCE ROW LEVEL SECURITY")
    if linhas:
        raise RuntimeError(
            f"downgrade da 0116 recusado: ha {linhas} encomenda(s) com o prazo que a loja deu, e sem a coluna "
            "a cobranca delas voltava as 24 h. Decida o que lhes fazer antes de descer."
        )
    op.execute(f"REVOKE SELECT (criado_at) ON {ENCOMENDAS} FROM kamba_pay_encomendas")
    op.execute(
        f"""
        ALTER TABLE {ENCOMENDAS}
          DROP CONSTRAINT orders_mirror_prazo_reserva_ck,
          DROP COLUMN prazo_reserva_min
        """
    )
