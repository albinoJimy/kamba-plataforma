"""O que a loja devolveu entra nas contas da pagina Vendas (KAM-520).

A primeira linha e **sem acentos**: e a mensagem que o `alembic history` imprime.

A `gmv_pago_minor` continua a ser a soma das encomendas pagas: um numero que se le no Registo sem saber de devolucoes.
O que voltou para o cliente fica ao lado, e a pagina faz a diferenca:

* `devolvido_minor`: quanto, nas encomendas pagas dessa janela;
* `pedidos_devolvidos`: quantas delas foram devolvidas por inteiro, que nao entram no valor medio.

As linhas que ja existem ficam a zero ate a volta seguinte, que refaz os trinta dias que a pagina mostra. O `kamba_batch`
ja le as tabelas de onde isto sai.

A restricao nao compara com os pagos de proposito. Se o codigo recuar com a base ja aqui, a volta antiga reescreve os pagos e
deixa estas duas como estavam: comparadas, uma so linha fazia falhar as contas todas da loja.
"""

from __future__ import annotations

from alembic import op

revision = "0160"
down_revision = "0159"
branch_labels = None
depends_on = None
# So acrescenta, com valor por omissao: a volta da versao anterior continua a escrever.
fase = "expand"

AGREGADO = "dat.agg_tenant_dia"


def upgrade() -> None:
    op.execute(
        f"""
        ALTER TABLE {AGREGADO}
          ADD COLUMN pedidos_devolvidos integer NOT NULL DEFAULT 0,
          ADD COLUMN devolvido_minor bigint NOT NULL DEFAULT 0,
          ADD CONSTRAINT agg_tenant_dia_devolvido_ck CHECK (
            pedidos_devolvidos >= 0 AND devolvido_minor >= 0)
        """
    )


def downgrade() -> None:
    op.execute(f"ALTER TABLE {AGREGADO} DROP COLUMN devolvido_minor, DROP COLUMN pedidos_devolvidos")
