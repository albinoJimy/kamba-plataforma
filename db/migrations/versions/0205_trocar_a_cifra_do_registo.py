"""KAM-577: o que esta cifrado no registo de uma loja passa para a chave actual.

O `phone_enc`, o `nif_enc` e o `email_enc` escreviam-se uma vez, no `INSERT`, e o `telefone_enc` de uma troca
so o escreve o `kamba_identity`. O anel guarda duas versoes de cada chave: a segunda troca deixava ilegivel o
telefone para onde vai o codigo de entrada do dono.

Quem as passa e o `kamba_identity`, dentro da RLS da loja: e o papel que ja troca o numero do dono, e o
`onboarding-web`, o unico processo com estas duas chaves (decisao do fundador de 2026-11-20), ja o tem. O
`kamba_app`, que e de todos os servicos, continua sem escrever nenhuma. Dar o `UPDATE` ao `kamba_batch` obrigava a
levar-lhe a chave, que e o que essa decisao recusa. O criptograma esta preso a loja, ao registo e ao campo, e um
copiado de outro sitio nao abre. Do registo, o `kamba_identity` le so estas colunas e as que dizem de quem sao.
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
CIFRAS = "phone_enc, nif_enc, email_enc"


def upgrade() -> None:
    # O `telefone_enc` de uma troca ja o escreve o `kamba_identity`, desde a `0186`.
    op.execute(f"GRANT SELECT (id, tenant_id, {CIFRAS}), UPDATE ({CIFRAS}) ON {CASOS} TO kamba_identity")


def downgrade() -> None:
    op.execute(f"REVOKE SELECT (id, tenant_id, {CIFRAS}), UPDATE ({CIFRAS}) ON {CASOS} FROM kamba_identity")
