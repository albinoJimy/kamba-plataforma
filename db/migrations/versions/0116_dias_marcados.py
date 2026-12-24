"""Dias marcados num ponto de levantamento: a coluna dias_marcados (KAM-474).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

O horario da `0110` so conhece dias da semana, e a conversa prometeu levantar no
dia de Natal. O dono marca aqui os dias em que a loja fecha ou abre a outras horas.

## A forma

Um texto por periodo, `AAAA-MM-DD/AAAA-MM-DD=horas`, com o primeiro e o ultimo dia,
os dois contados, na data de Luanda. As horas sao as de um dia do `horario`: vazias,
a loja fecha. O dia marcado vale mais do que o dia da semana, tambem para abrir.

```text
2026-12-24/2026-12-24=08:00-12:00     a vespera, so de manha
2026-12-25/2026-12-25=                fechado
```

O `CHECK` confere a forma e os quarenta periodos; o `pickup_points_dias_guardar`, o que
uma expressao regular nao ve: datas que existem, ate 60 dias por periodo, os periodos
por ordem e sem dias em comum, e as horas por ordem.

Um periodo passado nao se apaga sozinho: quem le salta-o, e a gravacao seguinte tira-o.

## Porque numa coluna e nao numa tabela

A RLS, a versao, a auditoria, a exportacao e o encerramento da conta sao os do ponto, e
quem le o horario le os dias na mesma linha. O `pickup_points_auditar` passa a contar
com eles no resumo que deixa no `audit_log`.

## O `downgrade`

Larga a coluna, e os dias perdem-se: a conversa volta a prometer um feriado. **Desliga-se
antes** a `KAMBA_PONTOS_DE_LEVANTAMENTO`.
"""

from __future__ import annotations

from alembic import op

revision = "0116"
down_revision = "0115"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao le nem escreve a coluna.
fase = "expand"

TABELA = "platform.pickup_points"

#: O dia da `0110`: um ou dois periodos `HH:MM-HH:MM`, ou nada.
_DIA = (
    "(([01][0-9]|2[0-3]):[0-5][0-9]-(([01][0-9]|2[0-3]):[0-5][0-9]|24:00)"
    "(,([01][0-9]|2[0-3]):[0-5][0-9]-(([01][0-9]|2[0-3]):[0-5][0-9]|24:00))?)?"
)
_DATA = "20[0-9]{2}-[01][0-9]-[0-3][0-9]"


def upgrade() -> None:
    op.execute(
        f"""
        ALTER TABLE {TABELA}
          ADD COLUMN dias_marcados text[] NOT NULL DEFAULT '{{}}'
          CONSTRAINT pickup_points_dias_marcados_ck
          CHECK (cardinality(dias_marcados) <= 40
                 AND array_position(dias_marcados, NULL) IS NULL
                 AND array_to_string(dias_marcados, ';') ~ '^({_DATA}/{_DATA}={_DIA}(;{_DATA}/{_DATA}={_DIA})*)?$')
        """
    )
    op.execute(
        f"COMMENT ON COLUMN {TABELA}.dias_marcados IS "
        "'Dias em que a loja fecha ou abre a outras horas (KAM-474): AAAA-MM-DD/AAAA-MM-DD=horas, na data de "
        "Luanda, por ordem e sem dias em comum. Sem horas, fechado. Vale mais do que o horario da semana.'"
    )
    op.execute(
        """
        CREATE FUNCTION platform.pickup_points_dias_guardar()
          RETURNS trigger
          LANGUAGE plpgsql
          SET search_path = pg_catalog, platform
        AS $$
        DECLARE
          periodo text;
          de date;
          ate date;
          anterior date;
          horas text[];
          i integer;
        BEGIN
          FOREACH periodo IN ARRAY NEW.dias_marcados LOOP
            BEGIN
              de := split_part(split_part(periodo, '=', 1), '/', 1)::date;
              ate := split_part(split_part(periodo, '=', 1), '/', 2)::date;
            EXCEPTION WHEN data_exception THEN
              RAISE EXCEPTION 'pickup_points: um dia marcado nao existe no calendario'
                USING ERRCODE = 'check_violation', CONSTRAINT = 'pickup_points_dias_marcados_data';
            END;
            IF ate < de OR ate - de >= 60 OR de <= anterior THEN
              RAISE EXCEPTION 'pickup_points: periodo ao contrario, longo demais, ou com dias de outro'
                USING ERRCODE = 'check_violation', CONSTRAINT = 'pickup_points_dias_marcados_ordem';
            END IF;
            anterior := ate;
            horas := string_to_array(replace(split_part(periodo, '=', 2), ',', '-'), '-');
            FOR i IN 2 .. coalesce(cardinality(horas), 0) LOOP
              IF horas[i] COLLATE "C" <= horas[i - 1] COLLATE "C" THEN
                RAISE EXCEPTION 'pickup_points: as horas de um dia marcado nao estao por ordem'
                  USING ERRCODE = 'check_violation', CONSTRAINT = 'pickup_points_dias_marcados_horas';
              END IF;
            END LOOP;
          END LOOP;
          RETURN NEW;
        END;
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION platform.pickup_points_dias_guardar() FROM PUBLIC")
    op.execute(
        f"""
        CREATE TRIGGER pickup_points_dias_guardados
          BEFORE INSERT OR UPDATE ON {TABELA}
          FOR EACH ROW EXECUTE FUNCTION platform.pickup_points_dias_guardar()
        """
    )
    op.execute(f"ALTER TABLE {TABELA} ENABLE ALWAYS TRIGGER pickup_points_dias_guardados")
    op.execute(f"GRANT INSERT (dias_marcados), UPDATE (dias_marcados) ON {TABELA} TO kamba_app")
    _auditar(", array_to_string(NEW.dias_marcados, ';')")


def _auditar(dias: str) -> None:
    """O `pickup_points_auditar` da `0110`, com os dias marcados no resumo, ou sem eles."""
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION platform.pickup_points_auditar()
          RETURNS trigger
          LANGUAGE plpgsql
          SET search_path = pg_catalog, platform
        AS $$
        BEGIN
          IF (SELECT r.rolsuper FROM pg_catalog.pg_roles r WHERE r.rolname = current_user) THEN
            RETURN NULL;
          END IF;
          PERFORM platform.audit_append(
            NEW.tenant_id, NEW.actor_type, NEW.actor_id, 'settings.update', 'pickup_points',
            NEW.id::text || ':' || NEW.versao::text, NULL,
            sha256(convert_to(
              concat_ws(chr(31), NEW.id::text, NEW.versao::text, NEW.nome, NEW.endereco,
                        coalesce(NEW.contacto_publico, ''), array_to_string(NEW.horario, ';'),
                        NEW.preparacao_min::text, NEW.activo::text{dias}),
              'UTF8')));
          RETURN NULL;
        END;
        $$
        """
    )


def downgrade() -> None:
    _auditar("")
    op.execute(f"DROP TRIGGER pickup_points_dias_guardados ON {TABELA}")
    op.execute("DROP FUNCTION platform.pickup_points_dias_guardar()")
    op.execute(f"ALTER TABLE {TABELA} DROP COLUMN dias_marcados")
