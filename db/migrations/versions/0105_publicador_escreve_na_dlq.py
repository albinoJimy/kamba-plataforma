"""Publicador escreve na DLQ: INSERT em events_dlq para o kamba_batch (KAM-372).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que esta revisao escreve

**Um privilegio**: `INSERT` de tabela na `platform.events_dlq` para o `kamba_batch`,
o papel do publicador do outbox (`KAMBA_PUBLICADOR_DB_URL`). Ao fim do
`TECTO_DE_TENTATIVAS` (`packages/core-ts/src/eventos/publicador.ts`), um envelope
que o `lerEnvelope` recusa sai do outbox para a DLQ, numa instrucao so (o
`SQL_OUTBOX_PARA_DLQ`). O `kamba_batch` ja tinha `SELECT` e `DELETE` na DLQ (opera-a, `0005`)
e `DELETE` no outbox; faltava-lhe escrever a entrada.

Medido em `staging` a 2026-12-18: 28 `conversation.mode_changed` com o `produtor`
vazio, 71 403 tentativas na leitura do KAM-369, sem saida.

## Ordem de deploy

Esta revisao antes do publicador novo. Ao contrario, o `SAVEPOINT` do `ciclo()` segura
o lote: o `permission denied` volta ao savepoint, e as linhas mortas recuam como antes. A decisao do fundador foi a DLQ ao fim de N.

## O `downgrade`

Revoga o `INSERT`. As entradas que o publicador la escreveu ficam: sao o registo
do que aconteceu, e quem as fecha continua a ser a operacao.

## Numero

`0105`, sobre a `0104`. Provisorio ate a integracao.
"""

from __future__ import annotations

from alembic import op

revision = "0105"
down_revision = "0104"
branch_labels = None
depends_on = None
# A versao anterior do publicador nao escreve na DLQ, e um privilegio a mais nao a parte.
fase = "expand"


def upgrade() -> None:
    op.execute("GRANT INSERT ON platform.events_dlq TO kamba_batch")


def downgrade() -> None:
    op.execute("REVOKE INSERT ON platform.events_dlq FROM kamba_batch")
