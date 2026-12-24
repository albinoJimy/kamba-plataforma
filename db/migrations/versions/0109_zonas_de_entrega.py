"""Zonas de entrega da loja: a tabela delivery_zones e a taxa na encomenda (KAM-396).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## A tabela

Uma linha por zona que a loja serve: o nome, a provincia, o municipio, os
bairros que cobre e o preco da entrega. **Sem bairros, a zona e o municipio
inteiro.** O nome e o de cada bairro cabem em 24 caracteres, que e o titulo de
uma linha de lista do WhatsApp.

**Dez activas por loja**, e nao dez linhas: uma zona nao se apaga, desliga-se,
porque ha encomendas que a apontam. O `delivery_zones_guardar` conta-as com uma
tranca por tenant; sem ela, dois pedidos ao mesmo tempo viam nove e entravam os
dois.

**Dois nomes activos iguais nao entram** (`delivery_zones_nome_uq`): o cliente
escolhe pelo nome. Aqui so se dobram as maiusculas; os acentos confere-os o COM.

## Nenhum texto livre a passar por nome

Estes nomes chegam ao cliente numa lista. O `CHECK` aceita letras latinas,
digitos, espacos e pontuacao de nome, e **recusa mais de cinco digitos** no mesmo
nome: um telefone nao passa por bairro. A virgula fica de fora, porque e ela que
separa os bairros no painel e na propria restricao.

## A taxa na encomenda

A `orders_mirror` guarda a zona, o nome dela nesse dia e a taxa. O `total_minor`
**ja inclui** a `entrega_minor`: quem cobra continua a ler uma coluna so. Entram
no mesmo `INSERT`, pelo que nao ha encomenda criada com a taxa por gravar, e o
`kamba_app` nao tem `UPDATE` em nenhuma das tres.

A FK e composta com o `tenant_id` (a regra da `0030`): uma encomenda nao aponta a
zona de outra loja. **O lote nao apaga zonas**: sao catalogo, como a
`offer_terms`, sem dado de pessoa, e as encomendas que as apontam ficam por
retencao fiscal.

## A auditoria

Cada escrita da aplicacao deixa uma linha `settings.update` (a accao da `0107`),
com o autor que a linha traz. A do superutilizador nao se audita, pela razao
medida na `0065`.

## O `downgrade`

**Recusa** se ja ha encomendas com zona ou taxa: largar as colunas deixava um
total que ninguem explica.
"""

from __future__ import annotations

from alembic import op

import rls

revision = "0109"
down_revision = "0108"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao conhece a tabela nem as colunas.
fase = "expand"

TABELA = "platform.delivery_zones"
ENCOMENDAS = "platform.orders_mirror"

#: Um nome de ate 24 (ou 40) caracteres, que comeca por letra ou digito.
_NOME_24 = "[0-9A-Za-zÀ-ÖØ-öø-ÿ][0-9A-Za-zÀ-ÖØ-öø-ÿ .''’()ºª&-]{0,23}"
_NOME_40 = "[0-9A-Za-zÀ-ÖØ-öø-ÿ][0-9A-Za-zÀ-ÖØ-öø-ÿ .''’()ºª&-]{0,39}"
#: O que nenhum nome tem: espacos a mais, ou seis digitos.
_NUNCA = "  | (,|$)|([0-9][^0-9,]*){6}"

