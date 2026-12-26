"""O AGR volta a perguntar pela encomenda que ficou sem resposta (KAM-440).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que muda

So uma subscricao: o `agr_vendedor` passa a receber o `conversation.order_uncertain`, que ele proprio
emite quando o COM nao respondeu ao «Confirmar» do cliente. Nenhuma tabela e nenhuma coluna: a pergunta ao
COM le a `orders_mirror` e a `order_intents` que ja existem.

## Ordem

Entra antes de se ligar a `KAMBA_ENCOMENDA_INCERTA` no AGR: sem a linha, o evento publica-se e ninguem o
recebe, e o cliente fica a espera da resposta que lhe foi prometida.

## O `downgrade`

Tira a linha. Pede a flag desligada, pela mesma razao.
"""

from __future__ import annotations

from alembic import op

revision = "0152"
down_revision = "0151"
branch_labels = None
depends_on = None
# So acrescenta uma linha: a versao anterior do AGR nao a le.
fase = "expand"

#: O que o AGR passa a receber, na forma da `0052`.
LINHAS = (("agr_vendedor", "conversation.order_uncertain", "1", "transacao", "false"),)


def upgrade() -> None:
    for consumer, tipo, versao_max, finalidade, exige_ordem in LINHAS:
        op.execute(
            "INSERT INTO platform.evt_subscricoes (consumer, tipo, versao_max, finalidade, exige_ordem, activo) "
            f"VALUES ('{consumer}', '{tipo}', {versao_max}, '{finalidade}', {exige_ordem}, true)"
        )


def downgrade() -> None:
    for consumer, tipo, *_ in LINHAS:
        op.execute(f"DELETE FROM platform.evt_subscricoes WHERE consumer = '{consumer}' AND tipo = '{tipo}'")
