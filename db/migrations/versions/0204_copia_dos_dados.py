"""O endereco da copia dos dados que o cliente pede (KAM-576, criterio 11).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

O pedido e um `dsar_requests` de tipo `exportacao`. O endereco leva uma chave ao acaso, e aqui fica so o SHA-256 dela:
quem leia a base nao abre a copia de ninguem. A copia nao se guarda: escreve-se quando se abre o endereco, e o prazo de
cinco minutos conta do `copia_em`.
"""

from __future__ import annotations

from alembic import op

revision = "0204"
down_revision = "0203"
branch_labels = None
depends_on = None

fase = "expand"


def upgrade() -> None:
    op.execute("ALTER TABLE platform.dsar_requests ADD COLUMN copia_hash bytea, ADD COLUMN copia_em timestamptz")
    op.execute(
        "ALTER TABLE platform.dsar_requests ADD CONSTRAINT dsar_requests_copia_ck "
        "CHECK (num_nonnulls(copia_hash, copia_em) = 0 "
        "OR (num_nonnulls(copia_hash, copia_em) = 2 AND octet_length(copia_hash) = 32 AND tipo = 'exportacao')) NOT VALID"
    )
    op.execute("ALTER TABLE platform.dsar_requests VALIDATE CONSTRAINT dsar_requests_copia_ck")
    op.execute(
        "CREATE UNIQUE INDEX dsar_requests_copia_uq ON platform.dsar_requests (copia_hash) WHERE copia_hash IS NOT NULL"
    )
    op.execute("GRANT UPDATE (copia_hash, copia_em) ON platform.dsar_requests TO kamba_app")
    op.execute(
        "COMMENT ON COLUMN platform.dsar_requests.copia_hash IS "
        "'SHA-256 da chave do endereco da copia dos dados (KAM-576). A chave so existe na mensagem ao cliente.'"
    )
    op.execute(
        "COMMENT ON COLUMN platform.dsar_requests.copia_em IS "
        "'Quando se deu o endereco da copia. Vale cinco minutos (KAM-576).'"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE platform.dsar_requests DROP COLUMN copia_hash, DROP COLUMN copia_em")
