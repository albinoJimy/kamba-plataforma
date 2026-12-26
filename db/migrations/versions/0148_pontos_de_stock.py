"""Stock por ponto da loja: stock_points, stock_levels e o ponto da reserva (KAM-391).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a mensagem que o
`alembic history` imprime.

## O que muda

```text
stock_points          os sitios onde a loja tem stock: um armazem, ou uma loja onde se levanta
stock_levels          quanto ha de um artigo em cada ponto, e quanto esta reservado
stock_reservations    o ponto de onde a reserva sai, e a parte (uma linha pode sair de dois)
```

**O total continua na `offer_terms`** e e a soma: a pesquisa, o painel, o carrinho e o consumo leem-no
sem saber de pontos. Um artigo sem linhas na `stock_levels` nao esta repartido, e nada nele muda: e o
caso de todas as lojas com um so ponto, ou sem nenhum.

## Quem escreve

* `stock_repartir`: o dono diz quanto ha em cada ponto, tudo de uma vez, e o total passa a ser a soma.
  As reservas por pagar que ainda nao tinham ponto ganham um. Sem pontos, volta a um so total.
* `stock_declarar` (`0108`): num artigo repartido recusa outro total, porque nao se sabe a que ponto
  pertence a diferenca. A excepcao e a loja que ficou com menos de dois pontos: volta a um so total.
* o gatilho `stock_reserva_no_ponto`: reservar, libertar e consumir mexem no ponto da reserva. Quem ja
  libertava e consumia nao muda.

## As trancas

Quem mexe num nivel tranca primeiro a oferta, que e a ordem do `SQL_RESERVAR` e da
`stock_consumir_reservas`. A `stock_repartir` tranca as reservas com `NOWAIT`: uma libertacao tranca a
reserva antes da oferta, e as duas esperavam uma pela outra. Quem a chamou repete.

## A soma

`stock_pontos_conferir` corre no fim da transaccao: um artigo repartido cujo total, ou cujo reservado,
nao seja a soma dos pontos nao se grava. Apanha um `UPDATE` directo na `offer_terms` e **uma imagem do
COM anterior a esta, que reserva sem dizer o ponto**: antes de voltar atras com a imagem, os artigos
repartidos voltam a um so total (`docs/evidencia/KAM-391.md`).

## O `downgrade`

Os totais ficam, e perde-se em que ponto estava cada unidade. As partes da mesma linha juntam-se numa so
reserva, com a soma, porque a unicidade da `0046` nao aceita duas.
"""

from __future__ import annotations

from alembic import op

import rls

revision = "0148"
down_revision = "0143"
branch_labels = None
depends_on = None
# So acrescenta: sem pontos declarados, a versao anterior reserva, liberta e consome como antes.
fase = "expand"

PONTOS = "platform.stock_points"
NIVEIS = "platform.stock_levels"
RESERVAS = "platform.stock_reservations"
OFERTAS = "platform.offer_terms"
LINHA_VIVA = "stock_reservations_linha_viva_uq"
REPARTIR = "platform.stock_repartir(text, uuid[], bigint[])"

#: O nome de um ponto. O da `0110`.
_NOME_24 = "[0-9A-Za-zÀ-ÖØ-öø-ÿ][0-9A-Za-zÀ-ÖØ-öø-ÿ .''’()ºª&-]{0,23}"
_NUNCA_NO_NOME = "  | $|([0-9][^0-9]*){6}"

INSERT_DA_APP = ("tenant_id", "nome", "levantamento_ponto_id", "activo", "actor_type", "actor_id")
UPDATE_DA_APP = ("nome", "levantamento_ponto_id", "activo", "actor_type", "actor_id")

