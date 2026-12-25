"""Caracteristicas do produto no indice de pesquisa: search_doc.caracteristicas_canon (KAM-386).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

A categoria, a marca e a descricao ja tinham coluna desde a `0045`. As
caracteristicas da ficha (KAM-388) entram na `descr_norm`, onde a pesquisa por
palavras as encontra, e aqui em separado, `nome:valor` normalizados: e daqui que
o assistente sabe que «azul» e uma cor desta loja e nao uma palavra qualquer.

**Nula quer dizer «escrito sem a ficha»**, e nao «sem caracteristicas» (essa e a
lista vazia). E a marca pela qual a reindexacao reconhece os documentos por
reescrever quando a `KAMBA_FILTROS_DA_PESQUISA` se liga ou desliga. Por isso a
coluna nao tem valor por omissao.
"""

from __future__ import annotations

from alembic import op

revision = "0137"
down_revision = "0131"
branch_labels = None
depends_on = None
# So acrescenta uma coluna anulavel: a versao anterior nao a le nem a escreve.
fase = "expand"


def upgrade() -> None:
    op.execute("ALTER TABLE idx.search_doc ADD COLUMN caracteristicas_canon text[]")
    op.execute(
        "COMMENT ON COLUMN idx.search_doc.caracteristicas_canon IS "
        "'As caracteristicas da ficha, nome:valor normalizados (KAM-386). Nula: documento escrito sem a ficha.'"
    )


def downgrade() -> None:
    """Perde so o que a reindexacao volta a escrever a partir da `offer_terms`."""
    op.execute("ALTER TABLE idx.search_doc DROP COLUMN caracteristicas_canon")
