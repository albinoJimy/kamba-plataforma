"""Falha tecnica da referencia: o AGR recebe o payment.reference_failed v3 (KAM-343).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que esta revisao escreve

**Uma linha de `platform.evt_subscricoes` muda**: a do `agr_vendedor` para o
`payment.reference_failed`, que a `0103` escreveu com `versao_max` 1, passa a 3. E o
`registry/vendedor.yaml` a dizer `versao: 3`.

A decisao «avaria técnica A» do fundador (2026-12-14): quando a emissao da referencia
falha por avaria — o adaptador de pagamento em baixo, ou um erro que nao e recusa — e
o `order.created` vai para a DLQ, o servico de pagamentos publica tambem o
`payment.reference_failed`, com o motivo `falha_tecnica`, e o cliente recebe o mesmo
aviso. O motivo novo nao cabe no `enum` da `v1` (alargar um dominio e quebrante, e o
gate 7 recusa-o no mesmo numero de versao): vai na `v3`, e o `pay` passa a emitir so a
`v3`. Sem esta linha, o publicador nao entregava ao AGR nenhum aviso do `pay`.

Nenhum privilegio novo: a restritiva `pay_encomendas_so_a_recusa` da `0103` prende o
papel ao tipo, e nao a versao.

## O `downgrade`

Repoe o `versao_max` 1 **so** nesta linha, pela chave primaria `(consumer, tipo)`. Um
`payment.reference_failed` v3 por entregar fica sem subscricao, e e isso que a versao
anterior do `pay` tambem nao emite.

## Numero

`0104`, sobre a `0103` do mesmo ticket. Provisorio ate a integracao.
"""

from __future__ import annotations

from alembic import op

revision = "0104"
down_revision = "0103"
branch_labels = None
depends_on = None
# A versao anterior continua a funcionar: o AGR passa a aceitar ate a v3, e a v1 e a
# v2 continuam abaixo do maximo.
fase = "expand"

#: `(consumer, tipo, versao_max, finalidade, exige_ordem)`, na forma da `0052`: a linha
#: como fica depois do `upgrade`. A `finalidade` e o `exige_ordem` sao os da `0103`.
LINHAS = (("agr_vendedor", "payment.reference_failed", "3", "transacao", "true"),)

#: O `versao_max` que a `0103` escreveu, e que o `downgrade` repoe.
ANTES = "1"


def upgrade() -> None:
    for consumer, tipo, versao_max, _finalidade, _exige_ordem in LINHAS:
        op.execute(
            f"""
            UPDATE platform.evt_subscricoes
               SET versao_max = {versao_max}
             WHERE consumer = '{consumer}' AND tipo = '{tipo}'
            """
        )


def downgrade() -> None:
    for consumer, tipo, _versao_max, _finalidade, _exige_ordem in LINHAS:
        op.execute(
            f"""
            UPDATE platform.evt_subscricoes
               SET versao_max = {ANTES}
             WHERE consumer = '{consumer}' AND tipo = '{tipo}'
            """
        )
