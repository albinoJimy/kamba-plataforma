"""Codigo de barras opcional na oferta, unico por loja (KAM-385).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## A coluna

`offer_terms.codigo_barras`, opcional. Guarda-se como o dono o escreveu, so com
algarismos: 8, 12, 13 ou 14, com o algarismo de controlo certo (GTIN). Um codigo
interno da loja com letras e a referencia (`sku`), que ja se procura.

O algarismo de controlo apanha um engano ao escrever, que dava ao cliente o
artigo errado sem ninguem ver.

## Unico por loja, na forma de catorze algarismos

O mesmo artigo le-se com 12 algarismos num leitor e com 13 noutro, com um zero a
frente. O indice compara a forma de catorze, e por isso as duas sao o mesmo
codigo. Um produto arquivado ou apagado larga o dele: arquivar e terminal, o
painel nao o mostra, e o dono nao tinha como o libertar.

## A vista fica como esta

A `v_oferta_viva` nao ganha a coluna: o codigo procura-se e nunca se mostra ao
cliente, e o que a vista tem e o que o Vendedor pode citar.

## A descida

**Recusa** se houver codigos escritos: so o dono os sabe.
"""

from __future__ import annotations

from alembic import op

revision = "0149"
# O lote que a junta encadeia-a na ultima da `main`.
down_revision = "0148"
branch_labels = None
depends_on = None
# So acrescenta uma coluna opcional: a versao anterior da aplicacao nao a conhece.
fase = "expand"

OFERTAS = "platform.offer_terms"

#: Da direita para a esquerda, os pesos sao 1 e 3: com catorze algarismos, os impares pesam 3. Por
#: extenso, porque o gate 3b le as instrucoes sem executar a revisao.
SOMA = (
    "3 * substr(lpad(codigo_barras, 14, '0'), 1, 1)::integer + "
    "1 * substr(lpad(codigo_barras, 14, '0'), 2, 1)::integer + "
    "3 * substr(lpad(codigo_barras, 14, '0'), 3, 1)::integer + "
    "1 * substr(lpad(codigo_barras, 14, '0'), 4, 1)::integer + "
    "3 * substr(lpad(codigo_barras, 14, '0'), 5, 1)::integer + "
    "1 * substr(lpad(codigo_barras, 14, '0'), 6, 1)::integer + "
    "3 * substr(lpad(codigo_barras, 14, '0'), 7, 1)::integer + "
    "1 * substr(lpad(codigo_barras, 14, '0'), 8, 1)::integer + "
    "3 * substr(lpad(codigo_barras, 14, '0'), 9, 1)::integer + "
    "1 * substr(lpad(codigo_barras, 14, '0'), 10, 1)::integer + "
    "3 * substr(lpad(codigo_barras, 14, '0'), 11, 1)::integer + "
    "1 * substr(lpad(codigo_barras, 14, '0'), 12, 1)::integer + "
    "3 * substr(lpad(codigo_barras, 14, '0'), 13, 1)::integer + "
    "1 * substr(lpad(codigo_barras, 14, '0'), 14, 1)::integer"
)


def upgrade() -> None:
    op.execute(
        f"""
        ALTER TABLE {OFERTAS}
          ADD COLUMN codigo_barras text
            CONSTRAINT offer_terms_codigo_barras_ck CHECK (
              CASE WHEN codigo_barras ~ '^([0-9]{{8}}|[0-9]{{12,14}})$' AND codigo_barras !~ '^0+$'
                   THEN ({SOMA}) % 10 = 0
                   ELSE codigo_barras IS NULL
              END)
        """
    )
    op.execute(
        f"CREATE UNIQUE INDEX offer_terms_codigo_barras_uq ON {OFERTAS} (tenant_id, lpad(codigo_barras, 14, '0')) "
        "WHERE codigo_barras IS NOT NULL AND deleted_at IS NULL AND estado <> 'arquivado'"
    )
    op.execute(
        f"COMMENT ON COLUMN {OFERTAS}.codigo_barras IS "
        "'O codigo de barras do produto (KAM-385), escrito pelo dono. Procura-se, e nunca se mostra ao cliente.'"
    )
    op.execute(f"GRANT UPDATE (codigo_barras) ON {OFERTAS} TO kamba_app")


def downgrade() -> None:
    """Desce, e **recusa** se houver codigos escritos."""
    # Com o `FORCE`, o dono ve zero linhas e a guarda passava sempre (KAM-050).
    op.execute(f"ALTER TABLE {OFERTAS} NO FORCE ROW LEVEL SECURITY")
    linhas = (
        op.get_bind().exec_driver_sql(f"SELECT count(*) FROM {OFERTAS} WHERE codigo_barras IS NOT NULL").scalar_one()
    )
    op.execute(f"ALTER TABLE {OFERTAS} FORCE ROW LEVEL SECURITY")
    if linhas:
        raise RuntimeError(
            f"downgrade da 0149 recusado: ha {linhas} produto(s) com codigo de barras, e so o dono os sabe. "
            "Exporte-os antes de descer."
        )
    op.execute(f"REVOKE UPDATE (codigo_barras) ON {OFERTAS} FROM kamba_app")
    op.execute("DROP INDEX platform.offer_terms_codigo_barras_uq")
    op.execute(f"ALTER TABLE {OFERTAS} DROP COLUMN codigo_barras")
