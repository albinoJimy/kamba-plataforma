"""As variantes de um produto: cada combinacao e uma oferta com sku proprio (KAM-389).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que muda

```text
offer_terms.eixos              os eixos e os valores, pela ordem do dono; preenchida, o produto nao se vende (o pai)
offer_terms.variante_de        o sku do pai, numa combinacao (a filha)
offer_terms.variante_valores   um valor por eixo
resumo_das_variantes           o preco e o stock que se mostram do pai
variantes_definir              passar a ter variantes, mudar os nomes dos eixos, ou deixar de as ter
v_oferta_viva                  o pai com o resumo; a filha so com o pai publicado; `variante_de` no fim
```

O stock, a reserva, o codigo de barras e a encomenda ja se identificam pelo `sku`, e por isso servem a
filha sem mudar. O pai tem o stock nulo e a reserva a zero **por `CHECK`**: nem um caminho que se esqueca
dele o consegue reservar.

**O estado da filha nao muda com o do pai.** Uma cascata deixava as filhas presas quando a releitura
pusesse o pai outra vez a venda, e um `UPDATE OF estado` nao dispara com o que o gatilho da `0080` muda.
Quem vende ou mostra a filha confere o pai.

## O `downgrade`

Recusa se houver variantes: sem as colunas, o pai ficava a venda sem stock, e as filhas soltas.
"""

from __future__ import annotations

from alembic import op

revision = "0153"
down_revision = "0152"
branch_labels = None
depends_on = None
# So acrescenta: sem variantes criadas, a versao anterior da aplicacao le o mesmo.
fase = "expand"

OFERTAS = "platform.offer_terms"
VISTA = "platform.v_oferta_viva"
RESUMO = "platform.resumo_das_variantes(uuid, text)"
DEFINIR = "platform.variantes_definir(text, jsonb)"


def upgrade() -> None:
    op.execute(
        f"""
        ALTER TABLE {OFERTAS}
          ADD COLUMN eixos jsonb,
          ADD COLUMN variante_de text,
          ADD COLUMN variante_valores text[],
          ADD CONSTRAINT offer_terms_eixos_ck CHECK (
            CASE WHEN eixos IS NULL THEN true
                 WHEN jsonb_typeof(eixos) <> 'array' THEN false
                 ELSE jsonb_array_length(eixos) BETWEEN 1 AND 3
                      AND variante_de IS NULL AND stock_quantidade IS NULL AND stock_reservada = 0 END),
          ADD CONSTRAINT offer_terms_variante_ck CHECK (
            CASE WHEN variante_de IS NULL THEN variante_valores IS NULL
                 ELSE variante_de <> sku AND coalesce(cardinality(variante_valores), 0) BETWEEN 1 AND 3
                      AND array_position(variante_valores, NULL) IS NULL END),
          ADD CONSTRAINT offer_terms_variante_de_fk
            FOREIGN KEY (tenant_id, variante_de) REFERENCES {OFERTAS} (tenant_id, sku)
        """
    )
    op.execute(
        f"CREATE UNIQUE INDEX offer_terms_variante_uq ON {OFERTAS} (tenant_id, variante_de, variante_valores) "
        "WHERE variante_de IS NOT NULL AND deleted_at IS NULL AND estado <> 'arquivado'"
    )
    op.execute(
        f"COMMENT ON COLUMN {OFERTAS}.eixos IS "
        "'Os eixos de um produto com variantes, {nome, valores}, pela ordem do dono (KAM-389). Preenchida, vendem-se as "
        "combinacoes e nao ele.'"
    )
    op.execute(
        f"COMMENT ON COLUMN {OFERTAS}.variante_de IS "
        "'O sku do produto de que esta linha e uma combinacao (KAM-389). So se vende com ele publicado.'"
    )
    op.execute(
        f"COMMENT ON COLUMN {OFERTAS}.variante_valores IS "
        "'Um valor por eixo do produto, pela ordem dos eixos (KAM-389).'"
    )
    op.execute(f"GRANT UPDATE (variante_valores) ON {OFERTAS} TO kamba_app")
    _conferir_a_filha()
    _resumo()
    _definir()
    _vista()


