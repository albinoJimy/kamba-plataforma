"""Cada resposta diz em que passo ficou a compra, e em que passo as compras param (KAM-663).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que faltava

A `conversations.estado_da_venda` (`0124`) guarda **so o ultimo** passo, e uma compra que avanca apaga o anterior. Com isso nao
se sabe quantas pessoas chegaram a um passo nem em qual pararam.

## O que muda

```text
agent_replies.passo_da_venda   o passo em que o turno desta resposta deixou a venda; nulo se nao a moveu
abandono_por_passo(desde, ate) por passo: quantas tentativas la chegaram, quantas la pararam, e como
```

**Uma coluna na resposta, e nao uma tabela nova.** A linha ja existe por turno, com a conversa e a hora, e ja tem prazo (90
dias), apagamento a pedido e saida da loja. Um passo e um valor de uma lista fechada: nao leva texto do cliente.

Os valores sao os da `0124`, e mais oito que dizem **qual** pergunta da entrega ou dos dados se fez.

## O que e uma tentativa

Uma conversa dura para sempre, e uma compra nao. Uma tentativa comeca com o primeiro passo, 24 horas depois do ultimo, ou
quando se volta a comprar depois de uma encomenda ou de um cancelamento. Acabou quando passaram 24 horas sem passo nenhum, e
so as acabadas se contam. Encomendou quem tem o passo da confirmacao, ou uma encomenda nascida entretanto. Quem so veio tratar de uma encomenda que ja tinha nao tentou comprar, e fica de fora.

`SECURITY INVOKER`: corre com a RLS de quem chama, e so ve a loja do contexto.

## O `downgrade`

Larga a funcao e a coluna, sem recusar: perde-se a historia dos passos, e mais nada a le.
"""

from __future__ import annotations

from alembic import op

revision = "0227"
down_revision = "0226"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao conhece a coluna nem a funcao.
fase = "expand"

RESPOSTAS = "platform.agent_replies"
ASSINATURA = "platform.abandono_por_passo(timestamptz, timestamptz)"

#: Os da `0124`, pela ordem da compra, com as perguntas da entrega e dos dados a seguir ao passo delas.
PASSOS = (
    "'atendimento_inicial'",
    "'identificacao_da_intencao'",
    "'pesquisa_de_produtos'",
    "'apresentacao_de_resultados'",
    "'seleccao_de_produto'",
    "'configuracao_de_produto'",
    "'carrinho'",
    "'escolha_da_entrega'",
    "'modalidade'",
    "'zona'",
    "'bairro'",
    "'morada'",
    "'ponto_de_levantamento'",
    "'identificacao_do_cliente'",
    "'nome'",
    "'contacto'",
    "'outros_dados'",
    "'revisao_da_encomenda'",
    "'seleccao_do_pagamento'",
    "'confirmacao_da_encomenda'",
    "'pagamento_pendente'",
    "'pagamento_em_verificacao'",
    "'cancelamento'",
)

#: Os que ja nao sao escolher nem encomendar.
DEPOIS = "'confirmacao_da_encomenda', 'pagamento_pendente', 'pagamento_em_verificacao', 'cancelamento'"
#: Antes de haver carrinho, um cancelamento e de uma encomenda antiga.
SEM_CARRINHO = (
    "'atendimento_inicial', 'identificacao_da_intencao', 'pesquisa_de_produtos', 'apresentacao_de_resultados', "
    "'seleccao_de_produto', 'configuracao_de_produto'"
)


