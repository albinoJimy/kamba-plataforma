"""O dono recebe por SMS o que o WhatsApp nao deixa entregar: o canal, o gatilho e o contador (KAM-483).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

As duas tabelas sao as da `0019` (KAM-115), que ja previa o SMS como **uma linha** com
`canal = 'sms'`. Entram quatro coisas:

    owner_contacts.canal                    aceita `sms`
    owner_contacts.confirmacao_tentativas   quantas vezes se tentou o codigo de confirmacao
    owner_notices.canal, gatilho            aceitam `sms` e `avisos_por_dar`
    owner_contacts.endereco_enc             pode ficar nulo: e um numero que o dono retirou. A
                                            aplicacao nao apaga linhas, e o numero nao fica guardado

O codigo do SMS tem seis algarismos, e por isso o `confirmacao_hash` leva aqui um **HMAC** com o
*pepper* da inscricao, e nao o `sha256` do *token* do e-mail: seis algarismos enumeram-se.

## O `downgrade`

**Recusa** se ha numeros gravados: apaga-los era desligar o aviso a quem o pediu, sem lho dizer.
Sem eles, apaga as linhas dos numeros retirados e os avisos por SMS, que nao cabem nas listas da `0019`.

Assenta na `0126` enquanto as do oitavo lote (`0127` a `0130`) nao entrarem; quem integrar muda o `down_revision`.
"""

from __future__ import annotations

from alembic import op

revision = "0131"
down_revision = "0126"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao escreve nem le nenhuma destas linhas.
fase = "expand"


def upgrade() -> None:
    op.execute("ALTER TABLE platform.owner_contacts DROP CONSTRAINT owner_contacts_canal_ck")
    op.execute(
        """
        ALTER TABLE platform.owner_contacts ADD CONSTRAINT owner_contacts_canal_ck
          CHECK (canal IN ('email', 'sms'))
        """
    )
    op.execute(
        """
        ALTER TABLE platform.owner_contacts
          ADD COLUMN confirmacao_tentativas smallint NOT NULL DEFAULT 0,
          ADD CONSTRAINT owner_contacts_tentativas_ck CHECK (confirmacao_tentativas >= 0),
          ALTER COLUMN endereco_enc DROP NOT NULL,
          ADD CONSTRAINT owner_contacts_retirado_ck
            CHECK (endereco_enc IS NOT NULL
                   OR (canal = 'sms' AND verificado_at IS NULL AND confirmacao_hash IS NULL))
        """
    )
    op.execute(
        "COMMENT ON COLUMN platform.owner_contacts.confirmacao_tentativas IS "
        "'Quantas vezes se tentou o codigo do SMS em curso (KAM-483). Um codigo novo repoe a zero.'"
    )
    op.execute("GRANT UPDATE (confirmacao_tentativas) ON platform.owner_contacts TO kamba_app")
    op.execute("ALTER TABLE platform.owner_notices DROP CONSTRAINT owner_notices_canal_ck")
    op.execute(
        """
        ALTER TABLE platform.owner_notices ADD CONSTRAINT owner_notices_canal_ck
          CHECK (canal IN ('email', 'painel', 'sms'))
        """
    )
    op.execute("ALTER TABLE platform.owner_notices DROP CONSTRAINT owner_notices_gatilho_ck")
    op.execute(
        """
        ALTER TABLE platform.owner_notices ADD CONSTRAINT owner_notices_gatilho_ck
          CHECK (gatilho IN ('canal_desligado', 'inactividade', 'qualidade_restrita',
                             'sem_pagamento', 'painel_indisponivel', 'avisos_por_dar'))
        """
    )


def downgrade() -> None:
    """Desce, e **recusa** se ha numeros de SMS gravados."""
    # Com o `FORCE`, o dono das tabelas ve zero linhas (KAM-050).
    op.execute("ALTER TABLE platform.owner_contacts NO FORCE ROW LEVEL SECURITY")
    gravados = op.get_bind().exec_driver_sql(
        "SELECT count(*) FROM platform.owner_contacts WHERE canal = 'sms' AND endereco_enc IS NOT NULL"
    ).scalar_one()
    if gravados:
        raise RuntimeError(
            f"downgrade da {revision} recusado: ha {gravados} numero(s) de SMS gravado(s) por donos."
        )
    op.execute("DELETE FROM platform.owner_contacts WHERE canal = 'sms'")
    op.execute("ALTER TABLE platform.owner_contacts FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.owner_notices NO FORCE ROW LEVEL SECURITY")
    op.execute(
        "DELETE FROM platform.owner_notices WHERE canal = 'sms' OR gatilho = 'avisos_por_dar'"
    )
    op.execute("ALTER TABLE platform.owner_notices FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE platform.owner_notices DROP CONSTRAINT owner_notices_gatilho_ck")
    op.execute(
        """
        ALTER TABLE platform.owner_notices ADD CONSTRAINT owner_notices_gatilho_ck
          CHECK (gatilho IN ('canal_desligado', 'inactividade', 'qualidade_restrita',
                             'sem_pagamento', 'painel_indisponivel'))
        """
    )
    op.execute("ALTER TABLE platform.owner_notices DROP CONSTRAINT owner_notices_canal_ck")
    op.execute(
        """
        ALTER TABLE platform.owner_notices ADD CONSTRAINT owner_notices_canal_ck
          CHECK (canal IN ('email', 'painel'))
        """
    )
    op.execute("REVOKE UPDATE (confirmacao_tentativas) ON platform.owner_contacts FROM kamba_app")
    op.execute(
        """
        ALTER TABLE platform.owner_contacts
          DROP CONSTRAINT owner_contacts_retirado_ck,
          ALTER COLUMN endereco_enc SET NOT NULL,
          DROP CONSTRAINT owner_contacts_tentativas_ck,
          DROP COLUMN confirmacao_tentativas
        """
    )
    op.execute("ALTER TABLE platform.owner_contacts DROP CONSTRAINT owner_contacts_canal_ck")
    op.execute(
        """
        ALTER TABLE platform.owner_contacts ADD CONSTRAINT owner_contacts_canal_ck
          CHECK (canal IN ('email'))
        """
    )
