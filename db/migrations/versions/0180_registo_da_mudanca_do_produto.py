"""Mudar o nome ou a categoria de um produto deixa linha no registo de auditoria (KAM-454).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a mensagem que o
`alembic history` imprime.

O preco e o stock ja tinham accao; o nome e a categoria nao, e mudavam sem rasto. Entra a
`product.update` no dominio do `audit_log.action`. Quem a escreve e o COM, na transaccao da mudanca.

## O `downgrade`

**Recusa** se ha linhas com ela, pela regra das revisoes que ja alargaram esta lista: o registo e
append-only, e ninguem as pode apagar.
"""

from __future__ import annotations

from alembic import op

revision = "0180"
down_revision = "0177"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao escreve a accao.
fase = "expand"

AUDIT_LOG = "platform.audit_log"
RESTRICAO_DA_ACCAO = "audit_log_action"

#: O dominio da accao da `0166` (trinta e tres), e o de agora, com a nova no fim. Por extenso,
#: porque o *gate* 3b le a revisao sem a correr (a licao da `0006`).
LITERAIS_DE_ACCAO_0166 = (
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
    "'order.contact_number_view', "
    "'order.address_view', "
    "'reservation.release', "
    "'reservation.extend', "
    "'order.correct', "
    "'customer.record_view', "
    "'order.owner_decide'"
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
    "'order.contact_number_view', "
    "'order.address_view', "
    "'reservation.release', "
    "'reservation.extend', "
    "'order.correct', "
    "'customer.record_view', "
    "'order.owner_decide', "
    "'product.update'"
)


def upgrade() -> None:
    _trocar_a_accao(LITERAIS_DE_ACCAO)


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


def _contar(tabela: str, condicao: str) -> int:
    # Com o `FORCE`, o dono das tabelas ve zero linhas, e a guarda passava sempre (KAM-050).
    op.execute(f"ALTER TABLE {tabela} NO FORCE ROW LEVEL SECURITY")
    quantas = op.get_bind().exec_driver_sql(f"SELECT count(*) FROM {tabela} WHERE {condicao}").scalar_one()
    op.execute(f"ALTER TABLE {tabela} FORCE ROW LEVEL SECURITY")
    return int(quantas)


def downgrade() -> None:
    """Desce, e **recusa** se ha linhas que so esta revisao aceita."""
    auditadas = _contar(AUDIT_LOG, "action = 'product.update'")
    if auditadas:
        raise RuntimeError(
            f"downgrade da {revision} recusado: ha {auditadas} linha(s) de auditoria da mudanca de um "
            "produto. O audit_log e append-only: exporte-as e decida antes de descer."
        )
    _trocar_a_accao(LITERAIS_DE_ACCAO_0166)
