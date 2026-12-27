"""A loja gere as vendas no painel: prolongar uma reserva e corrigir uma encomenda (KAM-411).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

Nada muda enquanto a `COM_PAINEL_DE_GESTAO` estiver desligada:

* `orders_mirror.prolongada_ate`: ate quando a loja deu mais tempo para pagar. O prazo da cobranca nao
  se muda, que e do *ledger*; enquanto este durar, a `cobranca_manual_em_conversa` diz ao servico de
  pagamentos que nao a expire. So vale numa encomenda por pagar;
* a `order_corrections`: o que a loja quer mudar numa encomenda. Antes do pagamento e uma **versao
  nova**, que so vale quando o cliente a aceita, e entao nasce outra encomenda (as linhas e o total de
  uma encomenda nao se alteram). Depois do pagamento e so um **reembolso parcial**;
* o motivo `correccao_da_loja` nos casos de reembolso, e as versoes dos dois eventos que o dizem:
  `order.refund_requested` 3 ao servico de pagamentos e `order.exception` 5 ao `agr_vendedor`. Ninguem
  as emite com a flag desligada, e por isso so sobe a versao, como na `0133`;
* quatro accoes do `audit_log`.

## O `downgrade`

**Recusa** se ha correccoes, encomendas prolongadas ou linhas de auditoria destas accoes.
"""

from __future__ import annotations

import rls
from alembic import op

revision = "0159"
down_revision = "0158"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao le nada disto.
fase = "expand"

CORRECCOES = "platform.order_corrections"
ENCOMENDAS = "platform.orders_mirror"
AUDIT_LOG = "platform.audit_log"
RESTRICAO_DA_ACCAO = "audit_log_action"

EM_CONVERSA = "platform.cobranca_manual_em_conversa(uuid)"
ABRIR_CASO = "platform.abrir_caso_de_reembolso(uuid, uuid, text, bigint, text, uuid)"

INSERT_DA_CORRECCAO = (
    "tenant_id", "order_id", "tipo", "motivo", "estado", "linhas", "entrega_modo", "entrega_zona_id",
    "entrega_zona_nome", "entrega_minor", "levantamento_ponto_id", "levantamento_ponto_nome", "total_minor",
    "valor_minor", "currency", "pedido_evento_id", "actor_kind", "actor_id",
)
UPDATE_DA_CORRECCAO = ("estado", "resolvida_at", "nova_order_id")

#: O dominio da accao da `0122` (vinte e oito), e o de agora, com as quatro novas no fim. Por
#: extenso, porque o *gate* 3b le a revisao sem a correr (a licao da `0006`).
LITERAIS_DE_ACCAO_0122 = (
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
    "'order.address_view'"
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
    "'customer.record_view'"
)
ACCOES_NOVAS = "('reservation.release', 'reservation.extend', 'order.correct', 'customer.record_view')"

LOJA_PARADA = "OR platform.confirmacoes_suspensas(NULL)"
OU_PROLONGADA = """
              OR EXISTS (
            SELECT 1 FROM platform.payment_charges c
              JOIN platform.orders_mirror o ON o.tenant_id = c.tenant_id AND o.id = c.order_id
             WHERE c.id = p_charge_id AND o.estado = 'aguarda_pagamento' AND o.prolongada_ate > now())"""

ULTIMO_MOTIVO = "'entrega_falhada') THEN"
E_A_CORRECCAO = "'entrega_falhada', 'correccao_da_loja') THEN"

#: A linha do AGR como fica, que o `test_subscricoes_0052` confronta com o registo dele.
LINHAS = (("agr_vendedor", "order.exception", "5", "transacao", "false"),)

#: `(consumer, tipo, versao de antes, versao de agora)`. O `com_reembolsos` semeia-o o
#: `db/subscricoes.py`: num ambiente sem a linha dele, nada muda aqui.
VERSOES = (("agr_vendedor", "order.exception", 4, 5), ("com_reembolsos", "order.refund_requested", 1, 3))


