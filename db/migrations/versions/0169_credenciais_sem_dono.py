"""As credenciais do cofre que nada na base aponta, e desde quando (KAM-514).

A primeira linha e **sem acentos**: e a mensagem que o `alembic history` imprime.

O cofre da os nomes dos segredos e nao diz quando nasceram. Para so se tocar num que esteja sem dono ha pelo menos um dia,
a data tem de ser nossa: a da primeira volta que o viu assim, sem interrupcao.

A `platform.cofre_sem_dono` guarda **nomes, nunca valores**, e so os das duas familias que o Embedded Signup cunha. Nao tem
`tenant_id` porque nao ha quem o saiba: e isso que as poe aqui. Le-a e escreve-a so o `kamba_batch`, que ja le todas as
referencias da `tenant_channels`. Uma linha com `revogado_at` fica, a dizer o que se apagou.

A descida larga a tabela e a volta seguinte enche-a outra vez, com a margem a contar do principio. O que se revogou continua
na `audit_log`.
"""

from __future__ import annotations

from alembic import op

revision = "0169"
down_revision = "0167"
branch_labels = None
depends_on = None
fase = "expand"

TABELA = "platform.cofre_sem_dono"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE {TABELA} (
            nome        text        NOT NULL,
            visto_desde timestamptz NOT NULL DEFAULT now(),
            visto_at    timestamptz NOT NULL DEFAULT now(),
            revogado_at timestamptz,
            CONSTRAINT cofre_sem_dono_pkey PRIMARY KEY (nome),
            CONSTRAINT cofre_sem_dono_nome_ck CHECK (nome ~ '^KAMBA_SECRET_(META_CLIENT_TOKEN|META_PIN_2FA)__[0-9A-F]{{32}}$'),
            CONSTRAINT cofre_sem_dono_visto_ck CHECK (visto_at >= visto_desde)
        )
        """
    )
    op.execute(
        f"COMMENT ON TABLE {TABELA} IS 'Os segredos do cofre que nada na base aponta, pelo nome e nunca pelo valor (KAM-514).'"
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {TABELA} TO kamba_batch")


def downgrade() -> None:
    op.execute(f"DROP TABLE {TABELA}")
