"""Pontos de levantamento da loja: a tabela pickup_points e o ponto na encomenda (KAM-397).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## A tabela

Uma linha por sitio onde o cliente levanta: o nome (24 caracteres, o titulo de
uma linha de lista do WhatsApp), o endereco publico, o contacto publico se o
houver, o horario e o tempo de preparacao. **Dez activos por loja**, contados sob
tranca, e dois nomes activos iguais nao entram. Um ponto nao se apaga,
desliga-se: ha encomendas que o apontam. Tudo isto e a forma da `0109`.

## O horario

Sete textos, de segunda a domingo: vazio e fechado, senao um ou dois intervalos
(`08:00-12:30,14:00-18:00`), na hora de Luanda. A forma confere-a o `CHECK`; a
ordem das horas, o `pickup_points_guardar`. Um intervalo nao passa da meia-noite.

O `preparacao_min` sao minutos **com a loja aberta**: fora do horario, a conta
comeca na abertura.

## O endereco e publico

E o da loja, que o dono escreve para os clientes lerem, e nunca o de uma pessoa.
O `CHECK` recusa nove digitos (um telefone tem o campo dele), moeda e o que
parece um endereco de Internet: sai tal e qual numa mensagem ao cliente.

## O ponto na encomenda

A `orders_mirror` guarda o ponto e o nome dele nesse dia. **O endereco e o
horario nao se copiam**: quem os mostra le os de agora, porque um horario que a
loja mudou e o que serve a quem vai la. Entram no `INSERT` da encomenda, o
`kamba_app` nao tem `UPDATE` neles, e a FK e composta com o `tenant_id`.

## A auditoria e o `downgrade`

Como na `0109`: cada escrita da aplicacao deixa uma linha `settings.update`, e a
descida **recusa** se ja ha encomendas com ponto.
"""

from __future__ import annotations

from alembic import op

import rls

revision = "0110"
down_revision = "0109"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao conhece a tabela nem as colunas.
fase = "expand"

TABELA = "platform.pickup_points"
ENCOMENDAS = "platform.orders_mirror"

#: Um nome de ate 24 caracteres, que comeca por letra ou digito. O da `0109`.
_NOME_24 = "[0-9A-Za-zÀ-ÖØ-öø-ÿ][0-9A-Za-zÀ-ÖØ-öø-ÿ .''’()ºª&-]{0,23}"
_NUNCA_NO_NOME = "  | $|([0-9][^0-9]*){6}"
#: O endereco leva tambem a virgula e a barra.
_ENDERECO = "[0-9A-Za-zÀ-ÖØ-öø-ÿ][0-9A-Za-zÀ-ÖØ-öø-ÿ .,/''’()ºª&-]{4,119}"
#: Nove digitos, moeda, ou um ponto colado a uma letra dos dois lados («loja.ao»).
_NUNCA_NO_ENDERECO = (
    "  | $|([0-9][^0-9]*){9}|//|[[:alnum:]][.][a-z]"
    "|(^|[^[:alpha:]])(kz|kzs|akz|aoa|usd|eur|kwanzas?)([^[:alpha:]]|$)"
)
#: Um ou dois periodos `HH:MM-HH:MM`, ou nada. O fim pode ser `24:00`. Por extenso, para o
#: gate 3b ler a instrucao.
_DIA = (
    "(([01][0-9]|2[0-3]):[0-5][0-9]-(([01][0-9]|2[0-3]):[0-5][0-9]|24:00)"
    "(,([01][0-9]|2[0-3]):[0-5][0-9]-(([01][0-9]|2[0-3]):[0-5][0-9]|24:00))?)?"
)

