"""As mensagens-modelo de cada loja na Meta, e tres avisos do guia ao dono (KAM-550).

```text
message_templates.waba_id      a conta da Meta de que a linha fala; nulo nas que se escreveram a mao
message_templates.tentado_at   a ultima vez que o lote perguntou a Meta por ela
message_templates.motivo       porque e que a Meta a recusou, ou `apagada_na_meta`
message_templates.pendente_at  desde quando espera pela resposta da Meta
onboarding_aviso.aviso         `reconectar`, `sincronizacao_falhou` e `sincronizacao_lembrete`
```

Quem cria a linha e o `onboarding-lote`, como `kamba_batch`, que ja tem o `INSERT` desde a `0010`. **O `kamba_app` continua
sem ele**: so passa a escrever o `motivo`, que chega nos avisos da Meta (KAM-441).

**Quem juntar isto com a `0181`, dos casos por ver,** tem de levar tambem `loja_suspensa` e `loja_reposta` para as duas regras do
`onboarding_aviso`: cada revisao escreve a lista inteira.

O `downgrade` tira as quatro colunas e apaga os avisos dos tres tipos novos, que a regra antiga nao admite. As linhas das
mensagens ficam.
"""

from __future__ import annotations

from alembic import op

revision = "0191"
down_revision = "0182"
branch_labels = None
depends_on = None
# So alarga: a versao anterior nao le as colunas novas nem escreve os avisos novos.
fase = "expand"

MODELOS = "platform.message_templates"
AVISOS = "platform.onboarding_aviso"
#: Os que nao levam motivo publico, ate a `0178`.
SEM_MOTIVO = "'aprovado', 'recurso_decidido', 'falta_aceitar', 'ligar_numero', 'cancelado', 'abandonado'"
#: O dominio por extenso, como na `0178`: o gate 3b nao le um CHECK sobre a coluna sem os valores.
COM_MOTIVO = (
    "(motivo_publico IS NOT NULL AND motivo_publico IN "
    "('nao_foi_possivel_validar', 'documento_expirado', 'categoria_nao_permitida', 'informacao_em_falta'))"
)
NOVOS = "'reconectar', 'sincronizacao_falhou', 'sincronizacao_lembrete'"


def _regras(sem_motivo: str) -> None:
    op.execute(
        f"ALTER TABLE {AVISOS} DROP CONSTRAINT onboarding_aviso_aviso_ck, DROP CONSTRAINT onboarding_aviso_motivo_ck, "
        f"ADD CONSTRAINT onboarding_aviso_aviso_ck CHECK (aviso IN ('rejeitado', 'pedir_info', {sem_motivo})), "
        f"ADD CONSTRAINT onboarding_aviso_motivo_ck CHECK (aviso IN ({sem_motivo}) OR {COM_MOTIVO})"
    )


def upgrade() -> None:
    op.execute(f"ALTER TABLE {MODELOS} ADD COLUMN waba_id text, ADD COLUMN tentado_at timestamptz, ADD COLUMN motivo text, ADD COLUMN pendente_at timestamptz")
    op.execute(
        f"COMMENT ON COLUMN {MODELOS}.waba_id IS "
        "'A conta da Meta em que a mensagem esta (KAM-550). Nulo numa linha escrita a mao.'"
    )
    op.execute(
        f"COMMENT ON COLUMN {MODELOS}.tentado_at IS 'A ultima vez que o lote perguntou a Meta por ela (KAM-550). Nulo: ainda nao perguntou.'"
    )
    op.execute(
        f"COMMENT ON COLUMN {MODELOS}.motivo IS "
        "'Porque e que a Meta a recusou, em minusculas, ou apagada_na_meta (KAM-550). E um codigo da Meta, e por isso sem dominio fechado.'"
    )
    op.execute(f"COMMENT ON COLUMN {MODELOS}.pendente_at IS 'Desde quando espera pela resposta da Meta (KAM-550). Nulo quando nao espera.'")
    op.execute(f"GRANT UPDATE (motivo) ON {MODELOS} TO kamba_app")
    _regras(f"{SEM_MOTIVO}, {NOVOS}")


def downgrade() -> None:
    # Com a RLS `FORCE` o dono da tabela tambem nao ve linhas: sem isto o `DELETE` apagava zero, e a regra nao entrava.
    op.execute(f"ALTER TABLE {AVISOS} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"DELETE FROM {AVISOS} WHERE aviso IN ({NOVOS})")
    op.execute(f"ALTER TABLE {AVISOS} FORCE ROW LEVEL SECURITY")
    _regras(SEM_MOTIVO)
    op.execute(f"ALTER TABLE {MODELOS} DROP COLUMN pendente_at, DROP COLUMN motivo, DROP COLUMN tentado_at, DROP COLUMN waba_id")
