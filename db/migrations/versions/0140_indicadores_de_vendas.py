"""Indicadores de vendas por loja: agg_tenant_dia e procura_dia (KAM-412).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## A `dat.agg_tenant_dia`, e o que mudou face ao `docs/tecnica/06` §9.1

O desenho tinha uma linha por loja e dia, e o painel somava-as. **Pessoas distintas e
medianas nao se somam**: quem procurou na segunda e na terca e uma pessoa em 7 dias, e a
soma dava duas. Por isso a chave leva `dias`: cada linha e uma janela de 1, 7 ou 30 dias de
Luanda que acaba no `dia`, inclusive. A volta diaria reescreve as mesmas chaves.

`NULL` e «nao se sabe», e nunca zero. As tres fontes que nasceram depois da loja (as
mensagens, as pesquisas e os carrinhos) dizem na coluna `*_desde` o primeiro dia que tem;
antes dele os valores sao nulos.

Nao se cria a `dat.job_run` do §9.1: a volta recalcula tudo das fontes, e o `calculado_at`
diz quando.

## A `dat.procura_dia`

Quantas vezes se procurou cada palavra e apareceu cada produto, por loja e dia. **Sem
contacto, sem conversa e sem turno**: nao ha coluna por onde voltar a quem escreveu. A
`chave` e uma palavra que ja esta no catalogo da loja, ou um `sku` dela; quem o garante e a
consulta que escreve (`kamba_agr.tls.procura_do_dia`), e o CHECK daqui recusa os numeros.

## Privilegios

O `kamba_app` le as duas e so conta na segunda. O `kamba_batch` escreve a primeira, apaga nas
duas, e passa a ler por coluna o que lhe faltava: do carrinho o que se conta, e da
`agent_messages` quem e quando, **nunca o `texto`**.

## O `downgrade`

Larga as duas. A primeira refaz-se das fontes; as contagens da segunda perdem-se. **Desliga-se
antes** a `KAMBA_INDICADORES`.
"""

from __future__ import annotations

from alembic import op

import rls

revision = "0140"
down_revision = "0139"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao conhece as tabelas.
fase = "expand"

AGREGADO = "dat.agg_tenant_dia"
PROCURA = "dat.procura_dia"

