"""Dois avisos ao dono de um registo que faltavam, e quem escreve que o SMS saiu (KAM-538).

```text
ligar_numero   a loja esta criada, e falta o dono ligar o numero
cancelado      o registo acabou sem loja
```

**O `onboarding-web` passa a escrever o `enviado_at`.** E ele que manda o SMS, a pedido do lote. Se a resposta
se perdesse e ele reiniciasse, o lote pedia outra vez e o dono recebia dois. Entra como `kamba_app`, com o
contexto da loja do registo: so ve e so escreve os avisos dela, e so essa coluna.

O `downgrade` apaga os avisos dos dois tipos novos, porque a regra antiga nao os admite. O dono continua a ver
o estado na pagina.
"""

from __future__ import annotations

from alembic import op

revision = "0178"
down_revision = "0172"
branch_labels = None
depends_on = None
# So alarga: a versao anterior nao escreve os dois avisos novos, e le os outros na mesma.
fase = "expand"

AVISOS = "platform.onboarding_aviso"
ANTES = ("aprovado", "rejeitado", "pedir_info", "recurso_decidido", "falta_aceitar")
NOVOS = ("ligar_numero", "cancelado")
SEM_MOTIVO = ("aprovado", "recurso_decidido", "falta_aceitar")


def _lista(valores: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in valores)


def _regras(avisos: tuple[str, ...], sem_motivo: tuple[str, ...]) -> None:
    op.execute(
        f"ALTER TABLE {AVISOS} DROP CONSTRAINT onboarding_aviso_aviso_ck, DROP CONSTRAINT onboarding_aviso_motivo_ck, "
        f"ADD CONSTRAINT onboarding_aviso_aviso_ck CHECK (aviso IN ({_lista(avisos)})), "
        f"ADD CONSTRAINT onboarding_aviso_motivo_ck CHECK (aviso IN ({_lista(sem_motivo)}) OR motivo_publico IS NOT NULL)"
    )


def upgrade() -> None:
    _regras(ANTES + NOVOS, SEM_MOTIVO + NOVOS)
    op.execute(f"GRANT SELECT (id, onboarding_id, tenant_id, enviado_at), UPDATE (enviado_at) ON {AVISOS} TO kamba_app")


def downgrade() -> None:
    op.execute(f"REVOKE SELECT (id, onboarding_id, tenant_id, enviado_at), UPDATE (enviado_at) ON {AVISOS} FROM kamba_app")
    # Com a RLS `FORCE` o dono da tabela tambem nao ve linhas: sem isto o `DELETE` apagava zero, e a regra nao entrava.
    op.execute(f"ALTER TABLE {AVISOS} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"DELETE FROM {AVISOS} WHERE aviso IN ({_lista(NOVOS)})")
    op.execute(f"ALTER TABLE {AVISOS} FORCE ROW LEVEL SECURITY")
    _regras(ANTES, SEM_MOTIVO)
