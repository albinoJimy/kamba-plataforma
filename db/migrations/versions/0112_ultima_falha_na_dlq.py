"""A ultima falha na DLQ: ultima_falha e ultima_falha_classe em events_dlq (KAM-456).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## As duas colunas

`tentativas_esgotadas` diz que se desistiu, e nao porque. A `ultima_falha` guarda o
codigo da falha da ultima tentativa, da lista fechada `CODIGOS_DA_FALHA`
(`kamba_core/eventos/falha.py`), e a `ultima_falha_classe` o nome da classe do erro
quando o codigo e `desconhecido`. Anulaveis: os outros motivos ja dizem a causa, os
consumidores em TypeScript nao as escrevem, e as entradas antigas ficam sem elas.

**Uma mensagem de excepcao, um telefone ou uma referencia nao cabem em nenhuma**: a
primeira so aceita a lista, e a segunda so o nome de uma classe. Um codigo novo pede
migracao, como em qualquer lista fechada do dicionario.

Os privilegios nao mudam. O `INSERT` do `kamba_app` e o `SELECT` do `kamba_batch` sao
de tabela e apanham as colunas; o `kamba_app` continua a ler so as tres da `0005`.

## Ordem de deploy

Esta revisao antes do `agr` e do `idx` novos, que escrevem as colunas.

## O `downgrade`

Larga as colunas. Perde-se o codigo e nao a entrada, e **o codigo novo do `agr` e do
`idx` deixa de conseguir abrir entradas**: voltar atras pede a aplicacao antiga.
"""

from __future__ import annotations

from alembic import op

revision = "0112"
down_revision = "0111"
branch_labels = None
depends_on = None
# A versao anterior da aplicacao nao conhece as colunas, que sao anulaveis.
fase = "expand"


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE platform.events_dlq
          ADD COLUMN ultima_falha text
            CONSTRAINT events_dlq_ultima_falha_ck
            CHECK (ultima_falha IN (
              'sem_conversa', 'sem_contacto', 'sem_marcacao', 'referencia_recusada',
              'precondicao_por_cumprir', 'envelope_em_falta', 'base_indisponivel',
              'base_recusou', 'servico_indisponivel', 'servico_recusou', 'desconhecido')),
          ADD COLUMN ultima_falha_classe text,
          ADD CONSTRAINT events_dlq_ultima_falha_classe_ck
            CHECK (ultima_falha_classe IS NULL
                   OR (ultima_falha IS NOT DISTINCT FROM 'desconhecido'
                       AND ultima_falha_classe ~ '^[A-Za-z_][A-Za-z0-9_]{0,63}$'))
        """
    )
    op.execute(
        """
        COMMENT ON COLUMN platform.events_dlq.ultima_falha IS
          'O codigo da ultima falha de uma entrada tentativas_esgotadas (KAM-456), da lista fechada do dicionario §3.33. Nulo nas outras entradas e nas anteriores a 0112.'
        """
    )
    op.execute(
        """
        COMMENT ON COLUMN platform.events_dlq.ultima_falha_classe IS
          'O nome da classe do erro, so com ultima_falha = desconhecido (KAM-456). Nunca a mensagem de uma excepcao.'
        """
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE platform.events_dlq "
        "DROP COLUMN ultima_falha_classe, DROP COLUMN ultima_falha"
    )
