"""Avisos guardados com hora de sair, e os de quem nao tem conversa (KAM-477 e KAM-478).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores.

Duas colunas na `platform.held_notices`:

```text
sai_apos   a partir de quando o aviso pode sair. Nula: logo que a conversa o permita
junto_a    o aviso em cuja mensagem este foi dito. Se o envio dela falhar, voltam os dois
```

E uma restricao mais larga: um aviso ao cliente pode nao ter conversa, e so nesse caso
fica `por_avisar` com o motivo `sem_conversa`. O contacto continua obrigatorio.

## O `downgrade`

**Recusa** se ha avisos sem conversa: a restricao antiga nao os aceita, e apaga-los era
perder o sinal que a loja tem de que o cliente nao foi avisado. Os que esperam pela hora
ficam, e saem mais cedo.
"""

from __future__ import annotations

from alembic import op

revision = "0122"
down_revision = "0121"
branch_labels = None
depends_on = None
# So acrescenta e alarga: a versao anterior da aplicacao continua a escrever o que escrevia.
fase = "expand"

TABELA = "platform.held_notices"


def _restringir(condicao: str) -> None:
    op.execute(f"ALTER TABLE {TABELA} DROP CONSTRAINT held_notices_cliente_ck")
    op.execute(f"ALTER TABLE {TABELA} ADD CONSTRAINT held_notices_cliente_ck CHECK ({condicao})")


def upgrade() -> None:
    op.execute(f"ALTER TABLE {TABELA} ADD COLUMN sai_apos timestamptz, ADD COLUMN junto_a uuid")
    _restringir(
        "destinatario <> 'cliente' OR (contact_id IS NOT NULL AND "
        "(conversation_id IS NOT NULL OR (estado = 'por_avisar' AND motivo = 'sem_conversa')))"
    )
    op.execute(
        f"COMMENT ON COLUMN {TABELA}.sai_apos IS "
        "'A partir de quando o aviso pode sair (KAM-477). Nula: logo que a conversa o permita.'"
    )
    op.execute(
        f"COMMENT ON COLUMN {TABELA}.junto_a IS "
        "'O event_id do aviso em cuja mensagem este foi dito (KAM-477).'"
    )
    op.execute(f"GRANT INSERT (sai_apos), UPDATE (sai_apos, junto_a) ON {TABELA} TO kamba_app")


def downgrade() -> None:
    """Desce, e **recusa** se ha avisos sem conversa."""
    # Com o `FORCE`, o dono ve zero linhas e a guarda passava sempre (KAM-050).
    op.execute(f"ALTER TABLE {TABELA} NO FORCE ROW LEVEL SECURITY")
    linhas = op.get_bind().exec_driver_sql(
        f"SELECT count(*) FROM {TABELA} WHERE destinatario = 'cliente' AND conversation_id IS NULL"
    ).scalar_one()
    op.execute(f"ALTER TABLE {TABELA} FORCE ROW LEVEL SECURITY")
    if linhas:
        raise RuntimeError(
            f"downgrade da {revision} recusado: ha {linhas} aviso(s) de clientes sem conversa. "
            "Avise-os antes de descer."
        )
    _restringir("destinatario <> 'cliente' OR (contact_id IS NOT NULL AND conversation_id IS NOT NULL)")
    op.execute(f"ALTER TABLE {TABELA} DROP COLUMN sai_apos, DROP COLUMN junto_a")
