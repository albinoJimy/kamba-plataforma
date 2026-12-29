"""Quem paga a referencia antiga paga a encomenda (KAM-555).

O cliente muda de meio de pagamento (KAM-400): a cobranca que havia passa a `cancelada` e nasce outra. Se a referencia
antiga ainda se conseguir pagar, o dinheiro entra na conta da loja e a maquina de estados nao tinha para onde o levar:
ficava o facto no ledger, e a encomenda por pagar. Entra a aresta `cancelada -> paga`, pelo `pagamento_confirmado` com
decisao aceite, na forma da `expirada -> paga`. A autenticacao continua a ser a do `CHECK`
`confirmar_exige_autenticacao`, e a confirmacao manual continua a so valer em `pendente_confirmacao`.

O `payment_charges_activa_uq` conta so os estados activos: a antiga `paga` e a nova por pagar convivem, ate o `pay`
anular a nova com o `order.paid`.

Com a encomenda ja paga por outra cobranca, a entrega deixa de prender a que ficou por pagar: a `0134` nao a deixava
expirar, nem depois de entregue, e uma parte que a loja ja tivesse recebido por ela nunca se devolvia.

Muda so o corpo de tres funcoes. O `downgrade` repoe o da `0032`, e as cobrancas que ja passaram por aqui ficam `paga`:
desfaze-las era apagar dinheiro que entrou. O `rebuild_charge_state` delas deixa de as saber explicar.
"""

from __future__ import annotations

from alembic import op

revision = "0196"
down_revision = "0195"
branch_labels = None
depends_on = None
# So alarga: a versao anterior do `pay` nunca escreve esta aresta.
fase = "expand"

NEXT_STATE = "platform.next_state(text, text, text)"
EM_CONVERSA = "platform.cobranca_manual_em_conversa(uuid)"
PRENDER = "platform.order_deliveries_prender_cobranca()"

EXPIRADA = "WHEN p_estado = 'expirada' AND p_tipo_evento = 'pagamento_confirmado'"
EXPIRADA_OU_ANULADA = "WHEN p_estado IN ('expirada', 'cancelada') AND p_tipo_evento = 'pagamento_confirmado'"

A_ENTREGA = "WHERE c.id = p_charge_id AND platform.entrega_em_curso(c.tenant_id, c.order_id)"
A_ENTREGA_POR_PAGAR = """WHERE c.id = p_charge_id AND platform.entrega_em_curso(c.tenant_id, c.order_id)
               AND NOT EXISTS (SELECT 1 FROM platform.payment_charges x
                                WHERE x.tenant_id = c.tenant_id AND x.order_id = c.order_id AND x.estado = 'paga')"""
A_ESCRITA = "IF platform.entrega_em_curso(NEW.tenant_id, NEW.order_id) THEN"
A_ESCRITA_POR_PAGAR = """IF platform.entrega_em_curso(NEW.tenant_id, NEW.order_id)
               AND NOT EXISTS (SELECT 1 FROM platform.payment_charges x
                                WHERE x.tenant_id = NEW.tenant_id AND x.order_id = NEW.order_id AND x.estado = 'paga') THEN"""


def _trocar(funcao: str, antes: str, depois: str) -> None:
    """A da `0195`: troca um trecho no corpo que a base tem, e falha se nao o encontrar uma so vez."""
    op.execute(
        f"""
        DO $troca$
        DECLARE
          v_corpo text := pg_get_functiondef('{funcao}'::regprocedure);
          v_antes text := $a${antes}$a$;
        BEGIN
          IF (length(v_corpo) - length(replace(v_corpo, v_antes, ''))) <> length(v_antes) THEN
            RAISE EXCEPTION 'a funcao {funcao} nao tem um, e um so, trecho para trocar';
          END IF;
          EXECUTE replace(v_corpo, v_antes, $d${depois}$d$);
        END $troca$
        """
    )


def upgrade() -> None:
    _trocar(NEXT_STATE, EXPIRADA, EXPIRADA_OU_ANULADA)
    _trocar(EM_CONVERSA, A_ENTREGA, A_ENTREGA_POR_PAGAR)
    _trocar(PRENDER, A_ESCRITA, A_ESCRITA_POR_PAGAR)


def downgrade() -> None:
    _trocar(PRENDER, A_ESCRITA_POR_PAGAR, A_ESCRITA)
    _trocar(EM_CONVERSA, A_ENTREGA_POR_PAGAR, A_ENTREGA)
    _trocar(NEXT_STATE, EXPIRADA_OU_ANULADA, EXPIRADA)
