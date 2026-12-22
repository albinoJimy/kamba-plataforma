"""O stock escrito pelo dono e a importacao de produtos por CSV (KAM-390).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

Vem a seguir a das definicoes da loja (`0107`, KAM-425).

## O que muda

1. `platform.stock_declarar(p_sku, p_quantidade)` — a 5B do KAM-277: o dono
   declara a `stock_quantidade`. Ate aqui os escritores da coluna eram a loja de
   `staging`, a semente de dev e a `stock_consumir_reservas` (`0094`), que so
   subtrai.
2. `platform.catalog_imports` — uma importacao de um ficheiro CSV: as linhas ja
   lidas, a proxima por aplicar e o relatorio.
3. `platform.v_oferta_viva` ganha a coluna `stock_nivel` (contrato 1.1.0,
   criterio 7 do KAM-051).

## Porque uma funcao, e nao `UPDATE (stock_quantidade)` ao `kamba_app`

E a escolha da `0094`, e o KAM-277 recusou a outra (6C): com o privilegio da
coluna, qualquer codigo da aplicacao subia ou descia o stock por um `UPDATE`
qualquer. A funcao e `SECURITY DEFINER` so para ter o privilegio. **Nao da
isolamento**: o dono dela e `NOBYPASSRLS` e o `FORCE` aplica-se-lhe, pelo que so
ve o tenant do contexto; sem contexto levanta.

## O que o numero quer dizer

E o que ha na loja para vender, **com** as unidades reservadas por encomendas por
pagar e **sem** as ja pagas: a `0094` desce a quantidade no pagamento, e nao na
entrega. O disponivel e `quantidade - reservada`. Declarar abaixo do reservado e
recusado pelo `offer_terms_stock_nao_sobrevende_ck` da `0033` (`23514`): uma
reserva activa e uma promessa a um cliente, e nao se apaga por baixo dela.

## A importacao: uma transaccao por linha, com a marca la dentro

`proxima` e o indice da proxima linha por aplicar, e sobe **na transaccao que
aplica a linha**. Um processo que cai a meio deixa a linha inteira ou nada, e
quem retoma comeca na `proxima`. Quem aplica tranca a linha da importacao, pelo
que dois processos nunca aplicam a mesma.

**Uma `em_curso` por tenant** (`catalog_imports_em_curso_uq`): a segunda
importacao e recusada pela base.

As `linhas` limpam-se quando a importacao acaba: o ficheiro nao fica guardado. O
`relatorio` guarda numeros de linha, `sku` e codigos de motivo.

## O `downgrade`

Larga a tabela (os relatorios perdem-se), revoga e larga a funcao, e repoe a
vista na forma da `0037`. O AGR recua **antes** da base: a pesquisa dele le o
`stock_nivel`, com ou sem flag, e pela mesma razao so sobe depois dela. As quantidades que o dono declarou ficam: a coluna e da
`0033`.
"""

from __future__ import annotations

from alembic import op

import rls

revision = "0108"
down_revision = "0107"
branch_labels = None
depends_on = None
# A versao anterior nao chama a funcao, nao le a tabela, e a coluna nova da vista
# entra no fim.
fase = "expand"

IMPORTACOES = "platform.catalog_imports"
VISTA = "platform.v_oferta_viva"
FUNCAO = "platform.stock_declarar(text, bigint)"

INSERT_DA_APP = (
    "tenant_id", "ficheiro_sha256", "publicar", "confirmar_variacao",
    "linhas", "total", "relatorio", "criado_por",
)
UPDATE_DA_APP = (
    "linhas", "proxima", "criadas", "actualizadas", "iguais", "por_publicar",
    "relatorio", "estado", "atualizado_at", "concluida_at",
)