INSERT_DA_APP = (
    "tenant_id", "nome", "provincia", "municipio", "bairros", "preco_minor", "activa", "actor_type", "actor_id",
)
UPDATE_DA_APP = (
    "nome", "provincia", "municipio", "bairros", "preco_minor", "activa", "actor_type", "actor_id",
)


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE {TABELA} (
          id             uuid NOT NULL DEFAULT gen_random_uuid(),
          tenant_id      uuid NOT NULL
                         CONSTRAINT delivery_zones_tenant_fk REFERENCES platform.tenants (id),
          nome           text NOT NULL
                         CONSTRAINT delivery_zones_nome_ck CHECK (nome ~ '^{_NOME_24}$' AND nome !~ '{_NUNCA}'),
          provincia      text NOT NULL
                         CONSTRAINT delivery_zones_provincia_ck CHECK (provincia ~ '^{_NOME_40}$' AND provincia !~ '{_NUNCA}'),
          municipio      text NOT NULL
                         CONSTRAINT delivery_zones_municipio_ck CHECK (municipio ~ '^{_NOME_40}$' AND municipio !~ '{_NUNCA}'),
          bairros        text[] NOT NULL DEFAULT '{{}}'
                         CONSTRAINT delivery_zones_bairros_ck
                         -- Lida como uma lista separada por virgulas, que nenhum nome tem.
                         CHECK (cardinality(bairros) <= 50
                                AND array_position(bairros, NULL) IS NULL
                                AND (cardinality(bairros) = 0
                                     OR array_to_string(bairros, ',') ~ '^{_NOME_24}(,{_NOME_24})*$')
                                AND array_to_string(bairros, ',') !~ '{_NUNCA}'),
          preco_minor    bigint NOT NULL
                         CONSTRAINT delivery_zones_preco_ck CHECK (preco_minor BETWEEN 0 AND 9007199254740991),
          currency       text NOT NULL DEFAULT 'AOA'
                         CONSTRAINT delivery_zones_currency_ck CHECK (currency IN ('AOA')),
          activa         boolean NOT NULL DEFAULT true,
          versao         integer NOT NULL DEFAULT 1
                         CONSTRAINT delivery_zones_versao_ck CHECK (versao >= 1),
          actor_type     text NOT NULL
                         CONSTRAINT delivery_zones_actor_type_ck
                         CHECK (actor_type IN ('owner', 'staff', 'system')),
          actor_id       text NOT NULL
                         CONSTRAINT delivery_zones_actor_id_ck
                         -- A forma da `0107`: nem e-mail nem telefone, que ficavam no `audit_log`.
                         CHECK (actor_id ~ '^[A-Za-z0-9][A-Za-z0-9_.:=/+-]{{0,119}}$'
                                AND actor_id !~ '^[0-9]+$'),
          criado_at      timestamptz NOT NULL DEFAULT now(),
          atualizado_at  timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT delivery_zones_pkey PRIMARY KEY (id),
          CONSTRAINT delivery_zones_tenant_id_uq UNIQUE (tenant_id, id)
        )
        """
    )
    op.execute(
        f"CREATE UNIQUE INDEX delivery_zones_nome_uq ON {TABELA} (tenant_id, lower(nome)) WHERE activa"
    )
    op.execute(
        f"COMMENT ON TABLE {TABELA} IS "
        "'As zonas onde a loja entrega e o preco de cada uma (KAM-396). Sem bairros, a zona e o "
        "municipio inteiro. Ate dez activas por loja; nao se apagam, desligam-se. O nome e os bairros "
        "chegam ao cliente numa lista. Nunca a morada de um cliente.'"
    )
    _guardar()
    _auditar()

    rls.enable_tenant_rls("delivery_zones")
    op.execute(f"REVOKE ALL ON {TABELA} FROM PUBLIC")
    op.execute(
        f"GRANT SELECT, INSERT ({', '.join(INSERT_DA_APP)}), "
        f"UPDATE ({', '.join(UPDATE_DA_APP)}) ON {TABELA} TO kamba_app"
    )
    _taxa_na_encomenda()


def _guardar() -> None:
    """Dez activas; a versao e o instante sao da base, e ninguem os escreve. `SECURITY INVOKER`."""
    op.execute(
        """
        CREATE FUNCTION platform.delivery_zones_guardar()
          RETURNS trigger
          LANGUAGE plpgsql
          SET search_path = pg_catalog, platform
        AS $$
        BEGIN
          PERFORM pg_advisory_xact_lock(hashtextextended('delivery_zones:' || NEW.tenant_id::text, 0));
          IF TG_OP = 'UPDATE' THEN
            NEW.versao := OLD.versao + 1;
            NEW.atualizado_at := now();
          END IF;
          IF NEW.activa AND (
            SELECT count(*) FROM platform.delivery_zones z
             WHERE z.tenant_id = NEW.tenant_id AND z.activa AND z.id <> NEW.id
          ) >= 10 THEN
            RAISE EXCEPTION 'delivery_zones: a loja ja tem dez zonas activas'
              USING ERRCODE = 'check_violation', CONSTRAINT = 'delivery_zones_dez_activas';
          END IF;
          RETURN NEW;
        END;
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION platform.delivery_zones_guardar() FROM PUBLIC")
    op.execute(
        f"""
        CREATE TRIGGER delivery_zones_guardada
          BEFORE INSERT OR UPDATE ON {TABELA}
          FOR EACH ROW EXECUTE FUNCTION platform.delivery_zones_guardar()
        """
    )
    op.execute(f"ALTER TABLE {TABELA} ENABLE ALWAYS TRIGGER delivery_zones_guardada")