DO_CARRINHO = ("contact_id", "linhas", "estado", "criado_at", "mexido_at", "expira_at")
DA_MENSAGEM = ("tenant_id", "contact_id", "canal", "criado_at")


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE {AGREGADO} (
          tenant_id              uuid NOT NULL
                                 CONSTRAINT agg_tenant_dia_tenant_fk REFERENCES platform.tenants (id),
          dia                    date NOT NULL,
          dias                   smallint NOT NULL
                                 CONSTRAINT agg_tenant_dia_dias_ck CHECK (dias IN (1, 7, 30)),
          conversas              integer,
          conversas_desde        date,
          consultas              integer,
          clientes_consulta      integer,
          consultas_desde        date,
          carrinhos              integer,
          carrinhos_itens        integer,
          carrinhos_encomendados integer,
          carrinhos_abandonados  integer,
          clientes_carrinho      integer,
          carrinhos_desde        date,
          pedidos_criados        integer NOT NULL,
          clientes_pedido        integer NOT NULL,
          pedidos_pagos          integer NOT NULL,
          clientes_pago          integer NOT NULL,
          pedidos_cancelados     integer NOT NULL,
          pedidos_expirados      integer NOT NULL,
          gmv_pago_minor         bigint NOT NULL,
          pago_mediana_s         bigint,
          calculado_at           timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT agg_tenant_dia_pkey PRIMARY KEY (tenant_id, dia, dias),
          -- As que podem nao se saber, por fonte: ou a data dela e os numeros, ou nada.
          CONSTRAINT agg_tenant_dia_conversas_ck CHECK (num_nulls(conversas_desde, conversas) IN (0, 2)),
          CONSTRAINT agg_tenant_dia_consultas_ck
            CHECK (num_nulls(consultas_desde, consultas, clientes_consulta) IN (0, 3)),
          CONSTRAINT agg_tenant_dia_carrinhos_ck
            CHECK (num_nulls(carrinhos_desde, carrinhos, carrinhos_itens, carrinhos_encomendados,
                             carrinhos_abandonados, clientes_carrinho) IN (0, 6)),
          CONSTRAINT agg_tenant_dia_contas_ck CHECK (
            least(conversas, consultas, clientes_consulta, carrinhos, carrinhos_itens, clientes_carrinho,
                  carrinhos_encomendados, carrinhos_abandonados, pedidos_criados, clientes_pedido, pedidos_pagos,
                  clientes_pago, pedidos_cancelados, pedidos_expirados, gmv_pago_minor, pago_mediana_s) >= 0
            AND pedidos_pagos + pedidos_cancelados + pedidos_expirados <= pedidos_criados
            AND clientes_pago <= clientes_pedido),
          CONSTRAINT agg_tenant_dia_mediana_ck CHECK ((pago_mediana_s IS NULL) = (pedidos_pagos = 0))
        )
        """
    )
    op.execute(
        f"""
        CREATE TABLE {PROCURA} (
          tenant_id uuid NOT NULL CONSTRAINT procura_dia_tenant_fk REFERENCES platform.tenants (id),
          dia       date NOT NULL,
          tipo      text NOT NULL CONSTRAINT procura_dia_tipo_ck CHECK (tipo IN ('termo', 'produto')),
          chave     text NOT NULL,
          vezes     integer NOT NULL DEFAULT 1 CONSTRAINT procura_dia_vezes_ck CHECK (vezes >= 1),
          CONSTRAINT procura_dia_pkey PRIMARY KEY (tenant_id, dia, tipo, chave),
          CONSTRAINT procura_dia_chave_ck CHECK (
            CASE tipo WHEN 'termo' THEN chave ~ '^[a-z0-9-]{{3,24}}$' AND chave ~ '[a-z]'
                      ELSE char_length(chave) BETWEEN 1 AND 200 END)
        )
        """
    )
    op.execute(
        f"COMMENT ON TABLE {AGREGADO} IS "
        "'Os indicadores de vendas de uma loja numa janela de 1, 7 ou 30 dias de Luanda que acaba no dia (KAM-412). "
        "NULL e nao se sabe, nunca zero.'"
    )
    op.execute(
        f"COMMENT ON TABLE {PROCURA} IS "
        "'Quantas vezes se procurou uma palavra do catalogo e apareceu um produto, por loja e dia (KAM-412). "
        "Sem contacto, conversa nem turno.'"
    )
    for tabela in ("agg_tenant_dia", "procura_dia"):
        rls.enable_tenant_rls(tabela, schema="dat")
        op.execute(f"REVOKE ALL ON dat.{tabela} FROM PUBLIC")
        op.execute(f"GRANT SELECT ON dat.{tabela} TO kamba_app")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {AGREGADO} TO kamba_batch")
    op.execute(f"GRANT INSERT (tenant_id, dia, tipo, chave), UPDATE (vezes) ON {PROCURA} TO kamba_app")
    op.execute(f"GRANT SELECT, DELETE ON {PROCURA} TO kamba_batch")
    op.execute(f"GRANT SELECT ({', '.join(DO_CARRINHO)}) ON platform.saved_carts TO kamba_batch")
    op.execute(f"GRANT SELECT ({', '.join(DA_MENSAGEM)}) ON platform.agent_messages TO kamba_batch")


def downgrade() -> None:
    op.execute(f"REVOKE SELECT ({', '.join(DA_MENSAGEM)}) ON platform.agent_messages FROM kamba_batch")
    op.execute(f"REVOKE SELECT ({', '.join(DO_CARRINHO)}) ON platform.saved_carts FROM kamba_batch")
    for tabela in ("procura_dia", "agg_tenant_dia"):
        rls.disable_tenant_rls(tabela, schema="dat")
        op.execute(f"DROP TABLE dat.{tabela}")
