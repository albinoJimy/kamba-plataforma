"""Ficha do produto que a politica nova recusou: offer_terms.ficha_recusada_at (KAM-479).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## A coluna

`ficha_recusada_at`: desde quando a ficha de agora esta calada. Nula, o cliente
le-a. Escreve-a a re-analise de uma politica nova, na transaccao da decisao, e
limpa-a a gravacao de um texto aprovado. O produto continua `publicado`.

Uma coluna, e nao uma pergunta a `screening_decision`: a decisao e sobre o nome
**e** a ficha, e um nome novo dava outro resumo, sem decisao, que devolvia ao
cliente o texto recusado.

Com os Pods antigos ainda a responder, ou numa reversao so da imagem, o COM e o
IDX anteriores nao conhecem a coluna: mostram as caladas, e gravar nao a limpa. A
re-analise seguinte acerta a marca com as decisoes.

## A descida

**Recusa** se houver fichas caladas: sem a coluna o cliente voltava a le-las.
"""

from __future__ import annotations

from alembic import op

revision = "0145"
down_revision = "0143"
branch_labels = None
depends_on = None
# So acrescenta uma coluna sem omissao: a versao anterior da aplicacao nao a conhece.
fase = "expand"

OFERTAS = "platform.offer_terms"


def upgrade() -> None:
    op.execute(f"ALTER TABLE {OFERTAS} ADD COLUMN ficha_recusada_at timestamptz")
    op.execute(
        f"COMMENT ON COLUMN {OFERTAS}.ficha_recusada_at IS "
        "'Desde quando a ficha nao sai ao cliente, por a politica de conteudos a recusar (KAM-479). "
        "Nula: sai. O produto continua a venda.'"
    )
    op.execute(f"GRANT UPDATE (ficha_recusada_at) ON {OFERTAS} TO kamba_app")


def downgrade() -> None:
    # Com o `FORCE`, o dono ve zero linhas e a guarda passava sempre (KAM-050).
    op.execute(f"ALTER TABLE {OFERTAS} NO FORCE ROW LEVEL SECURITY")
    linhas = (
        op.get_bind()
        .exec_driver_sql(f"SELECT count(*) FROM {OFERTAS} WHERE ficha_recusada_at IS NOT NULL")
        .scalar_one()
    )
    op.execute(f"ALTER TABLE {OFERTAS} FORCE ROW LEVEL SECURITY")
    if linhas:
        raise RuntimeError(
            f"downgrade da 0145 recusado: ha {linhas} ficha(s) que a politica recusou, e sem a coluna "
            "o cliente volta a le-las. Corrija-as ou apague-as antes de descer."
        )
    op.execute(f"REVOKE UPDATE (ficha_recusada_at) ON {OFERTAS} FROM kamba_app")
    op.execute(f"ALTER TABLE {OFERTAS} DROP COLUMN ficha_recusada_at")
