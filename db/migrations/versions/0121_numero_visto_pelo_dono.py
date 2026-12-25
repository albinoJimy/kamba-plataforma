"""Numero de contacto visto por inteiro pelo dono: order.contact_number_view (KAM-394).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

O dono ve o contacto de uma encomenda mascarado (`order.contact_view`, revisao `0082`). Por
decisao do fundador de 2026-12-24 pode pedir, na encomenda, o numero inteiro que o cliente
deixou, e fica registado quem o viu e quando. E outra accao, porque com a mesma ninguem
distinguia no registo quem viu a mascara de quem viu o numero.

Escreve-a o `kamba_identity`, na transaccao da decifra, pelo `audit_append` que ja tem. **O
numero nao entra na linha**, nem resumido.

## O `downgrade`

Recusa se ja houver linhas desta accao: o `audit_log` e append-only, e o dominio anterior nao
as aceita.
"""

from __future__ import annotations

from alembic import op

revision = "0121"
down_revision = "0120"
branch_labels = None
depends_on = None
# So alarga um dominio: a versao anterior da aplicacao nao escreve a accao nova.
fase = "expand"

AUDIT_LOG = "platform.audit_log"
RESTRICAO_DA_ACCAO = "audit_log_action"

#: O dominio da accao da `0111` (vinte e seis), e o de agora, com a nova no fim. Por extenso,
#: porque o *gate* 3b le a revisao sem a correr (a licao da `0006`).
LITERAIS_DE_ACCAO_0111 = (
    "'price.update', 'stock.adjust', 'payment.manual_confirm', "
    "'access.conversation', 'batch.run', 'breakglass.open', 'audit.read', "
    "'privacy.dsar_recusado', 'privacy.dsar_rectificado', "
    "'retention.hold_aplicado', 'retention.hold_levantado', "
    "'order.refund_record', "
    "'review.acesso', 'review.recusa', "
    "'llm.orcamento_zerado', 'llm.orcamento_reposto', "
    "'trust.tecto', "
    "'secret.rotate', 'secret.revoke', "
    "'order.contact_view', "
    "'privacy.telefones_exportados', "
    "'breakglass.close', "
    "'breakglass.action', "
    "'settings.update', "
    "'refund.decide', "
    "'bank_entry.settle'"
)
LITERAIS_DE_ACCAO = (
    "'price.update', 'stock.adjust', 'payment.manual_confirm', "
    "'access.conversation', 'batch.run', 'breakglass.open', 'audit.read', "
    "'privacy.dsar_recusado', 'privacy.dsar_rectificado', "
    "'retention.hold_aplicado', 'retention.hold_levantado', "
    "'order.refund_record', "
    "'review.acesso', 'review.recusa', "
    "'llm.orcamento_zerado', 'llm.orcamento_reposto', "
    "'trust.tecto', "
    "'secret.rotate', 'secret.revoke', "
    "'order.contact_view', "
    "'privacy.telefones_exportados', "
    "'breakglass.close', "
    "'breakglass.action', "
    "'settings.update', "
    "'refund.decide', "
    "'bank_entry.settle', "
    "'order.contact_number_view'"
)


def _trocar_a_accao(literais: str) -> None:
    """Troca o dominio da accao com o `FORCE` desligado, que senao a validacao nao via as linhas."""
    op.execute(f"ALTER TABLE {AUDIT_LOG} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {AUDIT_LOG} DROP CONSTRAINT {RESTRICAO_DA_ACCAO}")
    op.execute(
        f"""
        ALTER TABLE {AUDIT_LOG}
          ADD CONSTRAINT {RESTRICAO_DA_ACCAO}
          CHECK (action IN ({literais}))
        """
    )
    op.execute(f"ALTER TABLE {AUDIT_LOG} FORCE ROW LEVEL SECURITY")


def upgrade() -> None:
    _trocar_a_accao(LITERAIS_DE_ACCAO)


def downgrade() -> None:
    """Desce, e **recusa** se ha linhas de `order.contact_number_view`."""
    # Com o `FORCE`, o dono ve zero linhas e a guarda passava sempre (KAM-050).
    op.execute(f"ALTER TABLE {AUDIT_LOG} NO FORCE ROW LEVEL SECURITY")
    linhas = op.get_bind().exec_driver_sql(
        f"SELECT count(*) FROM {AUDIT_LOG} WHERE action = 'order.contact_number_view'"
    ).scalar_one()
    op.execute(f"ALTER TABLE {AUDIT_LOG} FORCE ROW LEVEL SECURITY")
    if linhas:
        raise RuntimeError(
            f"downgrade da {revision} recusado: ha {linhas} linha(s) de order.contact_number_view no "
            "audit_log, que so esta revisao explica. Exporte-as e decida antes de descer."
        )
    _trocar_a_accao(LITERAIS_DE_ACCAO_0111)
