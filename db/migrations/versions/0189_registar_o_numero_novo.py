"""O numero ligado em `cloud_only` fica registado na Meta (KAM-548).

Depois de o dono ligar um numero novo, a Meta so o deixa enviar com um pedido de registo que leva o PIN guardado no
cofre. Quem o faz e o `gwy-canais`, como `kamba_batch`, numa volta que se repete ate a Meta aceitar:

```text
registado_em           quando a Meta aceitou; nulo quer dizer «por registar»
registo_tentativas     quantas vezes falhou desde esta ligacao: dita a espera ate a seguinte
registo_pedidos        as horas dos pedidos deste numero; a Meta so aceita dez em 72 horas
registo_proxima_em     quando se pede outra vez; nulo quer dizer «ja»
registo_motivo         porque e que a ultima vez falhou: um codigo nosso ou `meta_<codigo dela>`, nunca o PIN
```

Os direitos ja vem da `0017`: o `kamba_batch` escreve a linha e o `kamba_app` so a le.

O `downgrade` tira as colunas. O numero continua registado na Meta, e o PIN no cofre.
"""

from __future__ import annotations

from alembic import op

revision = "0189"
down_revision = "0184"
branch_labels = None
depends_on = None
# So alarga: colunas que a versao anterior nao le.
fase = "expand"

TABELA = "platform.channel_onboarding"
COMENTARIOS = (
    ("registado_em", "Quando a Meta aceitou registar o numero (KAM-548). Nulo: por registar, ou em coexistencia."),
    ("registo_tentativas", "Quantos pedidos de registo se fizeram desde esta ligacao (KAM-548)."),
    ("registo_pedidos", "As horas dos pedidos de registo deste numero, de qualquer ligacao, nas ultimas 72 horas (KAM-548)."),
    ("registo_proxima_em", "Quando se pede o registo outra vez (KAM-548). Nulo: ja."),
    ("registo_motivo", "Porque e que o ultimo pedido de registo falhou: um codigo, nunca o PIN (KAM-548)."),
)


def upgrade() -> None:
    op.execute(
        "ALTER TABLE platform.channel_onboarding "
        "ADD COLUMN registado_em timestamptz, "
        "ADD COLUMN registo_tentativas integer NOT NULL DEFAULT 0 "
        "CONSTRAINT channel_onboarding_registo_tentativas_ck CHECK (registo_tentativas >= 0), "
        "ADD COLUMN registo_pedidos timestamptz[] NOT NULL DEFAULT '{}', "
        "ADD COLUMN registo_proxima_em timestamptz, "
        "ADD COLUMN registo_motivo text "
        "CONSTRAINT channel_onboarding_registo_motivo_ck CHECK (registo_motivo ~ '^[a-z0-9_]{1,40}$')"
    )
    for coluna, texto in COMENTARIOS:
        op.execute(f"COMMENT ON COLUMN {TABELA}.{coluna} IS '{texto}'")


def downgrade() -> None:
    op.execute(
        "ALTER TABLE platform.channel_onboarding "
        "DROP COLUMN registado_em, DROP COLUMN registo_tentativas, "
        "DROP COLUMN registo_pedidos, DROP COLUMN registo_proxima_em, DROP COLUMN registo_motivo"
    )
