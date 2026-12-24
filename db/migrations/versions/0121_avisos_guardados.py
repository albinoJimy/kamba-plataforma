"""Avisos que ainda nao chegaram a quem os devia receber (KAM-475).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## A tabela

`platform.held_notices`: uma linha por aviso que **nao saiu**. Um aviso que sai a
primeira nao tem linha. A chave e a da marca de consumo com o destinatario,
`(tenant_id, consumer, event_id, destinatario)`: um evento repetido nao guarda dois
avisos, e um evento que avisa o cliente e o dono guarda um de cada.

O `destinatario` e `cliente` ou `dono`. **So o `cliente` tem quem o escreva hoje**; o
`dono` entra com o KAM-434, sem outra tabela. O contacto e a conversa sao obrigatorios
no `cliente` e podem faltar no `dono`, que pode ainda nao ter o telefone verificado.

```text
guardado    a conversa estava com um colega, com o dono ou em pausa; sai na volta
enviado     saiu numa volta
calado      ja nao era verdade, ou um aviso mais novo disse o mesmo; o `motivo` diz qual
por_avisar  nao pode sair (a janela de 24 h fechou, o envio foi recusado): avisa a loja
```

**O envelope nao se copia**: esta no `events_log`, e e de la que se le. Aqui so
ha identificadores, e nenhum texto do cliente.

As `supressoes` contam as vezes em que o aviso chegou a ser escrito e o guarda do
envio o calou: cada envio seguinte leva outra chave, porque a primeira ja foi gasta.

## Privilegios

O `kamba_app` le, insere e muda por coluna, sob a RLS. O `kamba_batch` so apaga, no
encerramento da conta, e le o `tenant_id` para o fazer.

## O `downgrade`

**Recusa** se ha avisos por dar: largar a tabela era perde-los em silencio.
"""

from __future__ import annotations

from alembic import op

import rls

revision = "0121"
down_revision = "0120"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao conhece a tabela.
fase = "expand"

TABELA = "platform.held_notices"

INSERT_DA_APP = (
    "tenant_id", "consumer", "event_id", "destinatario", "tipo", "order_id", "contact_id", "conversation_id",
    "estado", "motivo", "supressoes",
)
UPDATE_DA_APP = ("estado", "motivo", "supressoes", "nota_at", "mudado_at")

