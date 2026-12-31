"""KAM-445: a preparacao e a saida da encomenda na leitura do estado da venda.

A `platform.estado_da_venda` (`0124`) dava por «pagamento confirmado» tudo o que vinha entre o pagamento e a
entrega: a `order_preparations` (`0120`) e a `order_deliveries` (`0134`) ainda nao existiam. Passa a le-las, e os
vinte estados do documento da ANALISE-56 ficam com um valor cada um:

    a preparacao comecou, e o cliente ainda nao tem nada a fazer     preparacao_da_encomenda (S16)
    vai a caminho, falhou a entrega, ou espera que a levantem        expedicao_ou_levantamento (S17)

**A mesma regra para quem paga no fim.** Em numerario a encomenda prepara-se e sai por pagar: le-se onde ela esta, e
nao «a espera do pagamento». Entregue por pagar, o que falta e o dinheiro, e volta a ler-se assim.

**O que o cliente disse vale mais.** Com uma declaracao por confirmar le-se a verificacao, esteja a encomenda onde
estiver: e o que espera por alguem.

Uma encomenda pronta para entregar em casa continua em preparacao ate sair. Uma paga e entregue cuja linha da
encomenda ficou em `paga` (o segundo passo da `0134` falhou) le-se concluida.

Nenhum dos dois nomes se guarda na coluna: so a encomenda os diz, como o `pagamento_confirmado`. O `CHECK` da
`conversations.estado_da_venda` nao muda, e quem le tambem nao.

`downgrade`: volta a leitura da `0124`. Nada se perde, porque nada disto se guarda.
"""

from __future__ import annotations

from alembic import op

revision = "0217"
down_revision = "0216"
branch_labels = None
depends_on = None
# So muda o que a funcao responde. O codigo anterior compara-a com `atendimento_humano` e com listas de passos
# anteriores a encomenda, e nenhuma delas tem os dois nomes novos.
fase = "expand"

INICIO = """
        CREATE OR REPLACE FUNCTION platform.estado_da_venda(p_conversation_id uuid)
        RETURNS text
        LANGUAGE sql STABLE SECURITY INVOKER
        SET search_path = pg_catalog, platform AS $func$
          SELECT CASE
            WHEN c.mode IN ('dono', 'humano') OR EXISTS (
              SELECT 1 FROM platform.handoffs h
               WHERE h.tenant_id = c.tenant_id AND h.conversation_id = c.id
                 AND h.status = 'waiting')
              THEN 'atendimento_humano'
            -- O cliente disse que pagou, e a loja ainda nao confirmou. A declaracao muda a
            -- cobranca, e a encomenda fica como estava.
            WHEN o.estado = 'aguarda_pagamento' AND EXISTS (
              SELECT 1 FROM platform.payment_charges p
               WHERE p.tenant_id = o.tenant_id AND p.order_id = o.id
                 AND p.estado = 'pendente_confirmacao')
              THEN 'pagamento_em_verificacao'
"""

#: O que a revisao acrescenta. Por pagar, so conta quem escolheu numerario: quem mudou de meio depois de se comecar
#: a preparar volta a ter de pagar primeiro (a mesma regra do `A_PREPARAR` do COM).
NOVO = """
            WHEN o.estado IN ('em_entrega', 'entrega_falhada') THEN 'expedicao_ou_levantamento'
            WHEN o.estado = 'paga' AND e.estado = 'entregue' THEN 'venda_concluida'
            WHEN (o.estado = 'paga' OR (o.estado = 'aguarda_pagamento'
                    AND o.meio_pagamento IN ('numerario_loja', 'numerario_entrega')))
                 AND e.estado IS DISTINCT FROM 'entregue' AND r.order_id IS NOT NULL
              THEN CASE WHEN e.order_id IS NOT NULL OR (r.estado = 'pronta' AND o.entrega_modo = 'levantamento')
                        THEN 'expedicao_ou_levantamento' ELSE 'preparacao_da_encomenda' END
"""

RESTO = """
            ELSE CASE o.estado
              WHEN 'criada' THEN 'confirmacao_da_encomenda'
              WHEN 'aguarda_pagamento' THEN 'pagamento_pendente'
              WHEN 'pendente_confirmacao' THEN 'pagamento_em_verificacao'
              WHEN 'paga' THEN 'pagamento_confirmado'
              WHEN 'em_entrega' THEN 'pagamento_confirmado'
              WHEN 'entrega_falhada' THEN 'pagamento_confirmado'
              WHEN 'em_disputa' THEN 'pagamento_confirmado'
              WHEN 'entregue' THEN 'venda_concluida'
              WHEN 'expirada' THEN 'cancelamento'
              WHEN 'cancelada' THEN 'cancelamento'
              WHEN 'reembolso_pendente' THEN 'cancelamento'
              WHEN 'reembolsada' THEN 'cancelamento'
              ELSE c.estado_da_venda
            END
          END
            FROM platform.conversations c
            LEFT JOIN platform.orders_mirror o
              ON o.tenant_id = c.tenant_id AND o.id = c.venda_order_id
"""

TABELAS = """
            LEFT JOIN platform.order_preparations r ON r.tenant_id = o.tenant_id AND r.order_id = o.id
            LEFT JOIN platform.order_deliveries e ON e.tenant_id = o.tenant_id AND e.order_id = o.id
"""

FIM = """
           WHERE c.id = p_conversation_id
        $func$
"""


def upgrade() -> None:
    op.execute(f"{INICIO}{NOVO}{RESTO}{TABELAS}{FIM}")


def downgrade() -> None:
    op.execute(f"{INICIO}{RESTO}{FIM}")
