"""Subscricoes do agr_vendedor a referencia e ao order.paid: revisao de dados (KAM-284).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que esta revisao escreve

**Duas linhas em `platform.evt_subscricoes`**, as duas do
`registry/vendedor.yaml` que o KAM-284 acrescenta. E a forma da `0052`
(KAM-194), da `0067` (KAM-200) e da `0081` (KAM-215): as linhas so as escreve o
dono das tabelas. Sem elas, o publicador nunca poe os dois eventos nas filas
`evt.agr_vendedor.p<n>`, e o cliente nao recebe nem a referencia nem o aviso de
paga.

* `payment.reference_issued` v1: e a forma **7A** do KAM-277 (decisao do
  fundador de 2026-12-01). O evento **acorda** o AGR, e os numeros leem-se no
  COM (`/internal/order-payment-reference`), e nao do *payload*. A versao e a
  `1`, que e a que a `payment_outbox_map` da `0035` publica. `exige_ordem`
  `true`: o tipo e `payment.*` (a restricao
  `evt_subscricoes_payment_exige_ordem` da `0005`);
* `order.paid` v1: o aviso de «paga» sai daqui, e nao do `payment.confirmed`,
  que desde a `0051` tambem sai num pagamento em duplicado. O `order.paid` sai
  uma so vez por encomenda (o `transition` do COM, `VERSAO_PAID` 1).
  `exige_ordem` `false`: nao e `payment.*`, e o efeito nao transita estado
  nenhum do consumidor.

As duas com `finalidade` `transacao`, a das outras subscricoes do AGR e a com
que os dois produtores publicam (`FINALIDADES_ENCOMENDA` do COM; o exemplo do
contrato do `payment.reference_issued`).

**Em `prod` nao dispara**, e foi essa a condicao com que o fundador a aceitou:
nada la emite o `payment.reference_issued` (o servico de pagamentos e do
KAM-278, em `staging`). O `order.paid` emite-se onde o COM transitar uma
encomenda para `paga`.

**Nenhuma concessao nova.** O consumidor do AGR corre com as ligacoes que ja
existem, e a leitura da cobranca faz-se no COM como `kamba_app`, que ja tem
`SELECT` na `orders_mirror`, na `payment_charges` (`0029`) e na
`payment_accounts` (`0027`).

## O `downgrade`

Apaga as duas linhas **e so estas**, pela chave primaria `(consumer, tipo)`.
**O `upgrade` nao usa `ON CONFLICT`**, pela razao da `0052`: uma linha ja
presente com a mesma chave e uma subscricao que esta revisao nao criou, e o
`downgrade` apaga-la-ia.

## Numero

`0095` e provisorio, sobre a `0094` do KAM-279: renumera-se na integracao.
"""

from __future__ import annotations

from alembic import op

revision = "0095"
down_revision = "0094"
branch_labels = None
depends_on = None

#: `(consumer, tipo, versao_max, finalidade, exige_ordem)`, na forma da `0052`.
LINHAS = (
    ("agr_vendedor", "payment.reference_issued", "1", "transacao", "true"),
    ("agr_vendedor", "order.paid", "1", "transacao", "false"),
)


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
    for consumer, tipo, _versao_max, _finalidade, _exige_ordem in LINHAS:
        op.execute(
            f"""
            DELETE FROM platform.evt_subscricoes
             WHERE consumer = '{consumer}' AND tipo = '{tipo}'
            """
        )