def upgrade() -> None:
    _trocar_a_accao(LITERAIS_DE_ACCAO)
    op.execute(f"ALTER TABLE {ENCOMENDAS} ADD COLUMN prolongada_ate timestamptz")
    op.execute(
        f"COMMENT ON COLUMN {ENCOMENDAS}.prolongada_ate IS "
        "'Ate quando a loja deu mais tempo para pagar (KAM-411). Nulo, vale o prazo da cobranca. So conta "
        "com a encomenda por pagar.'"
    )
    op.execute(f"GRANT UPDATE (prolongada_ate) ON {ENCOMENDAS} TO kamba_app")
    op.execute(
        f"""
        CREATE TABLE {CORRECCOES} (
          id                      uuid NOT NULL DEFAULT gen_random_uuid()
                                  CONSTRAINT order_corrections_pkey PRIMARY KEY,
          tenant_id               uuid NOT NULL
                                  CONSTRAINT order_corrections_tenant_fk REFERENCES platform.tenants (id),
          order_id                uuid NOT NULL,
          tipo                    text NOT NULL
                                  CONSTRAINT order_corrections_tipo_ck
                                  CHECK (tipo IN ('versao_nova', 'reembolso_parcial')),
          motivo                  text NOT NULL
                                  CONSTRAINT order_corrections_motivo_ck
                                  CHECK (motivo IN ('pedido_do_cliente', 'erro_no_pedido', 'sem_stock', 'outro')),
          estado                  text NOT NULL
                                  CONSTRAINT order_corrections_estado_ck
                                  CHECK (estado IN ('proposta', 'aceite', 'recusada', 'retirada', 'pedida')),
          linhas                  jsonb,
          entrega_modo            text
                                  CONSTRAINT order_corrections_modo_ck
                                  CHECK (entrega_modo IN ('levantamento', 'entrega')),
          entrega_zona_id         uuid,
          entrega_zona_nome       text,
          entrega_minor           bigint
                                  CONSTRAINT order_corrections_entrega_ck CHECK (entrega_minor >= 0),
          levantamento_ponto_id   uuid,
          levantamento_ponto_nome text,
          total_minor             bigint
                                  CONSTRAINT order_corrections_total_ck CHECK (total_minor >= 0),
          valor_minor             bigint
                                  CONSTRAINT order_corrections_valor_ck CHECK (valor_minor > 0),
          currency                text NOT NULL
                                  CONSTRAINT order_corrections_currency_ck CHECK (currency IN ('AOA')),
          pedido_evento_id        uuid,
          nova_order_id           uuid,
          actor_kind              text NOT NULL
                                  CONSTRAINT order_corrections_actor_ck CHECK (actor_kind IN ('dono', 'ops')),
          actor_id                text NOT NULL
                                  CONSTRAINT order_corrections_actor_id_ck CHECK (actor_id <> ''),
          criado_at               timestamptz NOT NULL DEFAULT now(),
          resolvida_at            timestamptz,
          -- Uma versao nova diz a encomenda inteira; um reembolso, so o valor e o pedido que o abriu.
          CONSTRAINT order_corrections_forma_ck CHECK (
            CASE tipo
              WHEN 'versao_nova' THEN
                estado <> 'pedida' AND coalesce(jsonb_array_length(linhas) > 0, false)
                AND num_nonnulls(entrega_modo, entrega_minor, total_minor) = 3
                AND num_nonnulls(valor_minor, pedido_evento_id) = 0
              ELSE
                estado = 'pedida' AND num_nonnulls(valor_minor, pedido_evento_id) = 2
                AND num_nonnulls(linhas, entrega_modo, entrega_zona_id, entrega_zona_nome, entrega_minor,
                                 levantamento_ponto_id, levantamento_ponto_nome, total_minor) = 0
            END),
          CONSTRAINT order_corrections_resolvida_ck
            CHECK ((estado IN ('proposta', 'pedida')) = (resolvida_at IS NULL)),
          CONSTRAINT order_corrections_nova_ck
            CHECK ((estado = 'aceite') = (nova_order_id IS NOT NULL)),
          CONSTRAINT order_corrections_order_fk FOREIGN KEY (tenant_id, order_id)
            REFERENCES {ENCOMENDAS} (tenant_id, id),
          CONSTRAINT order_corrections_nova_order_fk FOREIGN KEY (tenant_id, nova_order_id)
            REFERENCES {ENCOMENDAS} (tenant_id, id)
        )
        """
    )
    op.execute(
        f"CREATE UNIQUE INDEX order_corrections_aberta_uq ON {CORRECCOES} (tenant_id, order_id) "
        "WHERE estado = 'proposta'"
    )
    op.execute(f"CREATE INDEX order_corrections_order_idx ON {CORRECCOES} (tenant_id, order_id, criado_at)")
    op.execute(
        f"CREATE INDEX order_corrections_nova_idx ON {CORRECCOES} (tenant_id, nova_order_id) "
        "WHERE nova_order_id IS NOT NULL"
    )
    op.execute(
        f"COMMENT ON TABLE {CORRECCOES} IS "
        "'O que a loja quer mudar numa encomenda (KAM-411). Antes do pagamento, uma versao nova que o "
        "cliente aceita, e entao nasce outra encomenda; depois, so um reembolso parcial. A plataforma nao "
        "move dinheiro (ADR-004).'"
    )
    op.execute(
        f"COMMENT ON COLUMN {CORRECCOES}.linhas IS "
        "'As linhas da versao nova, na forma do lines_snapshot. As que ja estavam na encomenda guardam o "
        "preco dela.'"
    )
    rls.enable_tenant_rls("order_corrections")
    op.execute(f"REVOKE ALL ON {CORRECCOES} FROM PUBLIC")
    op.execute(
        f"GRANT SELECT, INSERT ({', '.join(INSERT_DA_CORRECCAO)}), "
        f"UPDATE ({', '.join(UPDATE_DA_CORRECCAO)}) ON {CORRECCOES} TO kamba_app"
    )
    op.execute(f"GRANT SELECT ON {CORRECCOES} TO kamba_batch")
    _trocar(EM_CONVERSA, LOJA_PARADA, f"{LOJA_PARADA}{OU_PROLONGADA}")
    _trocar(ABRIR_CASO, ULTIMO_MOTIVO, E_A_CORRECCAO)
    for consumer, tipo, _, agora in VERSOES:
        _versao(consumer, tipo, agora)


