"""KAM-577: o que esta cifrado no registo de uma loja passa para a chave actual.

O `phone_enc`, o `nif_enc` e o `email_enc` escreviam-se uma vez, no `INSERT`, e o `telefone_enc` de uma troca
so o escreve o `kamba_identity`. O anel guarda duas versoes de cada chave: a segunda troca deixava ilegivel o
telefone para onde vai o codigo de entrada do dono.

O `kamba_app` recebe o `UPDATE` dessas colunas, dentro da RLS da loja. E o papel do `onboarding-web`, o unico
processo com estas duas chaves (decisao do fundador de 2026-11-20): dar o `UPDATE` ao `kamba_batch` obrigava a
levar-lhe a chave, que e o que essa decisao recusa. O criptograma esta preso a loja, ao registo e ao campo, e
um copiado de outro sitio nao abre.
"""

from __future__ import annotations

from alembic import op

revision = "0205"
down_revision = "0204"
branch_labels = None
depends_on = None
# So da privilegios: a versao anterior nao os usa.
fase = "expand"

CASOS = "platform.onboarding_case"
TROCAS = "platform.owner_phone_changes"


def upgrade() -> None:
    op.execute(f"GRANT UPDATE (phone_enc, nif_enc, email_enc) ON {CASOS} TO kamba_app")
    op.execute(f"GRANT UPDATE (telefone_enc) ON {TROCAS} TO kamba_app")


def downgrade() -> None:
    op.execute(f"REVOKE UPDATE (telefone_enc) ON {TROCAS} FROM kamba_app")
    op.execute(f"REVOKE UPDATE (phone_enc, nif_enc, email_enc) ON {CASOS} FROM kamba_app")