ANTES_DE_DECLARAR = "          RETURN QUERY\n            UPDATE platform.offer_terms o"
#: Um artigo repartido nao aceita outro total. Com menos de dois pontos activos volta a um so.
SO_UM_TOTAL = """          PERFORM pg_advisory_xact_lock(hashtextextended('stock_points:' || v_tenant::text, 0));
          PERFORM 1 FROM platform.offer_terms o
            WHERE o.tenant_id = v_tenant AND o.sku = p_sku AND o.deleted_at IS NULL FOR UPDATE;
          IF EXISTS (SELECT 1 FROM platform.stock_levels n WHERE n.tenant_id = v_tenant AND n.sku = p_sku) THEN
            IF (SELECT count(*) FROM platform.stock_points p WHERE p.tenant_id = v_tenant AND p.activo) < 2 THEN
              PERFORM platform.stock_repartir(p_sku, '{}'::uuid[], '{}'::bigint[]);
            ELSIF p_quantidade IS DISTINCT FROM (
              SELECT o.stock_quantidade FROM platform.offer_terms o WHERE o.tenant_id = v_tenant AND o.sku = p_sku
            ) THEN
              RAISE EXCEPTION 'stock_declarar: o artigo esta repartido por pontos'
                USING ERRCODE = 'check_violation', CONSTRAINT = 'stock_levels_repartido';
            END IF;
          END IF;
"""


def upgrade() -> None:
    _pontos()
    _niveis()
    _reserva()
    _repartir()
    _trocar("platform.stock_declarar(text, bigint)", ANTES_DE_DECLARAR, f"{SO_UM_TOTAL}{ANTES_DE_DECLARAR}")
    _conferir()


