"""Subscricao do agr_vendedor ao order.cancelled: revisao de dados (KAM-343).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que esta revisao escreve

**Uma linha em `platform.evt_subscricoes`**, a do `registry/vendedor.yaml` que o
KAM-343 acrescenta (criterio 12). E a forma da `0052` e da `0095`: as linhas so as
escreve o dono das tabelas. Sem ela, o publicador nunca poe o `order.cancelled` na
fila do AGR, e o cliente cuja referencia nao pode ser gerada (o servico de pagamentos
recusou: sem conta, tecto) fica sem resposta quando o COM cancela a encomenda por
prazo (`sem_referencia`, KAM-289).

* `order.cancelled` v1, a versao que o COM publica (`VERSAO_CANCELLED`).
  `exige_ordem` `false`: nao e `payment.*`, e o efeito nao transita estado nenhum
  do consumidor. `finalidade` `transacao`, a das outras subscricoes do AGR.

O AGR so fala com o cliente no motivo `sem_referencia` (`MOTIVOS_AO_CLIENTE` do
`eventos/handlers.py`); os outros motivos consomem-se sem mensagem.

**Nenhuma concessao nova.** O consumidor do AGR corre com as ligacoes que ja existem.

## O `downgrade`

Apaga a linha **e so esta**, pela chave primaria `(consumer, tipo)`. O `upgrade` nao
usa `ON CONFLICT`, pela razao da `0052`.

## Numero

`0102` e provisorio, sobre a `0101`: renumera-se na integracao.
"""

from __future__ import annotations

from alembic import op

revision = "0102"
down_revision = "0101"
branch_labels = None
depends_on = None

#: `(consumer, tipo, versao_max, finalidade, exige_ordem)`, na forma da `0052`.
LINHAS = (("agr_vendedor", "order.cancelled", "1", "transacao", "false"),)


def upgrade() -> None:
    for consumer, tipo, versao_max, finalidade, exige_ordem in LINHAS:
        op.execute(
            f"""
            INSERT INTO platform.evt_subscricoes
                   (consumer, tipo, versao_max, finalidade, exige_ordem, activo)
            VALUES ('{consumer}', '{tipo}', {versao_max}, '{finalidade}', {exige_ordem}, true)
            """
        )


def downgrade() -> None:
    for consumer, tipo, *_ in LINHAS:
        op.execute(
            f"DELETE FROM platform.evt_subscricoes WHERE consumer = '{consumer}' AND tipo = '{tipo}'"
        )
