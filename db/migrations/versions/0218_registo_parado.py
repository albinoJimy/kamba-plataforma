"""O aviso de que um registo parado vai fechar, e o fecho a partir da revisao (KAM-537).

```text
onboarding_aviso.aviso   `vai_fechar`: o dono nao da passo ha 11 dias, e o registo fecha dai a 3
onboarding_transicoes    um caso em `em_revisao` passa a poder ser abandonado
onboarding_otp           o lote ve quando o dono entrou com o codigo, ou ate quando vale o que pediu; nunca o HMAC dele
```

A segunda faz falta porque um registo aprovado por uma pessoa, a que so faltam os contratos, fica em `em_revisao` a espera
do dono. As outras fases em que o dono pode parar ja a tinham desde a `0058`.

As duas regras do `onboarding_aviso` levam a lista inteira, como na `0191`.

O `downgrade` apaga os avisos do tipo novo, que a regra antiga nao admite. Um caso abandonado entretanto fica abandonado.
"""

from __future__ import annotations

from alembic import op

revision = "0218"
down_revision = "0216"
branch_labels = None
depends_on = None
# So alarga: a versao anterior nao escreve o aviso novo nem pede a transicao nova.
fase = "expand"

AVISOS = "platform.onboarding_aviso"
TRANSICOES = "platform.onboarding_transicoes()"
#: Os que nao levam motivo publico, ate a `0191`.
SEM_MOTIVO = (
    "'aprovado', 'recurso_decidido', 'falta_aceitar', 'ligar_numero', 'cancelado', 'abandonado', "
    "'loja_suspensa', 'loja_reposta', 'reconectar', 'sincronizacao_falhou', 'sincronizacao_lembrete'"
)
#: O dominio por extenso, como na `0181`: o gate 3b nao le um CHECK sobre a coluna sem os valores.
COM_MOTIVO = (
    "(motivo_publico IS NOT NULL AND motivo_publico IN "
    "('nao_foi_possivel_validar', 'documento_expirado', 'categoria_nao_permitida', 'informacao_em_falta'))"
)
NOVO = "'vai_fechar'"
OTP = "platform.onboarding_otp"
HORAS_DO_OTP = "onboarding_id, usado_at, expira_at"

LINHA = "('kyc_pendente', 'abandonar', 'abandonado'),"
LINHA_NOVA = """('kyc_pendente', 'abandonar', 'abandonado'),
                 ('em_revisao', 'abandonar', 'abandonado'),"""


def _regras(sem_motivo: str) -> None:
    op.execute(
        f"ALTER TABLE {AVISOS} DROP CONSTRAINT onboarding_aviso_aviso_ck, DROP CONSTRAINT onboarding_aviso_motivo_ck, "
        f"ADD CONSTRAINT onboarding_aviso_aviso_ck CHECK (aviso IN ('rejeitado', 'pedir_info', {sem_motivo})), "
        f"ADD CONSTRAINT onboarding_aviso_motivo_ck CHECK (aviso IN ({sem_motivo}) OR {COM_MOTIVO})"
    )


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
    _regras(f"{SEM_MOTIVO}, {NOVO}")
    _trocar(TRANSICOES, LINHA, LINHA_NOVA)
    op.execute(f"GRANT SELECT ({HORAS_DO_OTP}) ON {OTP} TO kamba_batch")


def downgrade() -> None:
    op.execute(f"REVOKE SELECT ({HORAS_DO_OTP}) ON {OTP} FROM kamba_batch")
    _trocar(TRANSICOES, LINHA_NOVA, LINHA)
    # Com a RLS `FORCE` o dono da tabela tambem nao ve linhas: sem isto o `DELETE` apagava zero, e a regra nao entrava.
    op.execute(f"ALTER TABLE {AVISOS} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"DELETE FROM {AVISOS} WHERE aviso IN ({NOVO})")
    op.execute(f"ALTER TABLE {AVISOS} FORCE ROW LEVEL SECURITY")
    _regras(SEM_MOTIVO)
