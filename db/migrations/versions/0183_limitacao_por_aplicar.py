"""Uma decisao sobre uma loja limitada que falha sempre da alerta (KAM-542).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

A `v_limitacoes_por_decidir` (`0163`) dizia parada uma decisao por aplicar ha uma hora, e contava essa hora desde o
`efeito_pendente_at`. O lote reescreve-o a cada tentativa que falha (`SQL_MARCAR_EFEITO`), de minutos em minutos: quanto mais
falhava, menos parecia parada. Passa a contar desde a decisao, como a `v_nomes_por_rever` (`0151`) e a `v_casos_por_ver`
(`0181`).

Troca-se so essa condicao, no corpo que a base tem: o resto da vista continua a ser o da `0163`.
"""

from __future__ import annotations

from alembic import op

revision = "0183"
down_revision = "0181"
branch_labels = None
depends_on = None
# A vista tem as mesmas colunas: a versao anterior da aplicacao le-a como antes.
fase = "expand"

VISTA = "platform.v_limitacoes_por_decidir"

#: Como o PostgreSQL 18 escreve a condicao da `0163`. Se outra versao a escrever de outra maneira, a revisao falha.
DESDE_A_TENTATIVA = "(r.efeito_pendente_at < (now() - '01:00:00'::interval))"
DESDE_A_DECISAO = (
    "(( SELECT max(l.em) AS max\n               FROM platform.review_decision_log l\n"
    "              WHERE (l.case_id = r.id)) < (now() - '01:00:00'::interval))"
)


def upgrade() -> None:
    _trocar(DESDE_A_TENTATIVA, DESDE_A_DECISAO)


def downgrade() -> None:
    _trocar(DESDE_A_DECISAO, DESDE_A_TENTATIVA)


def _trocar(antes: str, depois: str) -> None:
    """A da `0129`, numa vista: troca um trecho do corpo que a base tem, e falha se nao o encontrar uma so vez."""
    op.execute(
        f"""
        DO $troca$
        DECLARE
          v_corpo text := pg_get_viewdef('{VISTA}'::regclass);
          v_antes text := $a${antes}$a$;
        BEGIN
          IF (length(v_corpo) - length(replace(v_corpo, v_antes, ''))) <> length(v_antes) THEN
            RAISE EXCEPTION 'a {VISTA} nao tem uma, e uma so, condicao para trocar';
          END IF;
          EXECUTE 'CREATE OR REPLACE VIEW {VISTA} WITH (security_invoker = true) AS ' || replace(v_corpo, v_antes, $d${depois}$d$);
        END $troca$
        """
    )
