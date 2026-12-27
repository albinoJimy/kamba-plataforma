"""A loja aprova a encomenda antes de o cliente a pagar: o prazo, o instante e a auditoria (KAM-432).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a mensagem que o
`alembic history` imprime.

A `confirmacao_dono` existe desde a `0030`. Faltava o que a decisao pede a volta dela:

* `orders_mirror.confirmacao_dono_ate`: ate quando a loja responde. Grava-se com a encomenda, porque
  quem varre os prazos e o `kamba_batch`, que nao le as definicoes da loja. **Nula numa pendente quer
  dizer os quinze minutos de sempre**, que e o caso de tudo o que nasce com a flag desligada;
* `orders_mirror.confirmacao_dono_at`: quando a loja aceitou. E dela que se conta o prazo para pagar,
  e nao da criacao: uma encomenda aceite ao fim de dez horas tinha o prazo quase gasto;
* a accao `order.owner_decide` do `audit_log`: quem aceitou ou recusou.

A subscricao do `order.owner_confirmed` pelo `pay` nao esta aqui: as do `pay` semeia-as o
`db/subscricoes.py`, como as outras seis dele.

## O `downgrade`

**Recusa** se ha encomendas com prazo ou com aceitacao, ou linhas de auditoria desta accao: sem as
colunas, uma aceite sem cobranca voltava a contar da criacao e cancelava-se na volta seguinte.
"""

from __future__ import annotations

from alembic import op

revision = "0166"
down_revision = "0163"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao conhece as colunas nem escreve a accao.
fase = "expand"

ENCOMENDAS = "platform.orders_mirror"
AUDIT_LOG = "platform.audit_log"
RESTRICAO_DA_ACCAO = "audit_log_action"

#: O dominio da accao da `0159` (trinta e duas), e o de agora, com a nova no fim. Por extenso,
#: porque o *gate* 3b le a revisao sem a correr (a licao da `0006`).
LITERAIS_DE_ACCAO_0159 = (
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
    "'customer.record_view'"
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
    "'order.owner_decide'"
)


def upgrade() -> None:
    _trocar_a_accao(LITERAIS_DE_ACCAO)
    op.execute(
        f"""
        ALTER TABLE {ENCOMENDAS}
          ADD COLUMN confirmacao_dono_ate timestamptz,
          ADD COLUMN confirmacao_dono_at timestamptz,
          ADD CONSTRAINT orders_mirror_confirmacao_ate_ck
            CHECK (confirmacao_dono_ate IS NULL OR confirmacao_dono <> 'nao_aplicavel'),
          ADD CONSTRAINT orders_mirror_confirmacao_at_ck
            CHECK (confirmacao_dono_at IS NULL OR confirmacao_dono = 'confirmada')
        """
    )
    op.execute(
        f"COMMENT ON COLUMN {ENCOMENDAS}.confirmacao_dono_ate IS "
        "'Ate quando a loja aceita ou recusa a encomenda (KAM-432). Copia da definicao da loja no momento "
        "da compra. Nula numa pendente, valem os quinze minutos do KAM-280.'"
    )
    op.execute(
        f"COMMENT ON COLUMN {ENCOMENDAS}.confirmacao_dono_at IS "
        "'Quando a loja aceitou a encomenda (KAM-432). O prazo para pagar conta-se daqui.'"
    )
    op.execute(f"GRANT UPDATE (confirmacao_dono_at) ON {ENCOMENDAS} TO kamba_app")
    # O servico de pagamentos conta o prazo daqui, e le as colunas da encomenda uma a uma (0100, 0118).
    op.execute(f"GRANT SELECT (confirmacao_dono_at) ON {ENCOMENDAS} TO kamba_pay_encomendas")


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
    """Desce, e **recusa** se ha o que so esta revisao explica."""
    encomendas = _contar(ENCOMENDAS, "confirmacao_dono_ate IS NOT NULL OR confirmacao_dono_at IS NOT NULL")
    auditadas = _contar(AUDIT_LOG, "action = 'order.owner_decide'")
    if encomendas or auditadas:
        raise RuntimeError(
            f"downgrade da {revision} recusado: ha {encomendas} encomenda(s) com o prazo ou a resposta da "
            f"loja, e {auditadas} linha(s) de auditoria desta accao. O audit_log e append-only: exporte-as "
            "e decida antes de descer."
        )
    op.execute(
        f"""
        ALTER TABLE {ENCOMENDAS}
          DROP CONSTRAINT orders_mirror_confirmacao_at_ck,
          DROP CONSTRAINT orders_mirror_confirmacao_ate_ck,
          DROP COLUMN confirmacao_dono_at,
          DROP COLUMN confirmacao_dono_ate
        """
    )
    _trocar_a_accao(LITERAIS_DE_ACCAO_0159)