def _auditar() -> None:
    """Cada escrita no `audit_log`, na mesma transaccao, com o actor da linha."""
    op.execute(
        """
        CREATE FUNCTION platform.delivery_zones_auditar()
          RETURNS trigger
          LANGUAGE plpgsql
          SET search_path = pg_catalog, platform
        AS $$
        BEGIN
          IF (SELECT r.rolsuper FROM pg_catalog.pg_roles r WHERE r.rolname = current_user) THEN
            RETURN NULL;
          END IF;
          PERFORM platform.audit_append(
            NEW.tenant_id, NEW.actor_type, NEW.actor_id, 'settings.update', 'delivery_zones',
            NEW.id::text || ':' || NEW.versao::text, NULL,
            sha256(convert_to(
              concat_ws(chr(31), NEW.id::text, NEW.versao::text, NEW.nome, NEW.provincia, NEW.municipio,
                        array_to_string(NEW.bairros, ','), NEW.preco_minor::text, NEW.currency, NEW.activa::text),
              'UTF8')));
          RETURN NULL;
        END;
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION platform.delivery_zones_auditar() FROM PUBLIC")
    op.execute(
        f"""
        CREATE TRIGGER delivery_zones_auditada
          AFTER INSERT OR UPDATE ON {TABELA}
          FOR EACH ROW EXECUTE FUNCTION platform.delivery_zones_auditar()
        """
    )
    op.execute(f"ALTER TABLE {TABELA} ENABLE ALWAYS TRIGGER delivery_zones_auditada")


def _taxa_na_encomenda() -> None:
    """As tres colunas, no `INSERT` e em mais nenhum sitio: o `UPDATE` da app e coluna a coluna."""
    op.execute(
        f"""
        ALTER TABLE {ENCOMENDAS}
          ADD COLUMN entrega_zona_id uuid,
          ADD COLUMN entrega_zona_nome text,
          ADD COLUMN entrega_minor bigint NOT NULL DEFAULT 0,
          ADD CONSTRAINT orders_mirror_entrega_minor_ck
            CHECK (entrega_minor >= 0 AND entrega_minor <= total_minor),
          ADD CONSTRAINT orders_mirror_entrega_zona_ck
            -- Os tres juntos: sem zona nao ha nome nem taxa; com zona, a encomenda e de entrega.
            CHECK (CASE WHEN entrega_zona_id IS NULL
                        THEN entrega_zona_nome IS NULL AND entrega_minor = 0
                        ELSE entrega_modo = 'entrega' AND entrega_zona_nome IS NOT NULL
                             AND char_length(entrega_zona_nome) BETWEEN 1 AND 24 END),
          ADD CONSTRAINT orders_mirror_zona_do_mesmo_tenant_fk
            FOREIGN KEY (tenant_id, entrega_zona_id) REFERENCES {TABELA} (tenant_id, id)
        """
    )
    op.execute(
        f"COMMENT ON COLUMN {ENCOMENDAS}.entrega_minor IS "
        "'A taxa da entrega, ja incluida no total_minor (KAM-396). Zero no levantamento.'"
    )


def downgrade() -> None:
    """Desce, e **recusa** se ha encomendas com zona ou taxa."""
    # Com o `FORCE`, o dono ve zero linhas e a guarda passava sempre (KAM-050).
    op.execute(f"ALTER TABLE {ENCOMENDAS} NO FORCE ROW LEVEL SECURITY")
    linhas = (
        op.get_bind()
        .exec_driver_sql(f"SELECT count(*) FROM {ENCOMENDAS} WHERE entrega_zona_id IS NOT NULL")
        .scalar_one()
    )
    op.execute(f"ALTER TABLE {ENCOMENDAS} FORCE ROW LEVEL SECURITY")
    if linhas:
        raise RuntimeError(
            f"downgrade da 0109 recusado: ha {linhas} encomenda(s) com zona de entrega, e sem as colunas "
            "o total delas deixa de se explicar. Decida o que fazer a essas encomendas antes de descer."
        )
    op.execute(
        f"""
        ALTER TABLE {ENCOMENDAS}
          DROP CONSTRAINT orders_mirror_zona_do_mesmo_tenant_fk,
          DROP CONSTRAINT orders_mirror_entrega_zona_ck,
          DROP CONSTRAINT orders_mirror_entrega_minor_ck,
          DROP COLUMN entrega_minor,
          DROP COLUMN entrega_zona_nome,
          DROP COLUMN entrega_zona_id
        """
    )
    rls.disable_tenant_rls("delivery_zones")
    op.execute(f"DROP TABLE {TABELA}")
    op.execute("DROP FUNCTION platform.delivery_zones_auditar()")
    op.execute("DROP FUNCTION platform.delivery_zones_guardar()")
