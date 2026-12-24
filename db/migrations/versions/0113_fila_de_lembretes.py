"""Fila de lembretes: a tabela reminders e a validade de uma resposta (KAM-438).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## A tabela

Uma linha por coisa a lembrar. O `tipo` diz o que e (`marcacao`, ou `carrinho`
do KAM-393) e a `referencia_id` qual e: **uma linha por par**, e por isso um
lembrete por marcacao e um por carrinho. Reagendar muda a linha, e nao cria
outra. O `carrinho` entra ja no dominio para o KAM-393 nao pedir outra revisao;
nenhum codigo o escreve ainda.

A `referencia_id` **nao tem FK**: aponta para tabelas de dois esquemas, conforme
o `tipo`. Quem trata cada tipo tranca e rele a linha apontada antes de enviar, e
uma referencia que ja nao exista da `saltado`, e nunca uma mensagem.

## Os tres instantes

```text
enviar_at      a hora marcada; nao muda com um adiamento, e e contra ela que se conta o atraso
proxima_at     quando a volta seguinte olha para a linha; um adiamento avanca-a
validade_ate   a partir daqui nao sai: na marcacao, a hora dela
```

## Os quatro estados

`pendente` e o unico que a volta le. `emitido` e a resposta escrita na
`agent_replies` **na mesma transaccao**, com a `chave` dela: a entrega e do
consumidor `outbound`, e o que a Meta respondeu le-se na `outbound_messages`
pela mesma chave. `saltado` nao sai, e o `motivo` diz porque; `cancelado` e a
marcacao que deixou de existir. Um `pendente` tambem pode ter `motivo`: e a
razao do ultimo adiamento.

## A validade de uma resposta

A `agent_replies.validade_ate` e o que impede um lembrete de sair **depois** da
hora quando quem esteve parado foi o consumidor e nao o *job*. Nula em todas as
respostas de um turno, que nao caducam.

## Privilegios

O `kamba_app` le, insere e muda por coluna, sob a RLS. O `kamba_batch` le o que a
volta precisa para saber que linhas venceram em todos os *tenants*, e apaga no
encerramento. Ninguem mais.

## O `downgrade`

Larga a tabela e a coluna. Os lembretes por enviar perdem-se, e nao ha mais nada
a perder: as mensagens que sairam estao na `outbound_messages`.
"""

from __future__ import annotations

from alembic import op

import rls

revision = "0113"
down_revision = "0112"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao conhece a tabela nem a coluna.
fase = "expand"

TABELA = "platform.reminders"
RESPOSTAS = "platform.agent_replies"

INSERT_DA_APP = (
    "tenant_id", "contact_id", "tipo", "referencia_id", "enviar_at", "proxima_at", "validade_ate",
)
UPDATE_DA_APP = (
    "enviar_at", "proxima_at", "validade_ate", "estado", "motivo", "chave", "tratado_at", "atualizado_at",
)
#: O que a volta le como `kamba_batch`: quem venceu, e de que *tenant*.
SELECT_DO_LOTE = ("reminder_id", "tenant_id", "tipo", "referencia_id", "estado", "proxima_at")


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE {TABELA} (
          reminder_id    uuid CONSTRAINT reminders_pkey PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id      uuid NOT NULL
                         CONSTRAINT reminders_tenant_fk REFERENCES platform.tenants (id),
          contact_id     uuid NOT NULL,
          tipo           text NOT NULL
                         CONSTRAINT reminders_tipo_ck CHECK (tipo IN ('marcacao', 'carrinho')),
          referencia_id  uuid NOT NULL,
          enviar_at      timestamptz NOT NULL,
          proxima_at     timestamptz NOT NULL,
          validade_ate   timestamptz NOT NULL,
          estado         text NOT NULL DEFAULT 'pendente'
                         CONSTRAINT reminders_estado_ck
                         CHECK (estado IN ('pendente', 'emitido', 'saltado', 'cancelado')),
          motivo         text
                         CONSTRAINT reminders_motivo_ck CHECK (motivo ~ '^[A-Z][A-Z_]{{2,39}}$'),
          chave          text
                         CONSTRAINT reminders_chave_ck CHECK (char_length(chave) BETWEEN 1 AND 300),
          criado_at      timestamptz NOT NULL DEFAULT now(),
          atualizado_at  timestamptz NOT NULL DEFAULT now(),
          tratado_at     timestamptz,
          CONSTRAINT reminders_referencia_uq UNIQUE (tenant_id, tipo, referencia_id),
          CONSTRAINT reminders_validade_ck CHECK (enviar_at < validade_ate),
          -- Um emitido diz que resposta e; um saltado diz porque nao saiu.
          CONSTRAINT reminders_emitido_ck CHECK ((estado = 'emitido') = (chave IS NOT NULL)),
          CONSTRAINT reminders_saltado_ck CHECK (estado <> 'saltado' OR motivo IS NOT NULL),
          CONSTRAINT reminders_tratado_ck CHECK ((estado = 'pendente') = (tratado_at IS NULL)),
          CONSTRAINT reminders_contact_fk FOREIGN KEY (tenant_id, contact_id)
            REFERENCES platform.contacts (tenant_id, contact_id)
        )
        """
    )
    op.execute(f"CREATE INDEX reminders_vencidos_idx ON {TABELA} (proxima_at) WHERE estado = 'pendente'")
    op.execute(
        f"COMMENT ON TABLE {TABELA} IS "
        "'A fila de lembretes (KAM-438): uma linha por marcacao (ou carrinho, KAM-393) a lembrar. "
        "Le-a um job a cada cinco minutos; o emitido fica escrito na transaccao da agent_replies. "
        "Sem texto e sem telefone.'"
    )
    op.execute(
        f"COMMENT ON COLUMN {TABELA}.motivo IS "
        "'Porque nao saiu (saltado) ou porque foi adiado (pendente): um codigo do modulo dos lembretes.'"
    )
    rls.enable_tenant_rls("reminders")
    op.execute(f"REVOKE ALL ON {TABELA} FROM PUBLIC")
    op.execute(
        f"GRANT SELECT, INSERT ({', '.join(INSERT_DA_APP)}), "
        f"UPDATE ({', '.join(UPDATE_DA_APP)}) ON {TABELA} TO kamba_app"
    )
    op.execute(f"GRANT SELECT ({', '.join(SELECT_DO_LOTE)}), DELETE ON {TABELA} TO kamba_batch")

    op.execute(f"ALTER TABLE {RESPOSTAS} ADD COLUMN validade_ate timestamptz")
    op.execute(
        f"COMMENT ON COLUMN {RESPOSTAS}.validade_ate IS "
        "'A partir daqui a resposta ja nao se envia (KAM-438). Nula nas de um turno, que nao caducam.'"
    )
    op.execute(f"GRANT INSERT (validade_ate), UPDATE (validade_ate) ON {RESPOSTAS} TO kamba_app")


def downgrade() -> None:
    op.execute(f"REVOKE INSERT (validade_ate), UPDATE (validade_ate) ON {RESPOSTAS} FROM kamba_app")
    op.execute(f"ALTER TABLE {RESPOSTAS} DROP COLUMN validade_ate")
    rls.disable_tenant_rls("reminders")
    op.execute(f"DROP TABLE {TABELA}")