def upgrade() -> None:
    op.execute(
        f"ALTER TABLE {RESPOSTAS} ADD COLUMN passo_da_venda text "
        f"CONSTRAINT agent_replies_passo_da_venda_ck CHECK (passo_da_venda IN ({', '.join(PASSOS)}))"
    )
    op.execute(
        f"COMMENT ON COLUMN {RESPOSTAS}.passo_da_venda IS "
        "'O passo em que o turno desta resposta deixou a venda, ou nulo se nao a moveu (KAM-663). Lista fechada, "
        "sem texto do cliente.'"
    )
    op.execute(f"GRANT UPDATE (passo_da_venda) ON {RESPOSTAS} TO kamba_app")
    # shortcut: le todas as respostas da loja com passo, sem indice proprio, quando uma pagina a chamar a cada visita.
    op.execute(
        f"""
        CREATE FUNCTION platform.abandono_por_passo(p_desde timestamptz, p_ate timestamptz)
        RETURNS TABLE (passo text, chegaram bigint, pararam bigint, cancelaram bigint, com_colega bigint)
        LANGUAGE sql STABLE SECURITY INVOKER
        SET search_path = pg_catalog, platform AS $func$
          WITH passos AS (
            SELECT r.tenant_id, r.conversation_id, r.passo_da_venda AS passo, r.turno_iniciado_em AS em,
                   lag(r.passo_da_venda) OVER c AS antes, lag(r.turno_iniciado_em) OVER c AS antes_em
              FROM platform.agent_replies r
              JOIN platform.conversations v ON v.tenant_id = r.tenant_id AND v.id = r.conversation_id
             WHERE r.passo_da_venda IS NOT NULL AND NOT v.is_test
            WINDOW c AS (PARTITION BY r.tenant_id, r.conversation_id ORDER BY r.turno_iniciado_em)
          ), numerados AS (
            SELECT p.*, count(*) FILTER (
                     WHERE p.antes IS NULL OR p.em - p.antes_em > interval '24 hours'
                        OR (p.antes IN ({DEPOIS}) AND p.passo NOT IN ({DEPOIS}))
                   ) OVER (PARTITION BY p.tenant_id, p.conversation_id ORDER BY p.em) AS n
              FROM passos p
          ), tentativas AS (
            SELECT p.tenant_id, p.conversation_id, p.n, min(p.em) AS comecou, max(p.em) AS acabou,
                   array_agg(DISTINCT p.passo) AS por_onde,
                   (array_agg(p.passo ORDER BY p.em DESC) FILTER (WHERE p.passo NOT IN ({DEPOIS})))[1] AS ultimo,
                   bool_or(p.passo = 'confirmacao_da_encomenda') AS confirmou,
                   bool_or(p.passo = 'cancelamento') AS cancelou,
                   bool_or(p.passo IN ('pagamento_pendente', 'pagamento_em_verificacao')) AS tratou_do_pagamento,
                   bool_or(p.passo NOT IN ({SEM_CARRINHO}, {DEPOIS})) AS teve_carrinho
              FROM numerados p
             GROUP BY p.tenant_id, p.conversation_id, p.n
          ), contadas AS (
            SELECT t.*, t.confirmou OR EXISTS (
                     -- Uma encomenda que o COM so esclareceu depois nao tem turno que a diga.
                     SELECT 1 FROM platform.conversations v
                       JOIN platform.orders_mirror o ON o.tenant_id = v.tenant_id AND o.contact_id = v.contact_id
                      WHERE v.tenant_id = t.tenant_id AND v.id = t.conversation_id
                        AND o.criado_at >= t.comecou AND o.criado_at < t.acabou + interval '24 hours') AS encomendou,
                   EXISTS (
                     SELECT 1 FROM platform.handoffs h
                      WHERE h.tenant_id = t.tenant_id AND h.conversation_id = t.conversation_id
                        AND h.opened_at >= t.comecou AND h.opened_at < t.acabou + interval '24 hours') AS colega
              FROM tentativas t
             WHERE t.comecou >= p_desde AND t.comecou < p_ate
               AND t.acabou < now() - interval '24 hours'
               AND t.ultimo IS NOT NULL
               AND (t.confirmou OR t.teve_carrinho OR NOT (t.tratou_do_pagamento OR t.cancelou))
          )
          SELECT u.passo, count(*),
                 count(*) FILTER (WHERE u.parou),
                 count(*) FILTER (WHERE u.parou AND c.cancelou),
                 count(*) FILTER (WHERE u.parou AND c.colega)
            FROM contadas c
           CROSS JOIN LATERAL (
             SELECT x.passo, (x.passo = c.ultimo AND NOT c.encomendou) AS parou FROM unnest(c.por_onde) AS x (passo)
           ) u
           WHERE u.passo NOT IN ('pagamento_pendente', 'pagamento_em_verificacao', 'cancelamento')
           GROUP BY u.passo
           ORDER BY array_position(ARRAY[{", ".join(PASSOS)}], u.passo)
        $func$
        """
    )
    op.execute(f"REVOKE ALL ON FUNCTION {ASSINATURA} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {ASSINATURA} TO kamba_app")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {ASSINATURA}")
    op.execute(f"ALTER TABLE {RESPOSTAS} DROP COLUMN passo_da_venda")
