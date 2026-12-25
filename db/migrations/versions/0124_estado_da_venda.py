"""Em que ponto esta a venda de cada conversa: a coluna e a leitura unica (KAM-416).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## As duas colunas

`conversations.estado_da_venda` e o ultimo passo da venda que um turno do cliente
deixou, dos S01 a S20 do documento da ANALISE-56. Escreve-a o AGR no fim do turno.
Nula e a conversa que ainda nao teve nenhum com a flag ligada.

`conversations.venda_order_id` e a encomenda de que esse passo fala, quando fala de
uma. E uma referencia opaca, sem chave estrangeira: a purga apaga conversas e
encomendas por ordens diferentes, e uma encomenda que ja nao exista so faz a leitura
voltar ao passo guardado.

## Porque e que se le por uma funcao

Depois da encomenda registada, a venda anda **sem turno nenhum**: o pagamento
confirma-se, o prazo passa, um colega toma a conversa. Copiar isso para a coluna
pedia um escritor em cada um desses sitios, e o que falhasse deixava a conversa a
dizer uma coisa e a encomenda outra. A `platform.estado_da_venda` le os tres e diz
qual vale:

```text
um humano tem a palavra, ou uma passagem espera por ele  -> atendimento_humano
ha encomenda                                             -> o que o estado dela diz
o resto                                                  -> o passo guardado
```

O painel (KAM-410) e a retoma (KAM-383) chamam-na, e nenhum dos dois le as colunas.
Um passo novo (KAM-406, KAM-408) entra aqui, num `CREATE OR REPLACE`, sem mudar quem
le.

`SECURITY INVOKER`: corre com a RLS de quem chama, e a conversa de outra loja da
nulo, como uma que nao existe.

## O que nao esta nesta tabela

O carrinho que expirou nao muda nada: ninguem escreve a coluna sem um turno.

## O `downgrade`

Larga a funcao e as colunas, sem recusar: o que se perde volta a escrever-se no turno
seguinte de cada conversa, e nada mais depende delas.
"""

from __future__ import annotations

from alembic import op

revision = "0124"
down_revision = "0123"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao conhece as colunas nem a funcao.
fase = "expand"

CONVERSAS = "platform.conversations"
ASSINATURA = "platform.estado_da_venda(uuid)"

#: Os passos que um turno guarda. Os que so a encomenda ou o modo da conversa dizem
#: (`pagamento_confirmado`, `venda_concluida`, `atendimento_humano`) nascem na funcao.
PASSOS = (
    "'atendimento_inicial'",
    "'identificacao_da_intencao'",
    "'pesquisa_de_produtos'",
    "'apresentacao_de_resultados'",
    "'seleccao_de_produto'",
    "'configuracao_de_produto'",
    "'carrinho'",
    "'identificacao_do_cliente'",
    "'escolha_da_entrega'",
    "'revisao_da_encomenda'",
    "'confirmacao_da_encomenda'",
    "'seleccao_do_pagamento'",
    "'pagamento_pendente'",
    "'pagamento_em_verificacao'",
    "'cancelamento'",
)


def upgrade() -> None:
    op.execute(
        f"""
        ALTER TABLE {CONVERSAS}
          ADD COLUMN estado_da_venda text,
          ADD COLUMN venda_order_id uuid,
          ADD CONSTRAINT conversations_estado_da_venda_ck
            CHECK (estado_da_venda IN ({", ".join(PASSOS)}))
        """
    )
    op.execute(
        f"COMMENT ON COLUMN {CONVERSAS}.estado_da_venda IS "
        "'O ultimo passo da venda que um turno guardou (KAM-416). Nao se le directamente: "
        "a platform.estado_da_venda junta-lhe a encomenda e quem tem a palavra.'"
    )
    op.execute(
        f"COMMENT ON COLUMN {CONVERSAS}.venda_order_id IS "
        "'A encomenda de que o passo guardado fala, ou nulo (KAM-416). Sem chave estrangeira, de proposito.'"
    )
    op.execute(f"GRANT UPDATE (estado_da_venda, venda_order_id) ON {CONVERSAS} TO kamba_app")
    # shortcut: a passagem procura-se sem indice proprio (cerca de 1,3 ms por conversa com vinte mil
    # passagens na loja), quando o painel (KAM-410) ler muitas de uma vez.
    op.execute(
        """
        CREATE FUNCTION platform.estado_da_venda(p_conversation_id uuid)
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
           WHERE c.id = p_conversation_id
        $func$
        """
    )
    op.execute(f"REVOKE ALL ON FUNCTION {ASSINATURA} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {ASSINATURA} TO kamba_app")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {ASSINATURA}")
    op.execute(
        f"""
        ALTER TABLE {CONVERSAS}
          DROP CONSTRAINT conversations_estado_da_venda_ck,
          DROP COLUMN venda_order_id,
          DROP COLUMN estado_da_venda
        """
    )
