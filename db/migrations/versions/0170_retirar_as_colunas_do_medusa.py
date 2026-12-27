"""As quatro colunas do Medusa saem da base (KAM-417, decisao D1 do fundador de 2026-12-22).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

O registo de comercio e o esquema `platform` (D3, opcao C). Nenhuma destas colunas guarda um dado de uma loja: medido em
`staging` a 2026-12-27, so a loja de ensaio tinha duas preenchidas, com valores que a semente inventou
(`docs/evidencia/KAM-417.md`).

## So depois da imagem que deixou de as ler

Ate ao primeiro passo do KAM-417, o COM lia a `tenants.medusa_merchant_id` em cada pedido. Aplicar esta revisao com essa
imagem no ar para as vendas. Por isso ela vai num lote **posterior** ao que instala o primeiro passo, e a imagem do COM
nao volta atras dele.

## O `downgrade`

Repoe as colunas, vazias, e o `UPDATE` que a aplicacao tinha em tres delas. Os valores nao voltam. A imagem anterior ao
primeiro passo recusa uma loja com a `medusa_merchant_id` vazia: quem descer ate la preenche-a antes.
"""

from __future__ import annotations

from alembic import op

revision = "0170"
down_revision = "0163"
branch_labels = None
depends_on = None
# Remove o que a versao anterior da aplicacao ja nao le nem escreve.
fase = "contract"

#: A tabela, a coluna, e se o `kamba_app` a podia alterar (`0007` e `0030`).
#: A `medusa_variant_id` ficou sempre de fora do `UPDATE` da oferta (`0028`).
COLUNAS = (
    ("platform.tenants", "medusa_sales_channel_id", True),
    ("platform.tenants", "medusa_merchant_id", True),
    ("platform.offer_terms", "medusa_variant_id", False),
    ("platform.orders_mirror", "medusa_order_id", True),
)


def upgrade() -> None:
    for tabela, coluna, _ in COLUNAS:
        op.execute(f"ALTER TABLE {tabela} DROP COLUMN {coluna}")


def downgrade() -> None:
    for tabela, coluna, alteravel in COLUNAS:
        op.execute(f"ALTER TABLE {tabela} ADD COLUMN {coluna} text")
        if alteravel:
            op.execute(f"GRANT UPDATE ({coluna}) ON {tabela} TO kamba_app")