#: As colunas da `0037`, sem mudar uma letra: o `CREATE OR REPLACE VIEW` so
#: aceita acrescentar no fim.
COLUNAS_DA_0037 = """
          SELECT o.tenant_id,
                 o.sku     AS product_ref,
                 o.sku,
                 o.nome,
                 o.preco_minor,
                 CASE
                   WHEN o.preco_tipo = 'fixo'
                        AND o.preco_valido_ate IS NOT NULL
                        AND o.preco_valido_ate < now()
                   THEN 'a_partir_de'
                   ELSE o.preco_tipo
                 END     AS preco_tipo,
                 o.stock_modo,
                 (o.estado = 'publicado'
                  AND o.deleted_at IS NULL
                  AND o.categoria_restrita IS NULL) AS publicado,
                 now()   AS lido_em"""


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION platform.stock_declarar(p_sku text, p_quantidade bigint)
          RETURNS SETOF platform.offer_terms
          LANGUAGE plpgsql SECURITY DEFINER
          SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_tenant uuid;
        BEGIN
          v_tenant := nullif(current_setting('app.tenant_id', true), '')::uuid;
          IF v_tenant IS NULL THEN
            RAISE EXCEPTION
              'stock_declarar: sem app.tenant_id; a funcao so escreve no tenant '
              'do contexto (KAM-390)'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF p_quantidade IS NULL THEN
            RAISE EXCEPTION 'stock_declarar: quantidade nula'
              USING ERRCODE = 'null_value_not_allowed';
          END IF;
          RETURN QUERY
            UPDATE platform.offer_terms o
               SET stock_quantidade = p_quantidade,
                   atualizado_at = clock_timestamp()
             WHERE o.tenant_id = v_tenant AND o.sku = p_sku
               AND o.deleted_at IS NULL
            RETURNING o.*;
        END
        $func$
        """
    )
    op.execute(
        f"""
        COMMENT ON FUNCTION {FUNCAO} IS
        'O dono declara a stock_quantidade de uma oferta do tenant do contexto
         (KAM-390, a 5B do KAM-277). Abaixo do reservado e recusado pelo
         offer_terms_stock_nao_sobrevende_ck. SECURITY DEFINER porque o kamba_app
         nao tem UPDATE na coluna; o FORCE prende o dono ao tenant do contexto.'
        """
    )
    op.execute(f"REVOKE ALL ON FUNCTION {FUNCAO} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FUNCAO} TO kamba_app")

    op.execute(
        f"""
        CREATE TABLE {IMPORTACOES} (
          id                 uuid NOT NULL DEFAULT gen_random_uuid(),
          tenant_id          uuid NOT NULL,
          ficheiro_sha256    text NOT NULL
                             CONSTRAINT catalog_imports_ficheiro_sha256_ck
                             CHECK (ficheiro_sha256 ~ '^[0-9a-f]{{64}}$'),
          publicar     boolean NOT NULL,
          confirmar_variacao boolean NOT NULL,
          linhas             jsonb,
          total              integer NOT NULL
                             CONSTRAINT catalog_imports_total_ck CHECK (total >= 0),
          proxima            integer NOT NULL DEFAULT 0,
          criadas            integer NOT NULL DEFAULT 0,
          actualizadas       integer NOT NULL DEFAULT 0,
          iguais             integer NOT NULL DEFAULT 0,
          por_publicar       integer NOT NULL DEFAULT 0,
          relatorio          jsonb NOT NULL DEFAULT '[]'
                             CONSTRAINT catalog_imports_relatorio_ck
                             CHECK (jsonb_typeof(relatorio) = 'array'),
          estado             text NOT NULL DEFAULT 'em_curso'
                             CONSTRAINT catalog_imports_estado_ck
                             CHECK (estado IN ('em_curso', 'concluida')),
          criado_por         text NOT NULL,
          criado_at          timestamptz NOT NULL DEFAULT now(),
          atualizado_at      timestamptz NOT NULL DEFAULT now(),
          concluida_at       timestamptz,
          CONSTRAINT catalog_imports_pkey PRIMARY KEY (id),
          CONSTRAINT catalog_imports_tenant_fk FOREIGN KEY (tenant_id)
            REFERENCES platform.tenants (id),
          CONSTRAINT catalog_imports_proxima_ck
            CHECK (proxima BETWEEN 0 AND total),
          -- Acabada quer dizer: todas as linhas aplicadas, e o ficheiro limpo.
          CONSTRAINT catalog_imports_concluida_ck
            CHECK (CASE estado
                     WHEN 'concluida' THEN proxima = total AND linhas IS NULL
                                           AND concluida_at IS NOT NULL
                     ELSE linhas IS NOT NULL AND concluida_at IS NULL
                   END)
        )
        """
    )
    op.execute(
        f"COMMENT ON TABLE {IMPORTACOES} IS "
        "'Uma importacao de produtos, precos e stock por CSV (KAM-390): as linhas lidas "
        "enquanto corre, a proxima por aplicar e o relatorio. Uma em_curso por tenant.'"
    )
    op.execute(
        f"CREATE UNIQUE INDEX catalog_imports_em_curso_uq ON {IMPORTACOES} (tenant_id) "
        "WHERE estado = 'em_curso'"
    )
    op.execute(
        f"CREATE INDEX catalog_imports_tenant_idx ON {IMPORTACOES} (tenant_id, criado_at DESC)"
    )
    rls.enable_tenant_rls("catalog_imports")
    op.execute(f"REVOKE ALL ON {IMPORTACOES} FROM PUBLIC")
    op.execute(
        f"GRANT SELECT, INSERT ({', '.join(INSERT_DA_APP)}), "
        f"UPDATE ({', '.join(UPDATE_DA_APP)}) ON {IMPORTACOES} TO kamba_app"
    )
    # A purga do encerramento apaga-a por tenant, e so le o `tenant_id`.
    op.execute(f"GRANT SELECT (tenant_id), DELETE ON {IMPORTACOES} TO kamba_batch")

    op.execute(
        f"""
        CREATE OR REPLACE VIEW {VISTA}
          WITH (security_invoker = true) AS {COLUNAS_DA_0037},
                 -- O nivel, e nunca o numero: o cliente ouve «sem stock» e nao
                 -- quantas ha (decisao de 2026-12-15).
                 CASE
                   WHEN o.stock_quantidade IS NULL THEN 'nao_declarado'
                   WHEN o.stock_quantidade > o.stock_reservada THEN 'com_stock'
                   ELSE 'esgotado'
                 END     AS stock_nivel
            FROM platform.offer_terms o
        """
    )
    op.execute(f"COMMENT ON VIEW {VISTA} IS 'Contrato de leitura da oferta viva (KAM-051, contrato 1.1.0 no KAM-390).'")


def downgrade() -> None:
    # Tirar uma coluna a uma vista e larga-la e cria-la outra vez, com o `GRANT` e
    # o comentario da `0037`.
    op.execute(f"DROP VIEW {VISTA}")
    op.execute(
        f"CREATE VIEW {VISTA} WITH (security_invoker = true) AS {COLUNAS_DA_0037}\n"
        "            FROM platform.offer_terms o"
    )
    op.execute(f"COMMENT ON VIEW {VISTA} IS 'Contrato de leitura da oferta viva (KAM-051, contrato 1.0.0).'")
    op.execute(f"GRANT SELECT ON {VISTA} TO kamba_app")
    rls.disable_tenant_rls("catalog_imports")
    op.execute(f"DROP TABLE {IMPORTACOES}")
    op.execute(f"REVOKE ALL ON FUNCTION {FUNCAO} FROM kamba_app")
    op.execute(f"DROP FUNCTION {FUNCAO}")
