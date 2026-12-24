"""Carrinhos guardados: a tabela saved_carts (KAM-393).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## Porque e que o *checkpoint* nao chega

O carrinho vive no estado da conversa e vence em meia hora; o *checkpoint* apaga-o a
retencao, e so o AGR o le. Aqui fica o que o cliente escolheu, por dias, onde o COM o
ve: e o COM que sabe quando uma encomenda nasceu dele, e e ele que o volta a conferir.

## Uma linha por carrinho, e um `aberto` por contacto

Juntar, tirar e mudar quantidades muda a linha. Um carrinho novo fecha o anterior e abre
outra. **As fechadas ficam**: e delas que o painel conta quantos carrinhos deram encomenda
(KAM-411 e KAM-412).

```text
aberto        o que o cliente tem agora; com a `expira_at` passada ja nao se oferece
encomendado   uma encomenda nasceu dele, na mesma transaccao; o `order_id` diz qual
largado       o cliente esvaziou-o
substituido   o cliente comecou outro
expirado      passou o prazo, e so se fecha quando ha outro para abrir
```

## As linhas

`[{sku, qty, preco_minor}]`. O preco e o que o cliente viu, e serve **so** para lhe dizer
que mudou: nenhuma encomenda o usa. O nome nao se guarda, le-se da oferta. Sem telefone e
sem texto do cliente.

## Privilegios

O `kamba_app` le, insere e muda por coluna, sob a RLS. O `kamba_batch` le o *tenant* e
apaga no encerramento. Ninguem mais.

## O `downgrade`

Larga a tabela. Os carrinhos guardados perdem-se, e os da conversa em curso continuam no
*checkpoint*. **Desligam-se antes** a `KAMBA_CARRINHO_GUARDADO` e a `KAMBA_LEMBRETE_DO_CARRINHO`,
no `com` e no *job*: com elas ligadas, o `create-order` fecha o carrinho na transaccao da
encomenda, e sem a tabela nenhuma encomenda se criava.
"""

from __future__ import annotations

from alembic import op

import rls

revision = "0115"
down_revision = "0113"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao conhece a tabela.
fase = "expand"

TABELA = "platform.saved_carts"

INSERT_DA_APP = ("tenant_id", "contact_id", "draft_id", "linhas", "total_minor", "expira_at")
UPDATE_DA_APP = (
    "draft_id", "linhas", "total_minor", "expira_at", "mexido_at", "estado", "order_id", "fechado_at",
)


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE {TABELA} (
          saved_cart_id  uuid CONSTRAINT saved_carts_pkey PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id      uuid NOT NULL
                         CONSTRAINT saved_carts_tenant_fk REFERENCES platform.tenants (id),
          contact_id     uuid NOT NULL,
          draft_id       text NOT NULL
                         CONSTRAINT saved_carts_draft_ck CHECK (char_length(draft_id) BETWEEN 1 AND 128),
          linhas         jsonb NOT NULL
                         CONSTRAINT saved_carts_linhas_ck
                         CHECK (jsonb_typeof(linhas) = 'array' AND jsonb_array_length(linhas) BETWEEN 1 AND 10),
          total_minor    bigint NOT NULL
                         CONSTRAINT saved_carts_total_ck CHECK (total_minor >= 0),
          estado         text NOT NULL DEFAULT 'aberto'
                         CONSTRAINT saved_carts_estado_ck
                         CHECK (estado IN ('aberto', 'encomendado', 'largado', 'substituido', 'expirado')),
          order_id       uuid,
          criado_at      timestamptz NOT NULL DEFAULT now(),
          mexido_at      timestamptz NOT NULL DEFAULT now(),
          expira_at      timestamptz NOT NULL,
          fechado_at     timestamptz,
          CONSTRAINT saved_carts_fechado_ck CHECK ((estado = 'aberto') = (fechado_at IS NULL)),
          CONSTRAINT saved_carts_encomendado_ck CHECK ((estado = 'encomendado') = (order_id IS NOT NULL)),
          CONSTRAINT saved_carts_contact_fk FOREIGN KEY (tenant_id, contact_id)
            REFERENCES platform.contacts (tenant_id, contact_id),
          CONSTRAINT saved_carts_order_fk FOREIGN KEY (tenant_id, order_id)
            REFERENCES platform.orders_mirror (tenant_id, id)
        )
        """
    )
    op.execute(f"CREATE UNIQUE INDEX saved_carts_aberto_uq ON {TABELA} (tenant_id, contact_id) WHERE estado = 'aberto'")
    op.execute(
        f"COMMENT ON TABLE {TABELA} IS "
        "'O carrinho que o cliente deixou a meio (KAM-393), um aberto por contacto. As linhas fechadas "
        "ficam para as contagens. Sem telefone e sem texto do cliente.'"
    )
    op.execute(
        f"COMMENT ON COLUMN {TABELA}.linhas IS "
        "'[{sku, qty, preco_minor}]. O preco e o que o cliente viu, so para lhe dizer que mudou: nenhuma encomenda o usa.'"
    )
    rls.enable_tenant_rls("saved_carts")
    op.execute(f"REVOKE ALL ON {TABELA} FROM PUBLIC")
    op.execute(
        f"GRANT SELECT, INSERT ({', '.join(INSERT_DA_APP)}), "
        f"UPDATE ({', '.join(UPDATE_DA_APP)}) ON {TABELA} TO kamba_app"
    )
    op.execute(f"GRANT SELECT (tenant_id), DELETE ON {TABELA} TO kamba_batch")


def downgrade() -> None:
    rls.disable_tenant_rls("saved_carts")
    op.execute(f"DROP TABLE {TABELA}")