INSERT_DA_APP = (
    "tenant_id", "nome", "endereco", "contacto_publico", "horario", "preparacao_min", "activo", "actor_type", "actor_id",
)
UPDATE_DA_APP = (
    "nome", "endereco", "contacto_publico", "horario", "preparacao_min", "activo", "actor_type", "actor_id",
)


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE {TABELA} (
          id               uuid NOT NULL DEFAULT gen_random_uuid(),
          tenant_id        uuid NOT NULL
                           CONSTRAINT pickup_points_tenant_fk REFERENCES platform.tenants (id),
          nome             text NOT NULL
                           CONSTRAINT pickup_points_nome_ck CHECK (nome ~ '^{_NOME_24}$' AND nome !~ '{_NUNCA_NO_NOME}'),
          endereco         text NOT NULL
                           CONSTRAINT pickup_points_endereco_ck
                           CHECK (endereco ~ '^{_ENDERECO}$' AND endereco !~* '{_NUNCA_NO_ENDERECO}'),
          contacto_publico text
                           CONSTRAINT pickup_points_contacto_publico_ck CHECK (contacto_publico ~ '^[+]244[29][0-9]{{8}}$'),
          horario          text[] NOT NULL
                           CONSTRAINT pickup_points_horario_ck
                           CHECK (cardinality(horario) = 7
                                  AND array_position(horario, NULL) IS NULL
                                  AND array_to_string(horario, ';') ~ '^{_DIA}(;{_DIA}){{6}}$'
                                  AND array_to_string(horario, '') <> ''),
          preparacao_min   integer NOT NULL
                           CONSTRAINT pickup_points_preparacao_ck CHECK (preparacao_min BETWEEN 0 AND 2880),
          activo           boolean NOT NULL DEFAULT true,
          versao           integer NOT NULL DEFAULT 1
                           CONSTRAINT pickup_points_versao_ck CHECK (versao >= 1),
          actor_type       text NOT NULL
                           CONSTRAINT pickup_points_actor_type_ck
                           CHECK (actor_type IN ('owner', 'staff', 'system')),
          actor_id         text NOT NULL
                           CONSTRAINT pickup_points_actor_id_ck
                           -- A forma da `0107`: nem e-mail nem telefone, que ficavam no `audit_log`.
                           CHECK (actor_id ~ '^[A-Za-z0-9][A-Za-z0-9_.:=/+-]{{0,119}}$'
                                  AND actor_id !~ '^[0-9]+$'),
          criado_at        timestamptz NOT NULL DEFAULT now(),
          atualizado_at    timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT pickup_points_pkey PRIMARY KEY (id),
          CONSTRAINT pickup_points_tenant_id_uq UNIQUE (tenant_id, id)
        )
        """
    )
    op.execute(
        f"CREATE UNIQUE INDEX pickup_points_nome_uq ON {TABELA} (tenant_id, lower(nome)) WHERE activo"
    )
    op.execute(
        f"COMMENT ON TABLE {TABELA} IS "
        "'Os sitios onde o cliente levanta a encomenda (KAM-397): endereco e contacto publicos da loja, "
        "horario por dia da semana (segunda a domingo, hora de Luanda) e minutos de preparacao com a loja "
        "aberta. Ate dez activos; nao se apagam, desligam-se. Nunca a morada de uma pessoa.'"
    )
    _guardar()
    _auditar()

    rls.enable_tenant_rls("pickup_points")
    op.execute(f"REVOKE ALL ON {TABELA} FROM PUBLIC")
    op.execute(
        f"GRANT SELECT, INSERT ({', '.join(INSERT_DA_APP)}), "
        f"UPDATE ({', '.join(UPDATE_DA_APP)}) ON {TABELA} TO kamba_app"
    )
    # A purga do encerramento tira o endereco e o contacto, e deixa a linha que as encomendas
    # apontam. O `id` e o `activo` sao do gatilho que conta os activos.
    op.execute(
        f"GRANT SELECT (tenant_id, id, activo), "
        f"UPDATE (endereco, contacto_publico, activo, actor_type, actor_id) ON {TABELA} TO kamba_batch"
    )
    _ponto_na_encomenda()


def _guardar() -> None:
    """Dez activos, as horas por ordem, e a versao contada pela base. `SECURITY INVOKER`."""
    op.execute(
        """
        CREATE FUNCTION platform.pickup_points_guardar()
          RETURNS trigger
          LANGUAGE plpgsql
          SET search_path = pg_catalog, platform
        AS $$
        DECLARE
          dia text;
          horas text[];
          i integer;
        BEGIN
          FOREACH dia IN ARRAY NEW.horario LOOP
            horas := string_to_array(replace(dia, ',', '-'), '-');
            FOR i IN 2 .. coalesce(cardinality(horas), 0) LOOP
              -- `HH:MM` compara-se como texto; o `C` tira a ordem do *locale* da base.
              IF horas[i] COLLATE "C" <= horas[i - 1] COLLATE "C" THEN
                RAISE EXCEPTION 'pickup_points: as horas de um dia nao estao por ordem'
                  USING ERRCODE = 'check_violation', CONSTRAINT = 'pickup_points_horario_ordem';
              END IF;
            END LOOP;
          END LOOP;
          PERFORM pg_advisory_xact_lock(hashtextextended('pickup_points:' || NEW.tenant_id::text, 0));
          IF TG_OP = 'UPDATE' THEN
            NEW.versao := OLD.versao + 1;
            NEW.atualizado_at := now();
          END IF;
          IF NEW.activo AND (
            SELECT count(*) FROM platform.pickup_points p
             WHERE p.tenant_id = NEW.tenant_id AND p.activo AND p.id <> NEW.id
          ) >= 10 THEN
            RAISE EXCEPTION 'pickup_points: a loja ja tem dez pontos activos'
              USING ERRCODE = 'check_violation', CONSTRAINT = 'pickup_points_dez_activos';
          END IF;
          RETURN NEW;
        END;
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION platform.pickup_points_guardar() FROM PUBLIC")
    op.execute(
        f"""
        CREATE TRIGGER pickup_points_guardado
          BEFORE INSERT OR UPDATE ON {TABELA}
          FOR EACH ROW EXECUTE FUNCTION platform.pickup_points_guardar()
        """
    )
    op.execute(f"ALTER TABLE {TABELA} ENABLE ALWAYS TRIGGER pickup_points_guardado")