#: `(consumer, tipo, versao_max, finalidade, exige_ordem)`, na forma da `0052`: as subscricoes
#: novas do `registry/`.
LINHAS = (
    ("agr_vendedor", "conversation.mode_changed", "3", "transacao", "false"),
    ("agr_vendedor", "conversation.notice_held", "1", "transacao", "false"),
    ("agr_servicos", "conversation.mode_changed", "3", "transacao", "false"),
    ("agr_servicos", "conversation.notice_held", "1", "transacao", "false"),
)


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE {TABELA} (
          tenant_id        uuid NOT NULL
                           CONSTRAINT held_notices_tenant_fk REFERENCES platform.tenants (id),
          consumer         text NOT NULL,
          event_id         uuid NOT NULL,
          destinatario     text NOT NULL
                           CONSTRAINT held_notices_destinatario_ck
                           CHECK (destinatario IN ('cliente', 'dono')),
          tipo             text NOT NULL,
          order_id         uuid,
          contact_id       uuid,
          conversation_id  uuid,
          estado           text NOT NULL DEFAULT 'guardado'
                           CONSTRAINT held_notices_estado_ck
                           CHECK (estado IN ('guardado', 'enviado', 'calado', 'por_avisar')),
          motivo           text NOT NULL
                           CONSTRAINT held_notices_motivo_ck CHECK (motivo IN (
                             'modo_humano', 'modo_dono', 'modo_pausada', 'passagem_a_espera', 'calado_no_envio',
                             'conversa_voltou', 'substituido', 'ja_nao_e_verdade', 'tratado_pelo_colega',
                             'sem_arquivo', 'janela_fechada', 'nao_saiu'
                           )),
          supressoes       integer NOT NULL DEFAULT 0
                           CONSTRAINT held_notices_supressoes_ck CHECK (supressoes >= 0),
          nota_at          timestamptz,
          criado_at        timestamptz NOT NULL DEFAULT now(),
          mudado_at        timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT held_notices_pkey PRIMARY KEY (tenant_id, consumer, event_id, destinatario),
          CONSTRAINT held_notices_cliente_ck CHECK (
            destinatario <> 'cliente' OR (contact_id IS NOT NULL AND conversation_id IS NOT NULL)
          ),
          CONSTRAINT held_notices_contact_fk FOREIGN KEY (tenant_id, contact_id)
            REFERENCES platform.contacts (tenant_id, contact_id),
          CONSTRAINT held_notices_conversation_fk FOREIGN KEY (tenant_id, conversation_id)
            REFERENCES platform.conversations (tenant_id, id)
        )
        """
    )
    op.execute(
        f"CREATE INDEX held_notices_guardados_idx ON {TABELA} (tenant_id, conversation_id) WHERE estado = 'guardado'"
    )
    op.execute(
        f"CREATE INDEX held_notices_por_dar_idx ON {TABELA} (tenant_id, order_id) "
        "WHERE estado IN ('guardado', 'por_avisar')"
    )
    op.execute(
        f"COMMENT ON TABLE {TABELA} IS "
        "'Os avisos que nao sairam (KAM-475): os que esperam pela volta da conversa ou do destinatario, e "
        "o que lhes aconteceu depois. O envelope le-se no events_log. Sem texto e sem telefone.'"
    )
    op.execute(
        f"COMMENT ON COLUMN {TABELA}.nota_at IS "
        "'Quando o colega que atende recebeu a nota privada com este aviso. Nula com o dono ou em pausa.'"
    )
    rls.enable_tenant_rls("held_notices")
    op.execute(f"REVOKE ALL ON {TABELA} FROM PUBLIC")
    op.execute(
        f"GRANT SELECT, INSERT ({', '.join(INSERT_DA_APP)}), "
        f"UPDATE ({', '.join(UPDATE_DA_APP)}) ON {TABELA} TO kamba_app"
    )
    op.execute(f"GRANT SELECT (tenant_id), DELETE ON {TABELA} TO kamba_batch")
    for consumer, tipo, versao_max, finalidade, exige_ordem in LINHAS:
        op.execute(
            f"""
            INSERT INTO platform.evt_subscricoes
                   (consumer, tipo, versao_max, finalidade, exige_ordem, activo)
            VALUES ('{consumer}', '{tipo}', {versao_max}, '{finalidade}', {exige_ordem}, true)
            """
        )


def downgrade() -> None:
    """Desce, e **recusa** se ha avisos por dar."""
    # Com o `FORCE`, o dono ve zero linhas e a guarda passava sempre (KAM-050).
    op.execute(f"ALTER TABLE {TABELA} NO FORCE ROW LEVEL SECURITY")
    linhas = op.get_bind().exec_driver_sql(
        f"SELECT count(*) FROM {TABELA} WHERE estado = 'guardado'"
    ).scalar_one()
    op.execute(f"ALTER TABLE {TABELA} FORCE ROW LEVEL SECURITY")
    if linhas:
        raise RuntimeError(
            f"downgrade da {revision} recusado: ha {linhas} aviso(s) por dar. "
            "Espere que saiam, ou avise quem falta antes de descer."
        )
    op.execute(
        "DELETE FROM platform.evt_subscricoes WHERE consumer IN ('agr_vendedor', 'agr_servicos') "
        "AND tipo IN ('conversation.mode_changed', 'conversation.notice_held')"
    )
    rls.disable_tenant_rls("held_notices")
    op.execute(f"DROP TABLE {TABELA}")
