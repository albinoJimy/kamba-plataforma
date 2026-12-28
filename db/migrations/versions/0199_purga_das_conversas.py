"""O lote apaga o texto das conversas fora do prazo (KAM-564).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

O `DELETE` do `kamba_batch` na `agent_messages` e na `agent_replies`, e nesta tambem o `SELECT` das tres
colunas do predicado: o lote nunca le o texto. Nas outras tabelas da classe `conversas` ele ja o tinha
(`0010`, `0011`, `0022`, `0024`). A `tool_audit` fica de fora: um gatilho recusa apaga-la, e nao tem texto.

## O `downgrade`

Tira os privilegios. Nao traz de volta o que a purga apagou.
"""

from __future__ import annotations

from alembic import op

revision = "0199"
down_revision = "0170"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("GRANT DELETE ON platform.agent_messages TO kamba_batch")
    op.execute(
        "GRANT SELECT (tenant_id, contact_id, criado_at), DELETE ON platform.agent_replies TO kamba_batch"
    )


def downgrade() -> None:
    op.execute(
        "REVOKE SELECT (tenant_id, contact_id, criado_at), DELETE ON platform.agent_replies FROM kamba_batch"
    )
    op.execute("REVOKE DELETE ON platform.agent_messages FROM kamba_batch")
