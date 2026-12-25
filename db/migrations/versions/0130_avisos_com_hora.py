"""Avisos guardados com hora de sair, e os de quem nao tem conversa (KAM-477 e KAM-478).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores.

Duas colunas na `platform.held_notices`:

```text
sai_apos   a partir de quando o aviso pode sair. Nula: logo que a conversa o permita
junto_a    o aviso em cuja mensagem este foi dito. Se o envio dela falhar, voltam os dois
```

E uma restricao mais larga: um aviso ao cliente pode nao ter conversa, e so nesse caso
fica `por_avisar` com o motivo `sem_conversa`, ou `calado` se um aviso mais novo o tornou
escusado. O contacto continua obrigatorio. A lista fechada dos motivos ganha tres.

## O `downgrade`

**Recusa** se ha avisos com um dos tres motivos: as restricoes antigas nao os aceitam, e
sao avisos que o cliente ainda nao recebeu.
"""

from __future__ import annotations

from alembic import op

revision = "0130"
down_revision = "0129"
branch_labels = None
depends_on = None
# So acrescenta e alarga: a versao anterior da aplicacao continua a escrever o que escrevia.
fase = "expand"

TABELA = "platform.held_notices"

ANTIGOS = (
    "'modo_humano', 'modo_dono', 'modo_pausada', 'passagem_a_espera', 'calado_no_envio', 'conversa_voltou', "
    "'substituido', 'ja_nao_e_verdade', 'tratado_pelo_colega', 'sem_arquivo', 'janela_fechada', 'nao_saiu', "
    "'por_enviar', 'avisado', 'dono_sem_conversa', 'sem_contacto_do_dono', 'dono_fora_do_assistente', 'dono_ja_sabe'"
)
NOVOS = "'a_juntar', 'horas_de_silencio', 'sem_conversa'"


def upgrade() -> None:
    op.execute(f"ALTER TABLE {TABELA} ADD COLUMN sai_apos timestamptz, ADD COLUMN junto_a uuid")
    op.execute(f"ALTER TABLE {TABELA} DROP CONSTRAINT held_notices_motivo_ck")
    op.execute(
        f"ALTER TABLE {TABELA} ADD CONSTRAINT held_notices_motivo_ck CHECK (motivo IN ({ANTIGOS}, {NOVOS}))"
    )
    op.execute(f"ALTER TABLE {TABELA} DROP CONSTRAINT held_notices_cliente_ck")
    op.execute(
        f"ALTER TABLE {TABELA} ADD CONSTRAINT held_notices_cliente_ck CHECK ("
        "destinatario <> 'cliente' OR (contact_id IS NOT NULL AND "
        "(conversation_id IS NOT NULL OR estado = 'calado' OR (estado = 'por_avisar' AND motivo = 'sem_conversa'))))"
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
    """Desce, e **recusa** se ha avisos com um dos motivos novos."""
    # Com o `FORCE`, o dono ve zero linhas e a guarda passava sempre (KAM-050).
    op.execute(f"ALTER TABLE {TABELA} NO FORCE ROW LEVEL SECURITY")
    linhas = op.get_bind().exec_driver_sql(
        f"SELECT count(*) FROM {TABELA} WHERE motivo IN ({NOVOS}) "
        "OR (destinatario = 'cliente' AND conversation_id IS NULL)"
    ).scalar_one()
    op.execute(f"ALTER TABLE {TABELA} FORCE ROW LEVEL SECURITY")
    if linhas:
        raise RuntimeError(
            f"downgrade da {revision} recusado: ha {linhas} aviso(s) a espera da hora, ou sem conversa. "
            "Espere que saiam, ou avise quem falta antes de descer."
        )
    op.execute(f"ALTER TABLE {TABELA} DROP CONSTRAINT held_notices_motivo_ck")
    op.execute(f"ALTER TABLE {TABELA} ADD CONSTRAINT held_notices_motivo_ck CHECK (motivo IN ({ANTIGOS}))")
    op.execute(f"ALTER TABLE {TABELA} DROP CONSTRAINT held_notices_cliente_ck")
    op.execute(
        f"ALTER TABLE {TABELA} ADD CONSTRAINT held_notices_cliente_ck CHECK ("
        "destinatario <> 'cliente' OR (contact_id IS NOT NULL AND conversation_id IS NOT NULL))"
    )
    op.execute(f"ALTER TABLE {TABELA} DROP COLUMN sai_apos, DROP COLUMN junto_a")
