"""O lote apaga a auditoria das ferramentas com mais de 90 dias (KAM-564).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

Decisao do fundador de 2026-12-28. O gatilho da `0021` recusava tudo a todos. Passa a deixar sair uma linha
apagada pelo `kamba_batch` com mais de 90 dias, e mais nada: a auditoria recente continua a nao se poder apagar,
por ninguem, e o `UPDATE` e o `TRUNCATE` continuam recusados a todos, ao lote tambem.

Os 90 dias estao escritos no gatilho de proposito: sao a barreira da base. Um prazo mais curto na `politica.py` nao
apaga aqui mais cedo, e a unidade fica `falhou` no `purge_log`.

## O `downgrade`

Tira o privilegio e repoe o gatilho da `0021`. Nao traz de volta o que a purga apagou.
"""

from __future__ import annotations

from alembic import op

revision = "0201"
down_revision = "0200"
branch_labels = None
depends_on = None

fase = "expand"

#: O corpo da `0021`, sem mudar uma letra.
RECUSA = """
          RAISE EXCEPTION
            'platform.tool_audit e append-only: % recusado (KAM-028, docs/tecnica/02 §6.4)',
            TG_OP
            USING ERRCODE = 'integrity_constraint_violation';"""


def _gatilho(excepcao: str, comentario: str) -> None:
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION platform.tool_audit_imutavel() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN{excepcao}{RECUSA}
        END $$
        """
    )
    op.execute(f"COMMENT ON FUNCTION platform.tool_audit_imutavel() IS '{comentario}'")


def upgrade() -> None:
    # Os `IF` sao dois: num `TRUNCATE` nao ha `OLD`, e o PL/pgSQL nao promete a ordem de um `AND`.
    _gatilho(
        """
          IF TG_OP = 'DELETE' AND current_user = 'kamba_batch' THEN
            IF OLD.ts < now() - interval '90 days' THEN
              RETURN OLD;
            END IF;
          END IF;""",
        "Levanta excepcao em UPDATE, DELETE e TRUNCATE de platform.tool_audit, menos no DELETE do kamba_batch "
        "de uma linha com mais de 90 dias (KAM-564). SECURITY INVOKER: o current_user e quem apaga.",
    )
    op.execute("GRANT DELETE ON platform.tool_audit TO kamba_batch")


def downgrade() -> None:
    op.execute("REVOKE DELETE ON platform.tool_audit FROM kamba_batch")
    _gatilho(
        "",
        "Levanta excepcao em UPDATE, DELETE e TRUNCATE de platform.tool_audit. "
        "SECURITY INVOKER: nao precisa de privilegio nenhum para recusar.",
    )