def _pontos() -> None:
    op.execute(
        f"""
        CREATE TABLE {PONTOS} (
          id                    uuid NOT NULL DEFAULT gen_random_uuid(),
          tenant_id             uuid NOT NULL
                                CONSTRAINT stock_points_tenant_fk REFERENCES platform.tenants (id),
          nome                  text NOT NULL
                                CONSTRAINT stock_points_nome_ck
                                CHECK (nome ~ '^{_NOME_24}$' AND nome !~ '{_NUNCA_NO_NOME}'),
          -- Nulo: um armazem, de onde so se entrega.
          levantamento_ponto_id uuid,
          activo                boolean NOT NULL DEFAULT true,
          versao                integer NOT NULL DEFAULT 1
                                CONSTRAINT stock_points_versao_ck CHECK (versao >= 1),
          actor_type            text NOT NULL
                                CONSTRAINT stock_points_actor_type_ck
                                CHECK (actor_type IN ('owner', 'staff', 'system')),
          actor_id              text NOT NULL
                                CONSTRAINT stock_points_actor_id_ck
                                CHECK (actor_id ~ '^[A-Za-z0-9][A-Za-z0-9_.:=/+-]{{0,119}}$'
                                       AND actor_id !~ '^[0-9]+$'),
          criado_at             timestamptz NOT NULL DEFAULT now(),
          atualizado_at         timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT stock_points_pkey PRIMARY KEY (id),
          CONSTRAINT stock_points_tenant_id_uq UNIQUE (tenant_id, id),
          CONSTRAINT stock_points_levantamento_do_mesmo_tenant_fk
            FOREIGN KEY (tenant_id, levantamento_ponto_id) REFERENCES platform.pickup_points (tenant_id, id)
        )
        """
    )
    op.execute(f"CREATE UNIQUE INDEX stock_points_nome_uq ON {PONTOS} (tenant_id, lower(nome)) WHERE activo")
    op.execute(
        f"CREATE UNIQUE INDEX stock_points_levantamento_uq ON {PONTOS} (tenant_id, levantamento_ponto_id) WHERE activo"
    )
    op.execute(
        f"COMMENT ON TABLE {PONTOS} IS "
        "'Os sitios onde a loja tem stock (KAM-391): um armazem, ou a loja de um ponto de levantamento. Ate dez "
        "activos; nao se apagam, desligam-se, e so sem stock.'"
    )
    op.execute(
        """
        CREATE FUNCTION platform.stock_points_guardar()
          RETURNS trigger
          LANGUAGE plpgsql
          SET search_path = pg_catalog, platform
        AS $$
        BEGIN
          PERFORM pg_advisory_xact_lock(hashtextextended('stock_points:' || NEW.tenant_id::text, 0));
          IF TG_OP = 'UPDATE' THEN
            NEW.versao := OLD.versao + 1;
            NEW.atualizado_at := now();
            IF OLD.activo AND NOT NEW.activo AND EXISTS (
              -- Um artigo arquivado ja nao se vende nem se reparte, e prendia o ponto para sempre.
              SELECT 1 FROM platform.stock_levels n
                JOIN platform.offer_terms o ON o.tenant_id = n.tenant_id AND o.sku = n.sku
               WHERE n.tenant_id = NEW.tenant_id AND n.ponto_id = NEW.id AND n.quantidade > 0
                 AND o.deleted_at IS NULL AND o.estado <> 'arquivado'
            ) THEN
              RAISE EXCEPTION 'stock_points: o ponto ainda tem stock'
                USING ERRCODE = 'check_violation', CONSTRAINT = 'stock_points_com_stock';
            END IF;
          END IF;
          IF NEW.activo AND (
            SELECT count(*) FROM platform.stock_points p
             WHERE p.tenant_id = NEW.tenant_id AND p.activo AND p.id <> NEW.id
          ) >= 10 THEN
            RAISE EXCEPTION 'stock_points: a loja ja tem dez pontos de stock activos'
              USING ERRCODE = 'check_violation', CONSTRAINT = 'stock_points_dez_activos';
          END IF;
          RETURN NEW;
        END;
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION platform.stock_points_guardar() FROM PUBLIC")
    op.execute(
        f"CREATE TRIGGER stock_points_guardado BEFORE INSERT OR UPDATE ON {PONTOS} "
        "FOR EACH ROW EXECUTE FUNCTION platform.stock_points_guardar()"
    )
    op.execute(f"ALTER TABLE {PONTOS} ENABLE ALWAYS TRIGGER stock_points_guardado")
    # A auditoria da `0110`: cada escrita da aplicacao deixa uma linha, com o actor dela.
    op.execute(
        """
        CREATE FUNCTION platform.stock_points_auditar()
          RETURNS trigger
          LANGUAGE plpgsql
          SET search_path = pg_catalog, platform
        AS $$
        BEGIN
          IF (SELECT r.rolsuper FROM pg_catalog.pg_roles r WHERE r.rolname = current_user) THEN
            RETURN NULL;
          END IF;
          PERFORM platform.audit_append(
            NEW.tenant_id, NEW.actor_type, NEW.actor_id, 'settings.update', 'stock_points',
            NEW.id::text || ':' || NEW.versao::text, NULL,
            sha256(convert_to(
              concat_ws(chr(31), NEW.id::text, NEW.versao::text, NEW.nome,
                        coalesce(NEW.levantamento_ponto_id::text, ''), NEW.activo::text),
              'UTF8')));
          RETURN NULL;
        END;
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION platform.stock_points_auditar() FROM PUBLIC")
    op.execute(
        f"CREATE TRIGGER stock_points_auditado AFTER INSERT OR UPDATE ON {PONTOS} "
        "FOR EACH ROW EXECUTE FUNCTION platform.stock_points_auditar()"
    )
    op.execute(f"ALTER TABLE {PONTOS} ENABLE ALWAYS TRIGGER stock_points_auditado")
    rls.enable_tenant_rls("stock_points")
    op.execute(f"REVOKE ALL ON {PONTOS} FROM PUBLIC")
    op.execute(
        f"GRANT SELECT, INSERT ({', '.join(INSERT_DA_APP)}), UPDATE ({', '.join(UPDATE_DA_APP)}) "
        f"ON {PONTOS} TO kamba_app"
    )


def _niveis() -> None:
    op.execute(
        f"""
        CREATE TABLE {NIVEIS} (
          tenant_id     uuid NOT NULL CONSTRAINT stock_levels_tenant_fk REFERENCES platform.tenants (id),
          sku           text NOT NULL,
          ponto_id      uuid NOT NULL,
          quantidade    bigint NOT NULL CONSTRAINT stock_levels_quantidade_ck CHECK (quantidade >= 0),
          reservada     bigint NOT NULL DEFAULT 0
                        CONSTRAINT stock_levels_reservada_ck CHECK (reservada >= 0),
          atualizado_at timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT stock_levels_pkey PRIMARY KEY (tenant_id, sku, ponto_id),
          CONSTRAINT stock_levels_oferta_fk
            FOREIGN KEY (tenant_id, sku) REFERENCES platform.offer_terms (tenant_id, sku),
          CONSTRAINT stock_levels_ponto_do_mesmo_tenant_fk
            FOREIGN KEY (tenant_id, ponto_id) REFERENCES platform.stock_points (tenant_id, id),
          CONSTRAINT stock_levels_nao_sobrevende_ck CHECK (reservada <= quantidade)
        )
        """
    )
    op.execute(f"CREATE INDEX stock_levels_ponto_idx ON {NIVEIS} (tenant_id, ponto_id)")
    op.execute(
        f"COMMENT ON TABLE {NIVEIS} IS "
        "'Quanto ha e quanto esta reservado de um artigo em cada ponto de stock (KAM-391). A soma e a "
        "stock_quantidade e a stock_reservada da offer_terms. Sem linhas, o artigo nao esta repartido.'"
    )
    rls.enable_tenant_rls("stock_levels")
    op.execute(f"REVOKE ALL ON {NIVEIS} FROM PUBLIC")
    # A quantidade e das funcoes, como na `offer_terms`; o reservado move-o o gatilho da reserva,
    # que corre com o papel de quem reserva ou liberta.
    op.execute(f"GRANT SELECT, UPDATE (reservada, atualizado_at) ON {NIVEIS} TO kamba_app")
    op.execute(f"GRANT SELECT, UPDATE (reservada, atualizado_at) ON {NIVEIS} TO kamba_batch")


def _reserva() -> None:
    op.execute(
        f"""
        ALTER TABLE {RESERVAS}
          ADD COLUMN ponto_id uuid,
          ADD COLUMN parte smallint NOT NULL DEFAULT 0
            CONSTRAINT stock_reservations_parte_ck CHECK (parte BETWEEN 0 AND 9),
          ADD CONSTRAINT stock_reservations_ponto_do_mesmo_tenant_fk
            FOREIGN KEY (tenant_id, ponto_id) REFERENCES platform.stock_points (tenant_id, id)
        """
    )
    op.execute(
        f"COMMENT ON COLUMN {RESERVAS}.ponto_id IS "
        "'De que ponto de stock sai (KAM-391). Nulo se o artigo nao esta repartido.'"
    )
    op.execute(
        f"COMMENT ON COLUMN {RESERVAS}.parte IS "
        "'A ordem desta reserva entre as da mesma linha: uma linha pode sair de mais do que um ponto (KAM-391).'"
    )
    op.execute(f"DROP INDEX platform.{LINHA_VIVA}")
    # A mesma reserva pedida outra vez comeca na parte 0 e continua a chocar aqui.
    op.execute(
        f"CREATE UNIQUE INDEX {LINHA_VIVA} ON {RESERVAS} (tenant_id, order_id, line_no, parte) "
        "WHERE estado <> 'libertada'"
    )
    op.execute(
        """
        CREATE FUNCTION platform.stock_reserva_no_ponto()
          RETURNS trigger
          LANGUAGE plpgsql
          SET search_path = pg_catalog, platform
        AS $$
        BEGIN
          IF TG_OP = 'UPDATE' AND NEW.estado = OLD.estado THEN
            RETURN NULL;
          END IF;
          -- A oferta primeiro, como toda a gente. Ver a nota da revisao.
          PERFORM 1 FROM platform.offer_terms o
            WHERE o.tenant_id = NEW.tenant_id AND o.sku = NEW.sku FOR NO KEY UPDATE;
          IF NEW.estado = 'ativa' THEN
            UPDATE platform.stock_levels
               SET reservada = reservada + NEW.qty, atualizado_at = clock_timestamp()
             WHERE tenant_id = NEW.tenant_id AND sku = NEW.sku AND ponto_id = NEW.ponto_id
               AND quantidade - reservada >= NEW.qty;
          ELSIF NEW.estado = 'libertada' THEN
            UPDATE platform.stock_levels
               SET reservada = reservada - NEW.qty, atualizado_at = clock_timestamp()
             WHERE tenant_id = NEW.tenant_id AND sku = NEW.sku AND ponto_id = NEW.ponto_id;
          ELSE
            UPDATE platform.stock_levels
               SET quantidade = quantidade - NEW.qty, reservada = reservada - NEW.qty,
                   atualizado_at = clock_timestamp()
             WHERE tenant_id = NEW.tenant_id AND sku = NEW.sku AND ponto_id = NEW.ponto_id;
          END IF;
          IF NOT FOUND THEN
            RAISE EXCEPTION 'stock_reservations: o ponto nao tem % unidades livres do artigo', NEW.qty
              USING ERRCODE = 'check_violation', CONSTRAINT = 'stock_levels_nao_sobrevende_ck';
          END IF;
          RETURN NULL;
        END;
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION platform.stock_reserva_no_ponto() FROM PUBLIC")
    op.execute(
        f"CREATE TRIGGER stock_reserva_no_ponto AFTER INSERT OR UPDATE OF estado ON {RESERVAS} "
        "FOR EACH ROW WHEN (NEW.ponto_id IS NOT NULL) EXECUTE FUNCTION platform.stock_reserva_no_ponto()"
    )


def _repartir() -> None:
    op.execute(
        """
        CREATE FUNCTION platform.stock_repartir(p_sku text, p_pontos uuid[], p_quantidades bigint[])
          RETURNS SETOF platform.offer_terms
          LANGUAGE plpgsql SECURITY DEFINER
          SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_tenant uuid;
          v_reserva record;
          v_ponto uuid;
        BEGIN
          v_tenant := nullif(current_setting('app.tenant_id', true), '')::uuid;
          IF v_tenant IS NULL THEN
            RAISE EXCEPTION 'stock_repartir: sem app.tenant_id; a funcao so escreve no tenant do contexto (KAM-391)'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF p_pontos IS NULL OR p_quantidades IS NULL OR cardinality(p_pontos) <> cardinality(p_quantidades)
             OR array_position(p_pontos, NULL) IS NOT NULL OR array_position(p_quantidades, NULL) IS NOT NULL THEN
            RAISE EXCEPTION 'stock_repartir: um ponto sem quantidade, ou uma quantidade sem ponto'
              USING ERRCODE = 'null_value_not_allowed';
          END IF;
          PERFORM pg_advisory_xact_lock(hashtextextended('stock_points:' || v_tenant::text, 0));
          PERFORM 1 FROM platform.offer_terms o
            WHERE o.tenant_id = v_tenant AND o.sku = p_sku AND o.deleted_at IS NULL FOR UPDATE;
          IF NOT FOUND THEN
            RETURN;
          END IF;
          PERFORM 1 FROM platform.stock_reservations r
            WHERE r.tenant_id = v_tenant AND r.sku = p_sku AND r.estado = 'ativa' FOR UPDATE NOWAIT;

          IF cardinality(p_pontos) = 0 THEN
            UPDATE platform.stock_reservations SET ponto_id = NULL
             WHERE tenant_id = v_tenant AND sku = p_sku AND estado = 'ativa' AND ponto_id IS NOT NULL;
            DELETE FROM platform.stock_levels WHERE tenant_id = v_tenant AND sku = p_sku;
            RETURN QUERY SELECT o.* FROM platform.offer_terms o WHERE o.tenant_id = v_tenant AND o.sku = p_sku;
            RETURN;
          END IF;

          IF (SELECT count(*) FROM platform.stock_points p WHERE p.tenant_id = v_tenant AND p.activo) < 2
             OR (SELECT count(*) FROM platform.stock_points p
                  WHERE p.tenant_id = v_tenant AND p.activo AND p.id = ANY (p_pontos)) <> cardinality(p_pontos) THEN
            RAISE EXCEPTION 'stock_repartir: so se reparte por pontos activos, e com dois ou mais na loja'
              USING ERRCODE = 'check_violation', CONSTRAINT = 'stock_levels_ponto_activo';
          END IF;

          -- Sem isto a soma so falhava no fim da transaccao, e o dono nao sabia porque.
          IF (SELECT coalesce(sum(r.qty), 0) FROM platform.stock_reservations r
               WHERE r.tenant_id = v_tenant AND r.sku = p_sku AND r.estado = 'ativa')
             IS DISTINCT FROM (SELECT o.stock_reservada FROM platform.offer_terms o
                                WHERE o.tenant_id = v_tenant AND o.sku = p_sku)::numeric THEN
            RAISE EXCEPTION 'stock_repartir: o reservado do artigo nao e o das encomendas dele'
              USING ERRCODE = 'check_violation', CONSTRAINT = 'stock_levels_reservas_divergem';
          END IF;

          UPDATE platform.stock_levels SET quantidade = 0, atualizado_at = clock_timestamp()
           WHERE tenant_id = v_tenant AND sku = p_sku AND ponto_id <> ALL (p_pontos) AND quantidade > 0;
          INSERT INTO platform.stock_levels (tenant_id, sku, ponto_id, quantidade)
          SELECT v_tenant, p_sku, x.ponto, x.quantidade
            FROM unnest(p_pontos, p_quantidades) AS x (ponto, quantidade)
          ON CONFLICT (tenant_id, sku, ponto_id)
            DO UPDATE SET quantidade = EXCLUDED.quantidade, atualizado_at = clock_timestamp();

          -- As que se reservaram antes de haver pontos. Uma que se levanta num ponto com stock proprio
          -- so pode sair dele. As outras, das maiores para as menores, vao para o ponto onde sobra menos.
          -- shortcut: nao se tentam todas as combinacoes nem se parte uma reserva; reve-se se um dono
          -- ouvir `encomenda_por_caber` com unidades que chegavam.
          FOR v_reserva IN
            SELECT r.id, r.qty, p.id AS so_deste
              FROM platform.stock_reservations r
              JOIN platform.orders_mirror o ON o.tenant_id = r.tenant_id AND o.id = r.order_id
              LEFT JOIN platform.stock_points p ON p.tenant_id = r.tenant_id AND p.activo
                    AND p.levantamento_ponto_id = o.levantamento_ponto_id
             WHERE r.tenant_id = v_tenant AND r.sku = p_sku AND r.estado = 'ativa' AND r.ponto_id IS NULL
             ORDER BY (p.id IS NULL), r.qty DESC, r.id
          LOOP
            UPDATE platform.stock_levels n
               SET reservada = n.reservada + v_reserva.qty
             WHERE n.tenant_id = v_tenant AND n.sku = p_sku AND n.ponto_id = (
                     SELECT m.ponto_id FROM platform.stock_levels m
                      WHERE m.tenant_id = v_tenant AND m.sku = p_sku
                        AND m.quantidade - m.reservada >= v_reserva.qty
                        AND (v_reserva.so_deste IS NULL OR m.ponto_id = v_reserva.so_deste)
                      ORDER BY m.quantidade - m.reservada, m.ponto_id
                      LIMIT 1)
            RETURNING n.ponto_id INTO v_ponto;
            IF NOT FOUND THEN
              RAISE EXCEPTION 'stock_repartir: uma encomenda por pagar nao cabe em nenhum ponto'
                USING ERRCODE = 'check_violation', CONSTRAINT = 'stock_levels_reservas_por_caber';
            END IF;
            UPDATE platform.stock_reservations SET ponto_id = v_ponto
             WHERE tenant_id = v_tenant AND id = v_reserva.id;
          END LOOP;

          RETURN QUERY
            UPDATE platform.offer_terms o
               SET stock_quantidade = (SELECT sum(n.quantidade)::bigint FROM platform.stock_levels n
                                        WHERE n.tenant_id = v_tenant AND n.sku = p_sku),
                   atualizado_at = clock_timestamp()
             WHERE o.tenant_id = v_tenant AND o.sku = p_sku
            RETURNING o.*;
        END
        $func$
        """
    )
    op.execute(
        f"""
        COMMENT ON FUNCTION {REPARTIR} IS
        'O dono diz quanto ha de um artigo em cada ponto de stock, tudo de uma vez, e o total passa a ser a
         soma (KAM-391). Sem pontos, volta a um so total. SECURITY DEFINER porque o kamba_app nao escreve a
         quantidade; o FORCE prende o dono ao tenant do contexto.'
        """
    )
    op.execute(f"REVOKE ALL ON FUNCTION {REPARTIR} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {REPARTIR} TO kamba_app")


def _conferir() -> None:
    op.execute(
        """
        CREATE FUNCTION platform.stock_pontos_conferir()
          RETURNS trigger
          LANGUAGE plpgsql
          SET search_path = pg_catalog, platform
        AS $$
        DECLARE
          v_tenant uuid := coalesce(NEW.tenant_id, OLD.tenant_id);
          v_sku text := coalesce(NEW.sku, OLD.sku);
        BEGIN
          IF EXISTS (
            SELECT 1
              FROM (SELECT count(*) AS pontos, sum(n.quantidade) AS quantidade, sum(n.reservada) AS reservada
                      FROM platform.stock_levels n WHERE n.tenant_id = v_tenant AND n.sku = v_sku) s
              JOIN platform.offer_terms o ON o.tenant_id = v_tenant AND o.sku = v_sku
             WHERE s.pontos > 0
               AND (s.quantidade, s.reservada) IS DISTINCT FROM (o.stock_quantidade, o.stock_reservada)
          ) THEN
            RAISE EXCEPTION 'stock_levels: o total do artigo nao e a soma dos pontos'
              USING ERRCODE = 'check_violation', CONSTRAINT = 'stock_levels_soma';
          END IF;
          RETURN NULL;
        END;
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION platform.stock_pontos_conferir() FROM PUBLIC")
    op.execute(
        f"CREATE CONSTRAINT TRIGGER stock_levels_soma AFTER INSERT OR UPDATE OR DELETE ON {NIVEIS} "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION platform.stock_pontos_conferir()"
    )
    op.execute(
        f"CREATE CONSTRAINT TRIGGER offer_terms_soma_dos_pontos AFTER UPDATE ON {OFERTAS} "
        "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
        "WHEN (OLD.stock_quantidade IS DISTINCT FROM NEW.stock_quantidade "
        "OR OLD.stock_reservada IS DISTINCT FROM NEW.stock_reservada) "
        "EXECUTE FUNCTION platform.stock_pontos_conferir()"
    )


def _trocar(funcao: str, antes: str, depois: str) -> None:
    """A da `0129`: troca uma linha no corpo que a base tem, e falha se nao a encontrar uma so vez."""
    op.execute(
        f"""
        DO $troca$
        DECLARE
          v_corpo text := pg_get_functiondef('{funcao}'::regprocedure);
          v_antes text := $a${antes}$a$;
        BEGIN
          IF (length(v_corpo) - length(replace(v_corpo, v_antes, ''))) <> length(v_antes) THEN
            RAISE EXCEPTION 'a {funcao} nao tem uma, e uma so, linha para trocar';
          END IF;
          EXECUTE replace(v_corpo, v_antes, $d${depois}$d$);
        END $troca$
        """
    )


def downgrade() -> None:
    op.execute(f"DROP TRIGGER offer_terms_soma_dos_pontos ON {OFERTAS}")
    op.execute(f"DROP TRIGGER stock_reserva_no_ponto ON {RESERVAS}")
    _trocar("platform.stock_declarar(text, bigint)", f"{SO_UM_TOTAL}{ANTES_DE_DECLARAR}", ANTES_DE_DECLARAR)
    op.execute(f"REVOKE ALL ON FUNCTION {REPARTIR} FROM kamba_app")
    op.execute(f"DROP FUNCTION {REPARTIR}")
    # A nota do `_contar` da `0046`: sem suspender o `FORCE`, o dono da tabela le zero linhas.
    op.execute(f"ALTER TABLE {RESERVAS} NO FORCE ROW LEVEL SECURITY")
    op.execute(
        f"""
        WITH linhas AS (
          SELECT tenant_id, order_id, line_no, min(parte) AS fica, sum(qty) AS qty
            FROM {RESERVAS} WHERE estado <> 'libertada'
           GROUP BY tenant_id, order_id, line_no HAVING count(*) > 1
        ), apagadas AS (
          DELETE FROM {RESERVAS} r USING linhas l
           WHERE (r.tenant_id, r.order_id, r.line_no) = (l.tenant_id, l.order_id, l.line_no)
             AND r.estado <> 'libertada' AND r.parte > l.fica
        )
        UPDATE {RESERVAS} r SET qty = l.qty FROM linhas l
         WHERE (r.tenant_id, r.order_id, r.line_no) = (l.tenant_id, l.order_id, l.line_no)
           AND r.estado <> 'libertada' AND r.parte = l.fica
        """
    )
    op.execute(f"ALTER TABLE {RESERVAS} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP INDEX platform.{LINHA_VIVA}")
    op.execute(f"ALTER TABLE {RESERVAS} DROP COLUMN ponto_id, DROP COLUMN parte")
    op.execute(
        f"CREATE UNIQUE INDEX {LINHA_VIVA} ON {RESERVAS} (tenant_id, order_id, line_no) WHERE estado <> 'libertada'"
    )
    for tabela in ("stock_levels", "stock_points"):
        rls.disable_tenant_rls(tabela)
        op.execute(f"DROP TABLE platform.{tabela}")
    for funcao in ("stock_pontos_conferir", "stock_reserva_no_ponto", "stock_points_auditar", "stock_points_guardar"):
        op.execute(f"DROP FUNCTION platform.{funcao}()")
