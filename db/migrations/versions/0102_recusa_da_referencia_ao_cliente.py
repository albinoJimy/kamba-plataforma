"""Recusa da referencia ao cliente: subscricoes do AGR e emissao do pay (KAM-343).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que esta revisao escreve

**Duas linhas em `platform.evt_subscricoes`**, as do `registry/vendedor.yaml` que o
KAM-343 acrescenta. E a forma da `0052` e da `0095`: as linhas so as escreve o dono
das tabelas.

* `payment.reference_failed` v1 (criterio 12, decisao A do fundador de 2026-12-13):
  o servico de pagamentos publica-o quando recusa a referencia de vez (sem conta,
  tecto), ainda na janela do pedido, e o AGR avisa o cliente. `exige_ordem` `true`:
  e `payment.*` (a restricao `evt_subscricoes_payment_exige_ordem` da `0005`).
* `order.cancelled` v1 (decisao M1): o AGR avisa o cliente so nos motivos do dono
  (`dono_recusa`, `ttl`); os outros consomem-se sem mensagem. `exige_ordem` `false`.

**A emissao pelo papel do servico.** O `evt_emitir` e `SECURITY INVOKER`: o
`kamba_pay_encomendas` (KAM-288, revisao `0097`) passa a precisar do que o
`kamba_batch` recebeu na `0058` para emitir — `INSERT` no *outbox*, `SELECT, INSERT`
no contador e `UPDATE (seq)` nele, e `EXECUTE` na funcao. Nenhuma leitura do
*outbox*: a RLS do tenant continua a valer, e o papel so emite no tenant do contexto.

## O `downgrade`

Apaga as duas linhas **e so estas**, pela chave primaria `(consumer, tipo)`, e
revoga o que o `upgrade` concedeu. O `upgrade` nao usa `ON CONFLICT`, pela razao da
`0052`.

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
LINHAS = (
    ("agr_vendedor", "order.cancelled", "1", "transacao", "false"),
    ("agr_vendedor", "payment.reference_failed", "1", "transacao", "true"),
)

#: A assinatura do `evt_emitir` (revisao `0004`).
EVT_EMITIR = (
    "platform.evt_emitir(text, smallint, uuid, text, text, jsonb, text, text[], uuid, "
    "uuid, text, text, timestamptz)"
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
    op.execute("GRANT INSERT ON platform.events_outbox TO kamba_pay_encomendas")
    op.execute("GRANT SELECT, INSERT ON platform.evt_agregado_seq TO kamba_pay_encomendas")
    op.execute("GRANT UPDATE (seq) ON platform.evt_agregado_seq TO kamba_pay_encomendas")
    op.execute(f"GRANT EXECUTE ON FUNCTION {EVT_EMITIR} TO kamba_pay_encomendas")


def downgrade() -> None:
    op.execute(f"REVOKE EXECUTE ON FUNCTION {EVT_EMITIR} FROM kamba_pay_encomendas")
    op.execute("REVOKE UPDATE (seq) ON platform.evt_agregado_seq FROM kamba_pay_encomendas")
    op.execute("REVOKE SELECT, INSERT ON platform.evt_agregado_seq FROM kamba_pay_encomendas")
    op.execute("REVOKE INSERT ON platform.events_outbox FROM kamba_pay_encomendas")
    for consumer, tipo, _versao_max, _finalidade, _exige_ordem in LINHAS:
        op.execute(
            f"""
            DELETE FROM platform.evt_subscricoes
             WHERE consumer = '{consumer}' AND tipo = '{tipo}'
            """
        )
