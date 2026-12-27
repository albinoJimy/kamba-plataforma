"""O lote confere o numero ligado a uma loja com o do dono (KAM-541).

O `onboarding-lote` pergunta a Meta que numero foi ligado, compara-o com o telefone provado e escreve o resultado
no guia. Para isso o `kamba_batch` passa a escrever `numero_confirmado` e `motivo`; ate aqui so mudava o `estado`.

`numero_tentado_at` e a hora da ultima leitura: quem falhou vai para o fim da fila e repete-se mais tarde. So o
lote a escreve. Nasce a nulo, que quer dizer «por ler».

O `downgrade` tira a coluna e os dois direitos. O que ja se confirmou ou prendeu fica.
"""

from __future__ import annotations

from alembic import op

revision = "0182"
down_revision = "0183"
branch_labels = None
depends_on = None
# So alarga: uma coluna que a versao anterior nao le.
fase = "expand"

GUIA = "platform.onboarding_guia"
#: O que o lote passa a escrever, alem do `estado` e do `actualizado_at` da `0090`.
DO_LOTE = "numero_confirmado, motivo"


def upgrade() -> None:
    op.execute(f"ALTER TABLE {GUIA} ADD COLUMN numero_tentado_at timestamptz")
    op.execute(
        f"COMMENT ON COLUMN {GUIA}.numero_tentado_at IS "
        "'A ultima vez que o lote perguntou a Meta que numero e este (KAM-541). Nulo: ainda nao perguntou.'"
    )
    op.execute(f"GRANT UPDATE ({DO_LOTE}, numero_tentado_at) ON {GUIA} TO kamba_batch")


def downgrade() -> None:
    op.execute(f"REVOKE UPDATE ({DO_LOTE}) ON {GUIA} FROM kamba_batch")
    op.execute(f"ALTER TABLE {GUIA} DROP COLUMN numero_tentado_at")
