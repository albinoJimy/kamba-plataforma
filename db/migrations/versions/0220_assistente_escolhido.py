"""KAM-620: a conversa guarda quando o cliente escolheu continuar com o assistente.

Com o Chatwoot e a base em baixo, a pausa pedida pelo assistente pode nao entrar: a conversa fica em `bot`, o cliente
recebe na mesma o aviso com o botao «Continuar», e tocar-lhe nao deixava rasto nenhum. A passagem abria-se minutos
depois e tirava-lhe a conversa.

So o instante: nem o texto nem o botao. Escreve-o o `kamba_app`, na entrada; o `kamba_batch`, que ja escreve
a linha toda (`0009`), limpa-o quando apaga os dados de um cliente e a conversa tem de ficar.
"""

from __future__ import annotations

from alembic import op

revision = "0220"
down_revision = "0219"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior nao conhece a coluna.
fase = "expand"

CONVERSAS = "platform.conversations"
COLUNA = "assistente_escolhido_at"


def upgrade() -> None:
    op.execute(f"ALTER TABLE {CONVERSAS} ADD COLUMN {COLUNA} timestamptz")
    op.execute(
        f"COMMENT ON COLUMN {CONVERSAS}.{COLUNA} IS "
        "'Quando o cliente tocou pela ultima vez em «Continuar», com a conversa em bot (KAM-620). Uma passagem degradada "
        "de que ele ja foi avisado nao se reabre depois disso.'"
    )
    op.execute(f"GRANT UPDATE ({COLUNA}) ON {CONVERSAS} TO kamba_app")


def downgrade() -> None:
    # Sem recusar: perde-se so a escolha de quem tem agora uma passagem por abrir, que volta a abrir-se como antes.
    op.execute(f"ALTER TABLE {CONVERSAS} DROP COLUMN {COLUNA}")
