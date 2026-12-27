"""Confirmar a conta bancaria tranca pela mesma ordem de quem troca o dono e de quem para a loja (KAM-519).

A primeira linha e **sem acentos**: e a mensagem que o `alembic history` imprime.

A `definir_dono` (`0141`) pede a tranca das confirmacoes e depois a linha da loja. A `confirmacoes_suspender`
(`0139`) tambem: a chave estrangeira do `INSERT` prende essa linha. A `conta_bancaria_confirmar` (`0143`) fazia
ao contrario. Ao mesmo tempo, cada uma ficava a espera do que a outra tinha, e o PostgreSQL abortava uma (`40P01`).

**A ordem da casa:** a tranca das confirmacoes, e so depois a linha da `platform.tenants`.

A tranca pede-se em linha e nao pela `confirmacoes_suspensas_trancar`: sem tenant no contexto, a funcao
continua a devolver `invalido`, e a outra rebentava. A leitura da suspensao fica onde estava, para quem nao e o
dono nao saber por aqui que a loja esta parada.
"""

from __future__ import annotations

from alembic import op

revision = "0158"
down_revision = "0156"
branch_labels = None
depends_on = None
# So muda o corpo de uma funcao: os argumentos e os desfechos sao os mesmos.
fase = "expand"

CONFIRMAR = "platform.conta_bancaria_confirmar(text, uuid)"
A_LOJA = """-- A tranca da `definir_dono` e a da `conta_bancaria_pedir`.
          PERFORM 1 FROM platform.tenants t WHERE t.id = v_tenant FOR UPDATE;"""
A_TRANCA_E_A_LOJA = """-- Por esta ordem, que e a da `definir_dono` e a da `confirmacoes_suspender` (KAM-519).
          PERFORM pg_advisory_xact_lock_shared(hashtextextended('confirmacoes' || ':' || v_tenant::text, 0));
          PERFORM 1 FROM platform.tenants t WHERE t.id = v_tenant FOR UPDATE;"""


def upgrade() -> None:
    _trocar(CONFIRMAR, A_LOJA, A_TRANCA_E_A_LOJA)


def downgrade() -> None:
    _trocar(CONFIRMAR, A_TRANCA_E_A_LOJA, A_LOJA)


def _trocar(funcao: str, antes: str, depois: str) -> None:
    """A da `0129`: troca um troco no corpo que a base tem, e falha se nao o encontrar uma so vez."""
    op.execute(
        f"""
        DO $troca$
        DECLARE
          v_corpo text := pg_get_functiondef('{funcao}'::regprocedure);
          v_antes text := $a${antes}$a$;
        BEGIN
          IF (length(v_corpo) - length(replace(v_corpo, v_antes, ''))) <> length(v_antes) THEN
            RAISE EXCEPTION 'a {funcao} nao tem um, e um so, troco para trocar';
          END IF;
          EXECUTE replace(v_corpo, v_antes, $d${depois}$d$);
        END $troca$
        """
    )
