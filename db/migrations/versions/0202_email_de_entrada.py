"""O dono retira o email por onde recebe o codigo de entrada (KAM-580).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

A linha do email e a da `0019` (KAM-115), com `canal = 'email'`, e as colunas do codigo sao as da `0132`
(KAM-483). So falta uma coisa: a `owner_contacts_retirado_ck` deixava ficar sem endereco apenas a linha do SMS.
Passa a deixar tambem a do email. A aplicacao nao apaga linhas, e um email retirado nao fica guardado.

## O `downgrade`

Apaga so as linhas dos emails retirados, que nao cabem na regra da `0132`. **Os emails gravados ficam**, cifrados: a versao
anterior nao os le nem os usa, a `0019` ja os admitia, e saem com a loja no encerramento. O dono so os volta a poder
retirar quando a versao nova voltar.
"""

from __future__ import annotations

from alembic import op

revision = "0202"
down_revision = "0201"
branch_labels = None
depends_on = None
# So alarga: a versao anterior da aplicacao nao escreve nem le nenhuma linha de email.
fase = "expand"


def upgrade() -> None:
    op.execute("ALTER TABLE platform.owner_contacts DROP CONSTRAINT owner_contacts_retirado_ck")
    op.execute(
        """
        ALTER TABLE platform.owner_contacts ADD CONSTRAINT owner_contacts_retirado_ck
          CHECK (endereco_enc IS NOT NULL OR (verificado_at IS NULL AND confirmacao_hash IS NULL))
        """
    )


def downgrade() -> None:
    # Com o `FORCE`, o dono das tabelas ve zero linhas (KAM-050).
    op.execute("ALTER TABLE platform.owner_contacts NO FORCE ROW LEVEL SECURITY")
    op.execute("DELETE FROM platform.owner_contacts WHERE canal = 'email' AND endereco_enc IS NULL")
    op.execute("ALTER TABLE platform.owner_contacts FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.owner_contacts DROP CONSTRAINT owner_contacts_retirado_ck")
    op.execute(
        """
        ALTER TABLE platform.owner_contacts ADD CONSTRAINT owner_contacts_retirado_ck
          CHECK (endereco_enc IS NOT NULL
                 OR (canal = 'sms' AND verificado_at IS NULL AND confirmacao_hash IS NULL))
        """
    )