def _auditar() -> None:
    """Cada escrita no `audit_log`, na mesma transaccao, com o actor da linha."""
    op.execute(
        """
        CREATE FUNCTION platform.pickup_points_auditar()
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
                        NEW.preparacao_min::text, NEW.activo::text),
              'UTF8')));
          RETURN NULL;
        END;
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION platform.pickup_points_auditar() FROM PUBLIC")
    op.execute(
        f"""
        CREATE TRIGGER pickup_points_auditado
          AFTER INSERT OR UPDATE ON {TABELA}
          FOR EACH ROW EXECUTE FUNCTION platform.pickup_points_auditar()
        """
    )
    op.execute(f"ALTER TABLE {TABELA} ENABLE ALWAYS TRIGGER pickup_points_auditado")


def _ponto_na_encomenda() -> None:
    """As duas colunas, no `INSERT` e em mais nenhum sitio: o `UPDATE` da app e coluna a coluna."""
    op.execute(
        f"""
        ALTER TABLE {ENCOMENDAS}
          ADD COLUMN levantamento_ponto_id uuid,
          ADD COLUMN levantamento_ponto_nome text,
          ADD CONSTRAINT orders_mirror_levantamento_ponto_ck
            -- Os dois juntos, e so numa encomenda para levantar.
            CHECK (CASE WHEN levantamento_ponto_id IS NULL
                        THEN levantamento_ponto_nome IS NULL
                        ELSE entrega_modo = 'levantamento' AND levantamento_ponto_nome IS NOT NULL
                             AND char_length(levantamento_ponto_nome) BETWEEN 1 AND 24 END),
          ADD CONSTRAINT orders_mirror_ponto_do_mesmo_tenant_fk
            FOREIGN KEY (tenant_id, levantamento_ponto_id) REFERENCES {TABELA} (tenant_id, id)
        """
    )
    op.execute(
        f"COMMENT ON COLUMN {ENCOMENDAS}.levantamento_ponto_id IS "
        "'Onde o cliente levanta (KAM-397). O endereco e o horario leem-se do ponto, os de agora.'"
    )


def downgrade() -> None:
    """Desce, e **recusa** se ha encomendas com ponto."""
    # Com o `FORCE`, o dono ve zero linhas e a guarda passava sempre (KAM-050).
    op.execute(f"ALTER TABLE {ENCOMENDAS} NO FORCE ROW LEVEL SECURITY")
    linhas = (
        op.get_bind()
        .exec_driver_sql(f"SELECT count(*) FROM {ENCOMENDAS} WHERE levantamento_ponto_id IS NOT NULL")
        .scalar_one()
    )
    op.execute(f"ALTER TABLE {ENCOMENDAS} FORCE ROW LEVEL SECURITY")
    if linhas:
        raise RuntimeError(
            f"downgrade da 0110 recusado: ha {linhas} encomenda(s) com ponto de levantamento, e sem as "
            "colunas ninguem sabe onde o cliente a vai buscar. Decida o que fazer a elas antes de descer."
        )
    op.execute(
        f"""
        ALTER TABLE {ENCOMENDAS}
          DROP CONSTRAINT orders_mirror_ponto_do_mesmo_tenant_fk,
          DROP CONSTRAINT orders_mirror_levantamento_ponto_ck,
          DROP COLUMN levantamento_ponto_nome,
          DROP COLUMN levantamento_ponto_id
        """
    )
    rls.disable_tenant_rls("pickup_points")
    op.execute(f"DROP TABLE {TABELA}")
    op.execute("DROP FUNCTION platform.pickup_points_auditar()")
    op.execute("DROP FUNCTION platform.pickup_points_guardar()")