def _conferir_a_filha() -> None:
    op.execute(
        """
        CREATE FUNCTION platform.offer_terms_variante_do_pai()
          RETURNS trigger
          LANGUAGE plpgsql
          SET search_path = pg_catalog, platform
        AS $$
        BEGIN
          -- O pai fica preso ate ao fim: a `variantes_definir` tranca-o para lhe mudar os eixos.
          PERFORM 1 FROM platform.offer_terms p
            WHERE p.tenant_id = NEW.tenant_id AND p.sku = NEW.variante_de AND p.deleted_at IS NULL
              AND jsonb_array_length(p.eixos) = cardinality(NEW.variante_valores)
              FOR KEY SHARE;
          IF NOT FOUND THEN
            RAISE EXCEPTION 'a combinacao nao tem um valor por eixo do produto'
              USING ERRCODE = 'check_violation';
          END IF;
          RETURN NEW;
        END
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION platform.offer_terms_variante_do_pai() FROM PUBLIC")
    op.execute(
        f"""
        CREATE TRIGGER offer_terms_variante_do_pai
          BEFORE INSERT OR UPDATE OF variante_de, variante_valores ON {OFERTAS}
          FOR EACH ROW WHEN (NEW.variante_de IS NOT NULL)
          EXECUTE FUNCTION platform.offer_terms_variante_do_pai()
        """
    )


def _resumo() -> None:
    # Sem `SET search_path`, para a base a poder abrir dentro de quem a chama: os nomes vao qualificados.
    op.execute(
        """
        CREATE FUNCTION platform.resumo_das_variantes(p_tenant_id uuid, p_sku text)
          RETURNS TABLE (preco_tipo text, preco_minor bigint, stock_quantidade bigint, stock_reservada bigint)
          LANGUAGE sql
          STABLE
        AS $$
          SELECT CASE WHEN min(f.preco_minor) IS NULL THEN 'sob_consulta'
                      WHEN min(f.preco_minor) = max(f.preco_minor) AND bool_and(f.fixo) THEN 'fixo'
                      ELSE 'a_partir_de' END,
                 min(f.preco_minor),
                 -- Uma combinacao sem numero declarado: o do produto tambem nao se sabe.
                 CASE WHEN bool_and(f.stock_quantidade IS NOT NULL) THEN sum(f.stock_quantidade)::bigint END,
                 CASE WHEN bool_and(f.stock_quantidade IS NOT NULL) THEN sum(f.stock_reservada)::bigint ELSE 0 END
            FROM (SELECT v.preco_minor, v.stock_quantidade, v.stock_reservada,
                         v.preco_tipo = 'fixo'
                           AND (v.preco_valido_ate IS NULL OR v.preco_valido_ate >= now()) AS fixo,
                         v.stock_quantidade IS NULL OR v.stock_quantidade > v.stock_reservada AS com_stock,
                         bool_or(v.stock_quantidade IS NULL OR v.stock_quantidade > v.stock_reservada) OVER () AS algum
                    FROM platform.offer_terms v
                   WHERE v.tenant_id = p_tenant_id AND v.variante_de = p_sku AND v.estado = 'publicado'
                     AND v.deleted_at IS NULL AND v.categoria_restrita IS NULL) f
           WHERE f.com_stock OR NOT f.algum
          HAVING count(*) > 0
        $$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {RESUMO} IS "
        "'O preco e o stock que se mostram de um produto com variantes (KAM-389): das combinacoes publicadas com "
        "stock, ou de todas as publicadas se nenhuma o tiver. Zero linhas sem nenhuma publicada.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {RESUMO} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {RESUMO} TO kamba_app, kamba_batch")


