"""Moradas de entrega: a tabela delivery_addresses (KAM-395).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que fica aqui

Para onde vai uma encomenda, como em Angola se diz: o bairro, a referencia escrita e o
pin. A zona, que decide a taxa, e da `delivery_zones`; a provincia e o municipio vem dela.

```text
por usar    sem `order_id`; uma por contacto e loja, e a mensagem seguinte junta-se a ela
usada       com `order_id`, posto na transaccao que cria a encomenda
```

O texto e o pin podem chegar em mensagens seguidas, e por dois processos (o COM e o CHR):
e a linha por usar, unica, que os junta na mesma morada.

## Cifrada, e com a chave do contacto

Os tres campos sao cifras do `kamba_identity` com a DEK do contacto (`contact_deks`), como
o telefone: apagar o contacto destroi a chave, e estas cifras deixam de se ler. O `kamba_app` **nao le as
cifras**; ve so o que ja ha (`tem_bairro`, `tem_referencia`, `tem_pin`), para saber o que
falta perguntar.

## O prazo

`expira_at`. A que nunca deu encomenda dura pouco, e a usada fica o tempo de resolver a
entrega; os dois prazos sao *proposta* e vivem no COM. Apaga-as o *job* da retencao.

## O pedido de localizacao

`agent_replies.pede_localizacao`: a resposta sai com o botao «Enviar localizacao» do WhatsApp.
Nunca com botoes, lista, *template* ou imagem, e com o texto ate ao tecto da Meta para esse
corpo. O `kamba_app` insere-a com o resto do conteudo, e nao a muda.

## A leitura do dono

O `audit_log` ganha `order.address_view`: o dono viu a morada de uma encomenda, em claro.
Escreve-a o `kamba_identity` na transaccao da decifra, com o `order_id` e nunca a morada.
O `order.contact_view` nao a descrevia: esse e o telefone, mascarado.

## O `downgrade`

Larga a coluna (uma resposta por entregar sai como texto) e a tabela, e as moradas
perdem-se. **Recusa** se alguma ainda serve uma encomenda por entregar, porque a loja ficava
sem saber onde a levar, e se ha linhas de `order.address_view`, que o dominio anterior nao
aceita. Desliga-se antes a `COM_MORADA_DE_ENTREGA`.
"""

from __future__ import annotations

from alembic import op

import rls

revision = "0122"
down_revision = "0121"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao conhece a tabela.
fase = "expand"

TABELA = "platform.delivery_addresses"
RESPOSTAS = "platform.agent_replies"
ENCOMENDAS = "platform.orders_mirror"

AUDIT_LOG = "platform.audit_log"
RESTRICAO_DA_ACCAO = "audit_log_action"

#: O dominio da accao da `0121` (vinte e sete), e o de agora, com a nova no fim. Por extenso,
#: porque o *gate* 3b le a revisao sem a correr (a licao da `0006`).
LITERAIS_DE_ACCAO_0121 = (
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
    "'order.address_view'"
)