def _versao(consumer: str, tipo: str, versao: int) -> None:
    op.execute(
        f"UPDATE platform.evt_subscricoes SET versao_max = {versao} "
        f"WHERE consumer = '{consumer}' AND tipo = '{tipo}'"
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


def _trocar(funcao: str, antes: str, depois: str) -> None:
    """A da `0141`: troca uma linha no corpo que a base tem, e falha se nao a encontrar uma so vez."""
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


def _contar(tabela: str, condicao: str) -> int:
    # Com o `FORCE`, o dono das tabelas ve zero linhas, e o `downgrade` apagava em silencio (KAM-050).
    op.execute(f"ALTER TABLE {tabela} NO FORCE ROW LEVEL SECURITY")
    quantas = op.get_bind().exec_driver_sql(f"SELECT count(*) FROM {tabela} WHERE {condicao}").scalar_one()
    op.execute(f"ALTER TABLE {tabela} FORCE ROW LEVEL SECURITY")
    return int(quantas)


def downgrade() -> None:
    """Desce, e **recusa** se ha o que so esta revisao explica."""
    correccoes = _contar(CORRECCOES, "true")
    prolongadas = _contar(ENCOMENDAS, "prolongada_ate IS NOT NULL")
    auditadas = _contar(AUDIT_LOG, f"action IN {ACCOES_NOVAS}")
    if correccoes or prolongadas or auditadas:
        raise RuntimeError(
            f"downgrade da {revision} recusado: ha {correccoes} correccao(oes) de encomendas, {prolongadas} "
            f"encomenda(s) prolongadas e {auditadas} linha(s) de auditoria destas accoes. O audit_log e "
            "append-only: exporte-as e decida antes de descer."
        )
    for consumer, tipo, antes, _ in VERSOES:
        _versao(consumer, tipo, antes)
    _trocar(ABRIR_CASO, E_A_CORRECCAO, ULTIMO_MOTIVO)
    _trocar(EM_CONVERSA, f"{LOJA_PARADA}{OU_PROLONGADA}", LOJA_PARADA)
    rls.disable_tenant_rls("order_corrections")
    op.execute(f"DROP TABLE {CORRECCOES}")
    op.execute(f"ALTER TABLE {ENCOMENDAS} DROP COLUMN prolongada_ate")
    _trocar_a_accao(LITERAIS_DE_ACCAO_0122)
