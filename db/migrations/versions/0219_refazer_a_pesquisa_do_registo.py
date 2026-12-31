"""KAM-618: a pesquisa do dono e do NIF refaz-se com a chave nova.

O `nif_hmac`, o `phone_hmac` e o `telefone_hmac` de uma troca escreviam-se uma vez, no `INSERT`. Quem troca a chave
com que se fazem ficava com a antiga para sempre: sem ela, quem se registou antes nao entra no painel.

Refaze-os o `kamba_identity`, dentro da RLS da loja, a partir do numero e do NIF cifrados, que ja le desde a `0205`.
O `kamba_app`, que e de todos os servicos, continua sem escrever nenhum.
"""

from __future__ import annotations

from alembic import op

revision = "0219"
down_revision = "0217"
branch_labels = None
depends_on = None
# So da privilegios: a versao anterior nao os usa.
fase = "expand"

CASOS = "platform.onboarding_case"
TROCAS = "platform.owner_phone_changes"
PESQUISAS = "nif_hmac, phone_hmac"


def upgrade() -> None:
    op.execute(f"GRANT SELECT ({PESQUISAS}), UPDATE ({PESQUISAS}) ON {CASOS} TO kamba_identity")
    op.execute(f"GRANT UPDATE (telefone_hmac) ON {TROCAS} TO kamba_identity")


def downgrade() -> None:
    op.execute(f"REVOKE UPDATE (telefone_hmac) ON {TROCAS} FROM kamba_identity")
    op.execute(f"REVOKE SELECT ({PESQUISAS}), UPDATE ({PESQUISAS}) ON {CASOS} FROM kamba_identity")
