"""O apagamento de um contacto chega as imagens dele: grants da identidade na media_assets (KAM-384).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

O `eraseContact` corre como `kamba_identity`, que nao tinha privilegio nenhum na `media_assets`:
apagava-se o contacto e ficavam as imagens que ele mandou. Com estes, acaba-lhes o prazo
(`retain_until = now()`), e a purga da noite leva o objecto e a linha. Na fusao de dois contactos,
a media passa para o que fica, como as moradas (KAM-395).

**So estas colunas**: a identidade nao le o `storage_ref`, o `wamid` nem o `media_id`, e nao apaga
a linha, que e o que diz a purga onde esta o objecto.
"""

from __future__ import annotations

from alembic import op

revision = "0136"
down_revision = "0134"
branch_labels = None
depends_on = None
# So da privilegios: a versao anterior nao os usa.
fase = "expand"

TABELA = "platform.media_assets"
PAPEL = "kamba_identity"
LEITURA = "tenant_id, contact_id, retain_until"
ESCRITA = "contact_id, retain_until"


def upgrade() -> None:
    op.execute(f"GRANT SELECT ({LEITURA}), UPDATE ({ESCRITA}) ON {TABELA} TO {PAPEL}")


def downgrade() -> None:
    op.execute(f"REVOKE SELECT ({LEITURA}), UPDATE ({ESCRITA}) ON {TABELA} FROM {PAPEL}")
