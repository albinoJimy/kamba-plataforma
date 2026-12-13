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

**E so este tipo.** O `evt_emitir` aceita qualquer `p_tipo`, e sem mais nada o papel
podia escrever um `payment.confirmed` sem passar pela porta do *ledger* (achado da
revisao adversarial). A restritiva `pay_encomendas_so_a_recusa`, na forma da
`pay_encomendas_sem_ciclos` da `0097`, prende-o ao `payment.reference_failed` do
agregado `order` no *outbox*, e ao agregado `order` no contador.

## O `downgrade`

Apaga as duas linhas **e so estas**, pela chave primaria `(consumer, tipo)`, e
revoga o que o `upgrade` concedeu. O `upgrade` nao usa `ON CONFLICT`, pela razao da
`0052`.

## Numero

Escrita como `0102`, sobre a `0101`, e renumerada na integracao para `0103`, sobre a
`0102` do KAM-339.
"""

from __future__ import annotations

from alembic import op

revision = "0103"
down_revision = "0102"
branch_labels = None
depends_on = None
# A versao anterior continua a funcionar: so concede, acrescenta linhas de subscricao e
# uma restritiva para um papel que antes nao escrevia no outbox.
fase = "expand"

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
    op.execute(
        "CREATE POLICY pay_encomendas_so_a_recusa ON platform.events_outbox "
        "AS RESTRICTIVE FOR ALL TO kamba_pay_encomendas "
        "USING (tipo = 'payment.reference_failed' AND agregado_tipo = 'order') "
        "WITH CHECK (tipo = 'payment.reference_failed' AND agregado_tipo = 'order')"
    )
    op.execute(
        "CREATE POLICY pay_encomendas_so_a_recusa ON platform.evt_agregado_seq "
        "AS RESTRICTIVE FOR ALL TO kamba_pay_encomendas "
        "USING (agregado_tipo = 'order') WITH CHECK (agregado_tipo = 'order')"
    )


def downgrade() -> None:
    op.execute("DROP POLICY pay_encomendas_so_a_recusa ON platform.evt_agregado_seq")
    op.execute("DROP POLICY pay_encomendas_so_a_recusa ON platform.events_outbox")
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
