"""Dados do cliente: a tabela contact_details (KAM-394).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## Uma linha por contacto e por campo

O nome, a confirmacao do numero, o segundo contacto, o NIF, o email e as observacoes. So
existe a linha do que ja se perguntou, e e a falta dela que faz perguntar:

```text
dado       o cliente escreveu-o, e o `valor_enc` guarda-o cifrado
whatsapp   so no `numero`: usa-se o do WhatsApp, e nao se escreve outra vez
saltado    o cliente nao quis dar um campo opcional, e nao se volta a pedir
```

As observacoes sao da **encomenda**: a linha aberta (`order_id` nulo) passa a ser dela
quando ela nasce, na mesma transaccao. Os outros campos sao do contacto.

## A cifra e a do telefone

AES-256-GCM com a DEK do contacto (`contact_deks`, revisao `0003`), e o `dek_id` na linha.
Destruir a DEK torna ilegivel o que aqui estiver, nas copias tambem. **Nenhuma coluna tem
um valor em claro.**

## Privilegios

So o `kamba_identity` ve o `valor_enc`. O `kamba_app` le as colunas que nao dizem nada do
cliente e prende a linha das observacoes a encomenda. Ninguem mais.

## O `downgrade`

Larga a tabela, e os dados que os clientes deram perdem-se: voltam a ser perguntados.
**Desliga-se antes** a `KAMBA_IDENTIFICACAO_DO_CLIENTE` no `com`, que com ela ligada prende
as observacoes na transaccao da encomenda.
"""

from __future__ import annotations

from alembic import op

import rls

revision = "0116"
down_revision = "0115"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao conhece a tabela.
fase = "expand"

TABELA = "platform.contact_details"

UPDATE_DA_IDENTIDADE = ("contact_id", "estado", "valor_enc", "dek_id", "mudado_at")
SELECT_DA_APP = ("tenant_id", "contact_id", "campo", "order_id", "mudado_at")


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE {TABELA} (
          detail_id   uuid CONSTRAINT contact_details_pkey PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id   uuid NOT NULL
                      CONSTRAINT contact_details_tenant_fk REFERENCES platform.tenants (id),
          contact_id  uuid NOT NULL,
          campo       text NOT NULL
                      CONSTRAINT contact_details_campo_ck
                      CHECK (campo IN ('nome', 'numero', 'segundo_contacto', 'nif', 'email', 'observacoes')),
          estado      text NOT NULL
                      CONSTRAINT contact_details_estado_ck
                      CHECK (estado IN ('dado', 'whatsapp', 'saltado')),
          valor_enc   bytea,
          dek_id      uuid,
          order_id    uuid,
          criado_at   timestamptz NOT NULL DEFAULT now(),
          mudado_at   timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT contact_details_valor_ck
            CHECK ((estado = 'dado') = (valor_enc IS NOT NULL) AND (valor_enc IS NULL) = (dek_id IS NULL)),
          CONSTRAINT contact_details_whatsapp_ck CHECK (estado <> 'whatsapp' OR campo = 'numero'),
          CONSTRAINT contact_details_saltado_ck
            CHECK (estado <> 'saltado' OR campo IN ('segundo_contacto', 'email', 'observacoes')),
          CONSTRAINT contact_details_encomenda_ck CHECK (order_id IS NULL OR campo = 'observacoes'),
          CONSTRAINT contact_details_contact_fk FOREIGN KEY (tenant_id, contact_id)
            REFERENCES platform.contacts (tenant_id, contact_id),
          CONSTRAINT contact_details_dek_fk FOREIGN KEY (tenant_id, dek_id)
            REFERENCES platform.contact_deks (tenant_id, dek_id),
          CONSTRAINT contact_details_order_fk FOREIGN KEY (tenant_id, order_id)
            REFERENCES platform.orders_mirror (tenant_id, id)
        )
        """
    )
    op.execute(
        f"CREATE UNIQUE INDEX contact_details_campo_uq ON {TABELA} (tenant_id, contact_id, campo) "
        "WHERE order_id IS NULL"
    )
    op.execute(
        f"CREATE UNIQUE INDEX contact_details_encomenda_uq ON {TABELA} (tenant_id, order_id) "
        "WHERE order_id IS NOT NULL"
    )
    op.execute(
        f"COMMENT ON TABLE {TABELA} IS "
        "'O que o cliente disse de si (KAM-394), uma linha por contacto e campo. Cifrado com a DEK do "
        "contacto; so o kamba_identity ve a cifra.'"
    )
    op.execute(
        f"COMMENT ON COLUMN {TABELA}.valor_enc IS "
        "'AES-256-GCM com a DEK do dek_id. Nulo quando o cliente saltou o campo ou usa o numero do WhatsApp.'"
    )
    rls.enable_tenant_rls("contact_details")
    op.execute(f"REVOKE ALL ON {TABELA} FROM PUBLIC")
    op.execute(
        f"GRANT SELECT, INSERT, DELETE, UPDATE ({', '.join(UPDATE_DA_IDENTIDADE)}) ON {TABELA} TO kamba_identity"
    )
    op.execute(f"GRANT SELECT ({', '.join(SELECT_DA_APP)}), UPDATE (order_id) ON {TABELA} TO kamba_app")


def downgrade() -> None:
    rls.disable_tenant_rls("contact_details")
    op.execute(f"DROP TABLE {TABELA}")