def _definir() -> None:
    op.execute(
        """
        CREATE FUNCTION platform.variantes_definir(p_sku text, p_eixos jsonb)
          RETURNS text
          LANGUAGE plpgsql SECURITY DEFINER
          SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_tenant uuid := nullif(current_setting('app.tenant_id', true), '')::uuid;
          v_pai    platform.offer_terms;
          v_vivas  boolean;
        BEGIN
          IF v_tenant IS NULL THEN
            RAISE EXCEPTION 'variantes_definir: sem app.tenant_id; a funcao so escreve no tenant do contexto (KAM-389)'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          SELECT * INTO v_pai FROM platform.offer_terms o
           WHERE o.tenant_id = v_tenant AND o.sku = p_sku AND o.deleted_at IS NULL
             AND o.estado <> 'arquivado' AND o.variante_de IS NULL FOR UPDATE;
          IF NOT FOUND THEN
            RETURN 'inexistente';
          END IF;
          IF v_pai.eixos IS NOT DISTINCT FROM p_eixos THEN
            RETURN 'definido';
          END IF;
          v_vivas := EXISTS (SELECT 1 FROM platform.offer_terms f
                              WHERE f.tenant_id = v_tenant AND f.variante_de = p_sku
                                AND f.deleted_at IS NULL AND f.estado <> 'arquivado');
          IF v_vivas AND jsonb_array_length(p_eixos) IS DISTINCT FROM jsonb_array_length(v_pai.eixos) THEN
            RAISE EXCEPTION 'variantes_definir: ha combinacoes com outro numero de valores'
              USING ERRCODE = 'check_violation';
          END IF;
          IF v_pai.eixos IS NULL THEN
            IF v_pai.stock_reservada > 0
               OR EXISTS (SELECT 1 FROM platform.stock_reservations r
                           WHERE r.tenant_id = v_tenant AND r.sku = p_sku AND r.estado = 'ativa') THEN
              RETURN 'reservado';
            END IF;
            IF EXISTS (SELECT 1 FROM platform.stock_levels n WHERE n.tenant_id = v_tenant AND n.sku = p_sku) THEN
              RETURN 'repartido';
            END IF;
          END IF;
          -- Com eixos o stock e o das combinacoes. Sem eles volta a zero, e nao a «sem numero», que se vendia.
          UPDATE platform.offer_terms o
             SET eixos = p_eixos,
                 stock_quantidade = CASE WHEN p_eixos IS NULL THEN 0 END,
                 atualizado_at = clock_timestamp()
           WHERE o.tenant_id = v_tenant AND o.sku = p_sku;
          RETURN 'definido';
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {DEFINIR} IS "
        "'Da eixos a um produto, muda-lhes o nome ou tira-os (KAM-389). Devolve definido, reservado, repartido ou "
        "inexistente. SECURITY DEFINER porque o kamba_app nao escreve a stock_quantidade; o FORCE prende o dono ao "
        "tenant do contexto.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {DEFINIR} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {DEFINIR} TO kamba_app")


def _vista() -> None:
    op.execute(
        f"""
        CREATE OR REPLACE VIEW {VISTA}
          WITH (security_invoker = true) AS
          SELECT o.tenant_id,
                 o.sku     AS product_ref,
                 o.sku,
                 o.nome,
                 CASE WHEN o.eixos IS NULL THEN o.preco_minor ELSE r.preco_minor END AS preco_minor,
                 CASE
                   WHEN o.eixos IS NOT NULL THEN coalesce(r.preco_tipo, 'sob_consulta')
                   WHEN o.preco_tipo = 'fixo'
                        AND o.preco_valido_ate IS NOT NULL
                        AND o.preco_valido_ate < now()
                   THEN 'a_partir_de'
                   ELSE o.preco_tipo
                 END     AS preco_tipo,
                 o.stock_modo,
                 (o.estado = 'publicado'
                  AND o.deleted_at IS NULL
                  AND o.categoria_restrita IS NULL
                  AND (o.eixos IS NULL OR r.preco_tipo IS NOT NULL)
                  AND (o.variante_de IS NULL OR EXISTS (
                         SELECT 1 FROM platform.offer_terms p
                          WHERE p.tenant_id = o.tenant_id AND p.sku = o.variante_de AND p.estado = 'publicado'
                            AND p.deleted_at IS NULL AND p.categoria_restrita IS NULL))) AS publicado,
                 now()   AS lido_em,
                 CASE
                   WHEN CASE WHEN o.eixos IS NULL THEN o.stock_quantidade ELSE r.stock_quantidade END IS NULL
                   THEN 'nao_declarado'
                   WHEN CASE WHEN o.eixos IS NULL THEN o.stock_quantidade - o.stock_reservada
                             ELSE r.stock_quantidade - r.stock_reservada END > 0
                   THEN 'com_stock'
                   ELSE 'esgotado'
                 END     AS stock_nivel,
                 o.variante_de
            FROM platform.offer_terms o
            LEFT JOIN LATERAL (
                 SELECT s.* FROM platform.resumo_das_variantes(o.tenant_id, o.sku) s WHERE o.eixos IS NOT NULL) r ON true
        """
    )
    op.execute(f"COMMENT ON VIEW {VISTA} IS 'Contrato de leitura da oferta viva (KAM-051, contrato 1.2.0 no KAM-389).'")


def downgrade() -> None:
    """Desce, e **recusa** se houver variantes."""
    # Com o `FORCE`, o dono ve zero linhas e a guarda passava sempre (KAM-050).
    op.execute(f"ALTER TABLE {OFERTAS} NO FORCE ROW LEVEL SECURITY")
    linhas = (
        op.get_bind()
        .exec_driver_sql(f"SELECT count(*) FROM {OFERTAS} WHERE eixos IS NOT NULL OR variante_de IS NOT NULL")
        .scalar_one()
    )
    op.execute(f"ALTER TABLE {OFERTAS} FORCE ROW LEVEL SECURITY")
    if linhas:
        raise RuntimeError(
            f"downgrade da 0153 recusado: ha {linhas} linha(s) de produtos com variantes. "
            "Faca-os voltar a simples, e apague as combinacoes arquivadas, antes de descer."
        )
    op.execute(f"DROP VIEW {VISTA}")
    op.execute(
        f"""
        CREATE VIEW {VISTA} WITH (security_invoker = true) AS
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
                 now()   AS lido_em,
                 CASE
                   WHEN o.stock_quantidade IS NULL THEN 'nao_declarado'
                   WHEN o.stock_quantidade > o.stock_reservada THEN 'com_stock'
                   ELSE 'esgotado'
                 END     AS stock_nivel
            FROM platform.offer_terms o
        """
    )
    op.execute(f"COMMENT ON VIEW {VISTA} IS 'Contrato de leitura da oferta viva (KAM-051, contrato 1.1.0 no KAM-390).'")
    op.execute(f"GRANT SELECT ON {VISTA} TO kamba_app")
    op.execute(f"DROP FUNCTION {DEFINIR}")
    op.execute(f"DROP FUNCTION {RESUMO}")
    op.execute(f"DROP TRIGGER offer_terms_variante_do_pai ON {OFERTAS}")
    op.execute("DROP FUNCTION platform.offer_terms_variante_do_pai()")
    op.execute("DROP INDEX platform.offer_terms_variante_uq")
    op.execute(f"REVOKE UPDATE (variante_valores) ON {OFERTAS} FROM kamba_app")
    op.execute(
        f"ALTER TABLE {OFERTAS} DROP COLUMN variante_valores, DROP COLUMN variante_de, DROP COLUMN eixos"
    )
