"""Desde quando vale cada subscricao de eventos: evt_subscricoes.desde (KAM-485).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

O reconciliador repoe o que as ultimas 24 horas do arquivo tem por entregar. Um tipo acabado
de subscrever parecia-lhe todo perdido, e o consumidor novo recebia o que acontecera antes
dele: em `staging`, a 2026-12-25, um evento de sete horas antes entrou na fila de mortos um
minuto depois da revisao `0120`.

As linhas que ja existem ficam em `-infinity`: o que a fila perdeu antes desta revisao
continua a repor-se. Menos as das revisoes `0120`, `0123`, `0126` e `0128`, que podem ter nascido segundos
antes, na mesma instalacao: valem a partir desta. **Ao juntar um lote, as subscricoes que ele
traz antes desta revisao entram na lista.** As novas valem a partir de quando se escrevem, com **um minuto** de
folga (*proposta*): um evento cuja transaccao abriu antes da migracao e fechou durante ela tem
um `registado_em` anterior ao `now()` dela, e sem a folga perdia-se. **Uma revisao que volte a
ligar uma subscricao desligada tem de escrever o `desde`**: o `UPDATE` do `activo` nao o muda.
"""

from __future__ import annotations

from alembic import op

revision = "0131"
down_revision = "0130"
branch_labels = None
depends_on = None
# So acrescenta uma coluna com valor por omissao: a versao anterior nao a le.
fase = "expand"


#: As que podem nascer na mesma instalacao que esta revisao.
RECENTES = (
    "'order.exception', 'order.preparation_changed', 'conversation.mode_changed', 'conversation.notice_held', "
    "'order.created', 'payment.not_completed'"
)


def upgrade() -> None:
    op.execute("ALTER TABLE platform.evt_subscricoes ADD COLUMN desde timestamptz NOT NULL DEFAULT '-infinity'")
    op.execute("ALTER TABLE platform.evt_subscricoes ALTER COLUMN desde SET DEFAULT now() - interval '1 minute'")
    op.execute(
        "UPDATE platform.evt_subscricoes SET desde = now() - interval '1 minute' "
        f"WHERE consumer IN ('agr_vendedor', 'agr_servicos') AND tipo IN ({RECENTES})"
    )
    op.execute(
        "COMMENT ON COLUMN platform.evt_subscricoes.desde IS "
        "'A partir de quando este consumidor tem direito ao tipo (KAM-485). O reconciliador nao lhe repoe o que "
        "aconteceu antes.'"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE platform.evt_subscricoes DROP COLUMN desde")
