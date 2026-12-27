"""Tres avisos ao dono de um registo que faltavam, e quem escreve que o SMS saiu (KAM-538).

```text
ligar_numero   a loja esta criada, e falta o dono ligar o numero
cancelado      o registo acabou sem loja
abandonado     o registo parou por falta de resposta do dono
```

**O `onboarding-web` passa a escrever o `enviado_at`.** E ele que manda o SMS, a pedido do lote. Se a resposta
se perdesse e ele reiniciasse, o lote pedia outra vez e o dono recebia dois. Entra como `kamba_app`, com o
contexto da loja do registo: so ve e so escreve os avisos dela, e so essa coluna.

O `downgrade` apaga os avisos dos tres tipos novos, porque a regra antiga nao os admite. O dono continua a ver
o estado na pagina.
"""

from __future__ import annotations

from alembic import op

revision = "0178"
down_revision = "0172"
branch_labels = None
depends_on = None
# So alarga: a versao anterior nao escreve os tres avisos novos, e le os outros na mesma.
fase = "expand"

AVISOS = "platform.onboarding_aviso"
#: Os que nao levam motivo publico. Os outros dois, `rejeitado` e `pedir_info`, exigem-no.
SEM_MOTIVO = "'aprovado', 'recurso_decidido', 'falta_aceitar'"
#: O dominio por extenso, que ja e o da coluna: o gate 3b nao le um CHECK sobre ela sem os valores.
COM_MOTIVO = (
    "(motivo_publico IS NOT NULL AND motivo_publico IN "
    "('nao_foi_possivel_validar', 'documento_expirado', 'categoria_nao_permitida', 'informacao_em_falta'))"
)
NOVOS = "'ligar_numero', 'cancelado', 'abandonado'"


def upgrade() -> None:
    op.execute(
        f"ALTER TABLE {AVISOS} DROP CONSTRAINT onboarding_aviso_aviso_ck, DROP CONSTRAINT onboarding_aviso_motivo_ck, "
        f"ADD CONSTRAINT onboarding_aviso_aviso_ck CHECK (aviso IN ('rejeitado', 'pedir_info', {SEM_MOTIVO}, {NOVOS})), "
        f"ADD CONSTRAINT onboarding_aviso_motivo_ck CHECK (aviso IN ({SEM_MOTIVO}, {NOVOS}) OR {COM_MOTIVO})"
    )
    op.execute(f"GRANT SELECT (id, onboarding_id, tenant_id, enviado_at), UPDATE (enviado_at) ON {AVISOS} TO kamba_app")


def downgrade() -> None:
    op.execute(f"REVOKE SELECT (id, onboarding_id, tenant_id, enviado_at), UPDATE (enviado_at) ON {AVISOS} FROM kamba_app")
    # Com a RLS `FORCE` o dono da tabela tambem nao ve linhas: sem isto o `DELETE` apagava zero, e a regra nao entrava.
    op.execute(f"ALTER TABLE {AVISOS} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"DELETE FROM {AVISOS} WHERE aviso IN ({NOVOS})")
    op.execute(f"ALTER TABLE {AVISOS} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"ALTER TABLE {AVISOS} DROP CONSTRAINT onboarding_aviso_aviso_ck, DROP CONSTRAINT onboarding_aviso_motivo_ck, "
        f"ADD CONSTRAINT onboarding_aviso_aviso_ck CHECK (aviso IN ('rejeitado', 'pedir_info', {SEM_MOTIVO})), "
        f"ADD CONSTRAINT onboarding_aviso_motivo_ck CHECK (aviso IN ({SEM_MOTIVO}) OR {COM_MOTIVO})"
    )
