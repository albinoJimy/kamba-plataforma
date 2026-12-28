"""O dono diz que juntou o cartao na Meta, e guarda-se o que a Meta mostra (KAM-544).

A Meta nao diz a uma aplicacao como a nossa se a conta tem metodo de pagamento; so mostra o erro quando ha um. Por isso
sao dois factos separados, e a loja so abre com os dois:

```text
pagamento_declarado_em    quando alguem disse que a conta tem cartao
pagamento_declarado_por   quem o disse: o dono, ou uma pessoa da KAMBA
pagamento_waba_id         de que conta o disse; outra conta ligada depois pede outra declaracao
pagamento_lido            o que a Meta mostrou na ultima leitura que respondeu: `limpo` ou `com_erro`
pagamento_lido_em         quando respondeu
pagamento_lido_waba_id    de que conta: a leitura de uma conta nao vale para a que se ligou depois
pagamento_tentado_em      quando se leu pela ultima vez, com ou sem resposta; nulo quer dizer «ja»
```

Uma leitura so vale se for posterior a declaracao. A aplicacao escreve a declaracao, e o lote o que leu. O `downgrade` tira as colunas: os gates ja escritos ficam.
"""

from __future__ import annotations

from alembic import op

revision = "0185"
down_revision = "0189"
branch_labels = None
depends_on = None
# So alarga: colunas que a versao anterior nao le.
fase = "expand"

GUIA = "platform.onboarding_guia"
DECLARACAO = "pagamento_declarado_em, pagamento_declarado_por, pagamento_waba_id"
LEITURA = "pagamento_lido, pagamento_lido_em, pagamento_lido_waba_id, pagamento_tentado_em"
COMENTARIOS = (
    ("pagamento_declarado_em", "Quando alguem disse que a conta da Meta tem metodo de pagamento (KAM-544). Nulo: ninguem."),
    ("pagamento_declarado_por", "Quem disse que a conta tem metodo de pagamento: dono ou equipa (KAM-544)."),
    ("pagamento_waba_id", "A conta da Meta de que se disse ter metodo de pagamento (KAM-544)."),
    ("pagamento_lido", "O que a Meta mostrou do pagamento da conta: limpo ou com_erro (KAM-544). Nulo: por ler."),
    ("pagamento_lido_em", "Quando a Meta respondeu pela ultima vez sobre o pagamento da conta (KAM-544)."),
    ("pagamento_lido_waba_id", "A conta da Meta que se leu (KAM-544)."),
    ("pagamento_tentado_em", "A ultima leitura do pagamento da conta, com ou sem resposta (KAM-544). Nulo: ja."),
)


def upgrade() -> None:
    op.execute(
        f"ALTER TABLE {GUIA} "
        "ADD COLUMN pagamento_declarado_em timestamptz, "
        "ADD COLUMN pagamento_declarado_por text "
        "CONSTRAINT onboarding_guia_pagamento_por_ck CHECK (pagamento_declarado_por IN ('dono', 'equipa')), "
        "ADD COLUMN pagamento_waba_id text, "
        "ADD COLUMN pagamento_lido text "
        "CONSTRAINT onboarding_guia_pagamento_lido_ck CHECK (pagamento_lido IN ('limpo', 'com_erro')), "
        "ADD COLUMN pagamento_lido_em timestamptz, "
        "ADD COLUMN pagamento_lido_waba_id text, "
        "ADD COLUMN pagamento_tentado_em timestamptz, "
        "ADD CONSTRAINT onboarding_guia_pagamento_ck CHECK "
        "(num_nonnulls(pagamento_declarado_em, pagamento_declarado_por, pagamento_waba_id) IN (0, 3)), "
        "ADD CONSTRAINT onboarding_guia_pagamento_lido_todo_ck CHECK "
        "(num_nonnulls(pagamento_lido, pagamento_lido_em, pagamento_lido_waba_id) IN (0, 3))"
    )
    for coluna, texto in COMENTARIOS:
        op.execute(f"COMMENT ON COLUMN {GUIA}.{coluna} IS '{texto}'")
    # A aplicacao diz, e pede uma leitura nova. O que a Meta mostrou so o lote o escreve, tal como o gate.
    op.execute(f"GRANT UPDATE ({DECLARACAO}, pagamento_tentado_em) ON {GUIA} TO kamba_app")
    op.execute(f"GRANT UPDATE ({LEITURA}) ON {GUIA} TO kamba_batch")


def downgrade() -> None:
    op.execute(f"REVOKE UPDATE ({LEITURA}) ON {GUIA} FROM kamba_batch")
    op.execute(f"REVOKE UPDATE ({DECLARACAO}, pagamento_tentado_em) ON {GUIA} FROM kamba_app")
    op.execute(
        f"ALTER TABLE {GUIA} DROP CONSTRAINT onboarding_guia_pagamento_ck, "
        "DROP CONSTRAINT onboarding_guia_pagamento_lido_todo_ck, "
        "DROP COLUMN pagamento_declarado_em, DROP COLUMN pagamento_declarado_por, DROP COLUMN pagamento_waba_id, "
        "DROP COLUMN pagamento_lido, DROP COLUMN pagamento_lido_em, DROP COLUMN pagamento_lido_waba_id, DROP COLUMN pagamento_tentado_em"
    )