LEITURA_DA_APP = (
    "address_id", "tenant_id", "contact_id", "zona_id", "tem_bairro", "tem_referencia", "tem_pin",
    "order_id", "criado_at", "mexido_at", "expira_at",
)
INSERT_DA_IDENTIDADE = (
    "tenant_id", "contact_id", "zona_id", "bairro_enc", "referencia_enc", "pin_enc", "dek_id", "expira_at",
)
UPDATE_DA_IDENTIDADE = (
    "contact_id", "zona_id", "bairro_enc", "referencia_enc", "pin_enc", "dek_id", "mexido_at", "expira_at",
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
    op.execute(
        f"""
        CREATE TABLE {TABELA} (
          address_id      uuid CONSTRAINT delivery_addresses_pkey PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id       uuid NOT NULL
                          CONSTRAINT delivery_addresses_tenant_fk REFERENCES platform.tenants (id),
          contact_id      uuid NOT NULL,
          zona_id         uuid NOT NULL,
          bairro_enc      bytea,
          referencia_enc  bytea,
          pin_enc         bytea,
          dek_id          uuid,
          tem_bairro      boolean NOT NULL GENERATED ALWAYS AS (bairro_enc IS NOT NULL) STORED,
          tem_referencia  boolean NOT NULL GENERATED ALWAYS AS (referencia_enc IS NOT NULL) STORED,
          tem_pin         boolean NOT NULL GENERATED ALWAYS AS (pin_enc IS NOT NULL) STORED,
          order_id        uuid,
          criado_at       timestamptz NOT NULL DEFAULT now(),
          mexido_at       timestamptz NOT NULL DEFAULT now(),
          expira_at       timestamptz NOT NULL,
          CONSTRAINT delivery_addresses_cifra_ck
            CHECK ((dek_id IS NULL) = (num_nonnulls(bairro_enc, referencia_enc, pin_enc) = 0)),
          CONSTRAINT delivery_addresses_completa_ck
            CHECK (order_id IS NULL OR num_nonnulls(referencia_enc, pin_enc) > 0),
          CONSTRAINT delivery_addresses_contact_fk FOREIGN KEY (tenant_id, contact_id)
            REFERENCES platform.contacts (tenant_id, contact_id),
          CONSTRAINT delivery_addresses_dek_fk FOREIGN KEY (tenant_id, dek_id)
            REFERENCES platform.contact_deks (tenant_id, dek_id),
          CONSTRAINT delivery_addresses_zona_fk FOREIGN KEY (tenant_id, zona_id)
            REFERENCES platform.delivery_zones (tenant_id, id),
          CONSTRAINT delivery_addresses_order_fk FOREIGN KEY (tenant_id, order_id)
            REFERENCES platform.orders_mirror (tenant_id, id)
        )
        """
    )
    op.execute(
        f"CREATE UNIQUE INDEX delivery_addresses_por_usar_uq ON {TABELA} (tenant_id, contact_id) "
        "WHERE order_id IS NULL"
    )
    op.execute(f"CREATE UNIQUE INDEX delivery_addresses_order_uq ON {TABELA} (tenant_id, order_id)")
    op.execute(f"CREATE INDEX delivery_addresses_expira_idx ON {TABELA} (expira_at)")
    op.execute(
        f"COMMENT ON TABLE {TABELA} IS "
        "'Para onde vai a encomenda (KAM-395): bairro, referencia e pin, cifrados com a DEK do contacto. "
        "Uma por usar por contacto; a usada leva o order_id. Apaga-a a retencao.'"
    )
    rls.enable_tenant_rls("delivery_addresses")
    op.execute(f"REVOKE ALL ON {TABELA} FROM PUBLIC")
    op.execute(
        f"GRANT SELECT ({', '.join(LEITURA_DA_APP)}), UPDATE (order_id, expira_at) ON {TABELA} TO kamba_app"
    )
    op.execute(
        f"GRANT SELECT, INSERT ({', '.join(INSERT_DA_IDENTIDADE)}), "
        f"UPDATE ({', '.join(UPDATE_DA_IDENTIDADE)}), DELETE ON {TABELA} TO kamba_identity"
    )
    op.execute(f"GRANT SELECT (tenant_id, expira_at), DELETE ON {TABELA} TO kamba_batch")


    op.execute(
        f"""
        ALTER TABLE {RESPOSTAS}
          ADD COLUMN pede_localizacao boolean NOT NULL DEFAULT false,
          ADD CONSTRAINT agent_replies_localizacao_ck
              CHECK (NOT pede_localizacao
                     OR (jsonb_array_length(botoes) = 0 AND lista IS NULL
                         AND template_nome IS NULL AND media_ref IS NULL
                         AND char_length(texto) <= 1024))
        """
    )
    op.execute(
        f"COMMENT ON COLUMN {RESPOSTAS}.pede_localizacao IS "
        "'Se a resposta sai com o botao da localizacao do WhatsApp (KAM-395). So com texto.'"
    )
    op.execute(f"GRANT INSERT (pede_localizacao) ON {RESPOSTAS} TO kamba_app")


def downgrade() -> None:
    # Com o `FORCE`, o dono ve zero linhas e a guarda passava sempre (KAM-050).
    for tabela in (TABELA, ENCOMENDAS, AUDIT_LOG):
        op.execute(f"ALTER TABLE {tabela} NO FORCE ROW LEVEL SECURITY")
    linhas = (
        op.get_bind()
        .exec_driver_sql(
            f"SELECT count(*) FROM {TABELA} a "
            f"JOIN {ENCOMENDAS} o ON o.tenant_id = a.tenant_id AND o.id = a.order_id "
            "WHERE o.estado NOT IN ('entregue', 'cancelada', 'expirada')"
        )
        .scalar_one()
    )
    vistas = (
        op.get_bind()
        .exec_driver_sql(f"SELECT count(*) FROM {AUDIT_LOG} WHERE action = 'order.address_view'")
        .scalar_one()
    )
    for tabela in (TABELA, ENCOMENDAS, AUDIT_LOG):
        op.execute(f"ALTER TABLE {tabela} FORCE ROW LEVEL SECURITY")
    if linhas:
        raise RuntimeError(
            f"downgrade recusado: ha {linhas} encomendas por entregar com morada, "
            "e a loja ficava sem saber onde as levar"
        )
    if vistas:
        raise RuntimeError(
            f"downgrade recusado: ha {vistas} linhas de audit_log com order.address_view, e o "
            "audit_log e append-only: exporte a cadeia e decida o que lhes fazer antes de descer"
        )
    _trocar_a_accao(LITERAIS_DE_ACCAO_0121)
    op.execute(f"REVOKE INSERT (pede_localizacao) ON {RESPOSTAS} FROM kamba_app")
    op.execute(
        f"ALTER TABLE {RESPOSTAS} DROP CONSTRAINT agent_replies_localizacao_ck, "
        "DROP COLUMN pede_localizacao"
    )
    rls.disable_tenant_rls("delivery_addresses")
    op.execute(f"DROP TABLE {TABELA}")
