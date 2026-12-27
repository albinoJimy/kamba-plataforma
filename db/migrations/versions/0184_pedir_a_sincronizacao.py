"""O lote pede a sincronizacao a Meta, e o guia sabe quando ela acaba (KAM-543).

A Meta so manda os contactos e o historico depois de lhos pedirem, uma vez cada e nas 24 horas a seguir a ligacao.
Quem pede e o `onboarding-lote`, como `kamba_batch`:

```text
contactos_pedidos_em, historico_pedido_em       quando a Meta aceitou cada pedido; nulo quer dizer «por pedir»
contactos_request_id, historico_request_id      o identificador que a Meta deu, para o suporte dela
pedido_tentado_em                               a ultima tentativa: escreve-se antes de falar com a Meta
```

O `kamba_batch` passa a abrir a linha (`INSERT` por coluna) e a escrever o `sincronizado` no guia. O `UPDATE` dele
nesta tabela ja vem da `0018`. O `kamba_app`, que trata os avisos, le as colunas novas e nao as escreve.

O `downgrade` tira as colunas e os direitos. O que ja se sincronizou fica.
"""

from __future__ import annotations

from alembic import op

revision = "0184"
down_revision = "0187"
branch_labels = None
depends_on = None
# So alarga: colunas que a versao anterior nao le.
fase = "expand"

COEXISTENCIA = "platform.channel_coexistence"
GUIA = "platform.onboarding_guia"
#: O que o lote escreve ao abrir. O resto fica com o valor por omissao.
AO_ABRIR = "tenant_id, channel_id, estado, iniciado_em, prazo_em"
COMENTARIOS = (
    ("contactos_pedidos_em", "Quando a Meta aceitou o pedido dos contactos (KAM-543). Nulo: por pedir."),
    ("historico_pedido_em", "Quando a Meta aceitou o pedido do historico (KAM-543). Nulo: por pedir."),
    ("contactos_request_id", "O request_id do pedido dos contactos, que o suporte da Meta pede (KAM-543)."),
    ("historico_request_id", "O request_id do pedido do historico, que o suporte da Meta pede (KAM-543)."),
    ("pedido_tentado_em", "A ultima vez que o lote pediu a sincronizacao a Meta (KAM-543). Nulo: ainda nao pediu."),
)


def upgrade() -> None:
    op.execute(
        "ALTER TABLE platform.channel_coexistence "
        "ADD COLUMN contactos_pedidos_em timestamptz, "
        "ADD COLUMN historico_pedido_em timestamptz, "
        "ADD COLUMN contactos_request_id text, "
        "ADD COLUMN historico_request_id text, "
        "ADD COLUMN pedido_tentado_em timestamptz"
    )
    for coluna, texto in COMENTARIOS:
        op.execute(f"COMMENT ON COLUMN {COEXISTENCIA}.{coluna} IS '{texto}'")
    op.execute(f"GRANT INSERT ({AO_ABRIR}) ON {COEXISTENCIA} TO kamba_batch")
    op.execute(f"GRANT UPDATE (sincronizado) ON {GUIA} TO kamba_batch")


def downgrade() -> None:
    op.execute(f"REVOKE UPDATE (sincronizado) ON {GUIA} FROM kamba_batch")
    op.execute(f"REVOKE INSERT ({AO_ABRIR}) ON {COEXISTENCIA} FROM kamba_batch")
    op.execute(
        "ALTER TABLE platform.channel_coexistence "
        "DROP COLUMN contactos_pedidos_em, DROP COLUMN historico_pedido_em, "
        "DROP COLUMN contactos_request_id, DROP COLUMN historico_request_id, "
        "DROP COLUMN pedido_tentado_em"
    )
