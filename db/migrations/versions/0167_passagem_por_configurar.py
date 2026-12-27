"""O dono sabe que um cliente pediu uma pessoa e a loja nao tem o atendimento configurado (KAM-447).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

Uma passagem numa loja sem a conta ou sem os segredos do atendimento cancelava-se, e ninguem sabia. Passa a
esperar `degraded`, e o HND emite o `conversation.handoff_blocked` ao abri-la. Aqui so se da ao AGR a
subscricao dele, com que avisa o dono (KAM-434).

## O `downgrade`

Tira a subscricao e os avisos deste tipo, que so ela tem. As passagens ficam.
"""

from __future__ import annotations

from alembic import op

revision = "0167"
down_revision = "0163"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior do HND nao emite o tipo.
fase = "expand"

TIPO = "conversation.handoff_blocked"
#: O que o AGR passa a receber, na forma da `0052`.
LINHAS = (("agr_vendedor", "conversation.handoff_blocked", "1", "atendimento", "false"),)


def upgrade() -> None:
    for consumer, tipo, versao_max, finalidade, exige_ordem in LINHAS:
        op.execute(
            "INSERT INTO platform.evt_subscricoes (consumer, tipo, versao_max, finalidade, exige_ordem, activo) "
            f"VALUES ('{consumer}', '{tipo}', {versao_max}, '{finalidade}', {exige_ordem}, true)"
        )


def downgrade() -> None:
    op.execute("ALTER TABLE platform.held_notices NO FORCE ROW LEVEL SECURITY")
    op.execute(f"DELETE FROM platform.held_notices WHERE tipo = '{TIPO}'")
    op.execute("ALTER TABLE platform.held_notices FORCE ROW LEVEL SECURITY")
    op.execute(f"DELETE FROM platform.evt_subscricoes WHERE consumer = 'agr_vendedor' AND tipo = '{TIPO}'")
