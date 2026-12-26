"""O consumo das reservas tranca as ofertas pela ordem da criacao (KAM-501).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a mensagem que o
`alembic history` imprime.

## O que faltava

A `stock_consumir_reservas` (`0094`) trancava as ofertas com `ORDER BY o.sku`, a ordem da lingua da base
(`en_US.utf8`), e o COM reserva pela dos *bytes*. Com codigos so em maiusculas ou so em minusculas
coincidem. Com os dois misturados nao: a base poe `abacate` antes de `Zebra`, e o COM `Zebra` antes de
`abacate`. Um pagamento e uma encomenda nova dos mesmos dois artigos ficavam a espera um do outro, e a
base matava um deles.

## O que muda

So a ordem, que passa a ser a dos *bytes* (`COLLATE "C"`). As outras vias que prendem varias ofertas sao
do `services/com`, e a reposicao da loja de ensaio (`tools/k3s_staging/reposicao.py`).

## O `downgrade`

Repoe a ordem anterior. Nao toca em linhas.
"""

from __future__ import annotations

from alembic import op

revision = "0150"
down_revision = "0147"
branch_labels = None
depends_on = None
# So muda a ordem das trancas: a versao anterior da aplicacao chama a funcao da mesma forma.
fase = "expand"

FUNCAO = "platform.stock_consumir_reservas(uuid)"
ANTES = "ORDER BY o.sku\n"
DEPOIS = 'ORDER BY o.sku COLLATE "C"\n'


def _trocar(funcao: str, antes: str, depois: str) -> None:
    """A da `0129`: troca uma linha no corpo que a base tem, e falha se nao a encontrar uma so vez."""
    op.execute(
        f"""
        DO $troca$
        DECLARE
          v_corpo text := pg_get_functiondef('{funcao}'::regprocedure);
          v_antes text := $a${antes}$a$;
        BEGIN
          IF (length(v_corpo) - length(replace(v_corpo, v_antes, ''))) <> length(v_antes) THEN
            RAISE EXCEPTION 'a {funcao} nao tem uma, e uma so, linha para trocar';
          END IF;
          EXECUTE replace(v_corpo, v_antes, $d${depois}$d$);
        END $troca$
        """
    )


def upgrade() -> None:
    _trocar(FUNCAO, ANTES, DEPOIS)


def downgrade() -> None:
    _trocar(FUNCAO, DEPOIS, ANTES)
