"""Preparacao da encomenda, separada do pagamento (KAM-406).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## Porque nao sao estados da encomenda

Decisao do fundador de 2026-12-23, «Separados»: a encomenda em numerario fica pronta e
so depois se paga, e um estado so voltava a «em preparacao» com o pagamento. O
`orders_mirror.estado` continua a dizer se esta paga; esta tabela diz em que ponto esta
a preparacao, com a sua propria `version`.

## O que muda

1. `platform.order_preparations`: uma linha por encomenda, desde que a preparacao
   comeca. Nao ha linha antes disso.
2. `platform.order_preparation_log`: uma linha por passo, escrita pelo *trigger* da
   primeira. So de acrescentar, e com o actor.
3. `platform.order_missing_items`: os artigos que faltaram, o que o cliente ou a loja
   decidiram, e a diferenca que a loja devolveu.

## O que a base garante, seja quem for que escreva

```text
nada            -> em_preparacao
em_preparacao   -> em_conferencia | pronta   (a segunda, so se a loja saltar a conferencia:
                                              quem o sabe e o COM)
em_conferencia  -> pronta
```

Cada passo pede a encomenda `paga`, ou por pagar com numerario escolhido. Uma encomenda
por pagar por transferencia ou Multicaixa Express nao entra em preparacao. Com um artigo
em falta por resolver nao se passa a `pronta`.

## Privilegios

O `kamba_app` le, insere e muda por coluna, sob a RLS. Do registo so insere, e nunca
muda. **Ninguem apaga**: ficam com a encomenda, pelo prazo fiscal dela (`retencao/politica.py`).
O `kamba_batch` le-as para o pacote da loja que encerra a conta.

## O `downgrade`

**Recusa** se ha preparacoes: sao o registo do que a loja disse ao cliente.
"""

from __future__ import annotations

from alembic import op

import rls

revision = "0120"
down_revision = "0119"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao conhece as tabelas.
fase = "expand"

PREPARACOES = "platform.order_preparations"
REGISTO = "platform.order_preparation_log"
FALTAS = "platform.order_missing_items"
ENCOMENDAS = "platform.orders_mirror"

ESTADOS = "'em_preparacao', 'em_conferencia', 'pronta'"
#: O que ainda prende a encomenda. `pedir_reembolso` e o pedido do cliente, que a loja
#: ainda nao tratou.
POR_RESOLVER = "(resolucao IS NULL OR resolucao = 'pedir_reembolso')"

INSERT_DA_PREPARACAO = (
    "tenant_id", "order_id", "prazo_at", "causa", "evento_id", "actor_kind", "actor_id",
)
UPDATE_DA_PREPARACAO = ("estado", "version", "causa", "evento_id", "actor_kind", "actor_id")
INSERT_DO_REGISTO = (
    "tenant_id", "order_id", "de", "para", "version", "causa", "evento_id", "actor_kind", "actor_id",
)
INSERT_DA_FALTA = ("tenant_id", "order_id", "linhas", "valor_minor", "actor_kind", "actor_id")
UPDATE_DA_FALTA = (
    "resolucao", "resolvida_at", "resolvida_por", "escolha", "escolhida_at", "devolvida_at", "devolvida_por",
)


#: O que o AGR passa a receber: `(consumer, tipo, versao_max, finalidade, exige_ordem)`, na forma
#: da `0052`. Sao as subscricoes novas do `registry/vendedor.yaml`.
LINHAS = (
    ("agr_vendedor", "order.preparation_changed", "1", "transacao", "false"),
    ("agr_vendedor", "order.exception", "3", "transacao", "false"),
)


def upgrade() -> None:
    _preparacoes()
    _registo()
    _faltas()
    _guarda()


def _preparacoes() -> None:
    op.execute(
        f"""
        CREATE TABLE {PREPARACOES} (
          tenant_id   uuid NOT NULL
                      CONSTRAINT order_preparations_tenant_fk REFERENCES platform.tenants (id),
          order_id    uuid NOT NULL,
          estado      text NOT NULL DEFAULT 'em_preparacao'
                      CONSTRAINT order_preparations_estado_ck CHECK (estado IN ({ESTADOS})),
          version     integer NOT NULL DEFAULT 1
                      CONSTRAINT order_preparations_version_ck CHECK (version >= 1),
          prazo_at    timestamptz NOT NULL,
          causa       text NOT NULL
                      CONSTRAINT order_preparations_causa_ck CHECK (causa IN ('pagamento', 'loja')),
          evento_id   uuid,
          actor_kind  text NOT NULL
                      CONSTRAINT order_preparations_actor_ck CHECK (actor_kind IN ('dono', 'sistema', 'ops')),
          actor_id    text NOT NULL
                      CONSTRAINT order_preparations_actor_id_ck CHECK (actor_id <> ''),
          criada_at   timestamptz NOT NULL DEFAULT now(),
          mudada_at   timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT order_preparations_pkey PRIMARY KEY (tenant_id, order_id),
          CONSTRAINT order_preparations_order_fk FOREIGN KEY (tenant_id, order_id)
            REFERENCES {ENCOMENDAS} (tenant_id, id)
        )
        """
    )
    op.execute(
        f"COMMENT ON TABLE {PREPARACOES} IS "
        "'Em que ponto esta a preparacao de uma encomenda (KAM-406), a parte de estar paga ou nao. Sem "
        "linha, a preparacao ainda nao comecou. A causa e o actor sao os do ultimo passo; todos estao na "
        "order_preparation_log.'"
    )
    op.execute(
        f"COMMENT ON COLUMN {PREPARACOES}.prazo_at IS "
        "'Ate quando a loja conta ter a encomenda pronta. Passado, o painel avisa; nada muda sozinho.'"
    )
    rls.enable_tenant_rls("order_preparations")
    op.execute(f"REVOKE ALL ON {PREPARACOES} FROM PUBLIC")
    op.execute(
        f"GRANT SELECT, INSERT ({', '.join(INSERT_DA_PREPARACAO)}), "
        f"UPDATE ({', '.join(UPDATE_DA_PREPARACAO)}) ON {PREPARACOES} TO kamba_app"
    )
    op.execute(f"GRANT SELECT ON {PREPARACOES} TO kamba_batch")


def _registo() -> None:
    op.execute(
        f"""
        CREATE TABLE {REGISTO} (
          tenant_id   uuid NOT NULL
                      CONSTRAINT order_preparation_log_tenant_fk REFERENCES platform.tenants (id),
          order_id    uuid NOT NULL,
          version     integer NOT NULL,
          de          text,
          para        text NOT NULL
                      CONSTRAINT order_preparation_log_para_ck CHECK (para IN ({ESTADOS})),
          causa       text NOT NULL,
          evento_id   uuid,
          actor_kind  text NOT NULL,
          actor_id    text NOT NULL,
          criado_at   timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT order_preparation_log_pkey PRIMARY KEY (tenant_id, order_id, version),
          CONSTRAINT order_preparation_log_order_fk FOREIGN KEY (tenant_id, order_id)
            REFERENCES {ENCOMENDAS} (tenant_id, id)
        )
        """
    )
    op.execute(
        f"COMMENT ON TABLE {REGISTO} IS "
        "'Um passo da preparacao por linha, com quem o deu (KAM-406). Escreve-a o trigger da "
        "order_preparations, na mesma transaccao.'"
    )
    rls.enable_tenant_rls("order_preparation_log")
    op.execute(f"REVOKE ALL ON {REGISTO} FROM PUBLIC")
    op.execute(f"GRANT SELECT, INSERT ({', '.join(INSERT_DO_REGISTO)}) ON {REGISTO} TO kamba_app")
    op.execute(f"GRANT SELECT ON {REGISTO} TO kamba_batch")


def _faltas() -> None:
    op.execute(
        f"""
        CREATE TABLE {FALTAS} (
          id             uuid NOT NULL DEFAULT gen_random_uuid()
                         CONSTRAINT order_missing_items_pkey PRIMARY KEY,
          tenant_id      uuid NOT NULL
                         CONSTRAINT order_missing_items_tenant_fk REFERENCES platform.tenants (id),
          order_id       uuid NOT NULL,
          linhas         jsonb NOT NULL
                         CONSTRAINT order_missing_items_linhas_ck
                         CHECK (jsonb_typeof(linhas) = 'array' AND jsonb_array_length(linhas) >= 1),
          valor_minor    bigint NOT NULL
                         CONSTRAINT order_missing_items_valor_ck CHECK (valor_minor >= 0),
          resolucao      text
                         CONSTRAINT order_missing_items_resolucao_ck
                         CHECK (resolucao IN ('seguir_sem_ele', 'pedir_reembolso', 'loja_resolveu')),
          resolvida_at   timestamptz,
          resolvida_por  text,
          escolha        text
                         CONSTRAINT order_missing_items_escolha_ck
                         CHECK (escolha IN ('seguir_sem_ele', 'pedir_reembolso')),
          escolhida_at   timestamptz,
          devolvida_at   timestamptz,
          devolvida_por  text,
          actor_kind     text NOT NULL
                         CONSTRAINT order_missing_items_actor_ck CHECK (actor_kind IN ('dono', 'ops')),
          actor_id       text NOT NULL
                         CONSTRAINT order_missing_items_actor_id_ck CHECK (actor_id <> ''),
          criada_at      timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT order_missing_items_resolvida_ck
            CHECK ((resolucao IS NULL) = (resolvida_at IS NULL) AND (resolucao IS NULL) = (resolvida_por IS NULL)),
          -- O que o cliente escolheu fica, mesmo que a loja depois resolva de outra forma.
          CONSTRAINT order_missing_items_escolhida_ck
            CHECK ((escolha IS NULL) = (escolhida_at IS NULL)
                   AND (resolucao IS NOT DISTINCT FROM escolha OR resolucao IS NOT DISTINCT FROM 'loja_resolveu')),
          -- So se devolve a diferenca de uma encomenda que segue sem o artigo.
          CONSTRAINT order_missing_items_devolvida_ck
            CHECK ((devolvida_at IS NULL) = (devolvida_por IS NULL)
                   AND (devolvida_at IS NULL OR resolucao IS NOT DISTINCT FROM 'seguir_sem_ele')),
          CONSTRAINT order_missing_items_order_fk FOREIGN KEY (tenant_id, order_id)
            REFERENCES {PREPARACOES} (tenant_id, order_id)
        )
        """
    )
    op.execute(
        f"CREATE UNIQUE INDEX order_missing_items_aberta_uq ON {FALTAS} (tenant_id, order_id) WHERE {POR_RESOLVER}"
    )
    op.execute(f"CREATE INDEX order_missing_items_order_idx ON {FALTAS} (tenant_id, order_id, criada_at)")
    op.execute(
        f"COMMENT ON TABLE {FALTAS} IS "
        "'Os artigos que faltaram ao preparar uma encomenda, e o que se decidiu (KAM-406). Uma por resolver "
        "de cada vez. A plataforma nao move dinheiro (ADR-004): devolvida_at diz que a loja ja devolveu o "
        "valor dos artigos em falta.'"
    )
    op.execute(
        f"COMMENT ON COLUMN {FALTAS}.linhas IS '[{{sku, nome, qty, preco_minor}}]: o que falta, copiado das linhas da encomenda. Numa linha com origem_preco de cotacao, o preco e o da linha inteira, e zero numa parte dela.'"
    )
    rls.enable_tenant_rls("order_missing_items")
    op.execute(f"REVOKE ALL ON {FALTAS} FROM PUBLIC")
    op.execute(
        f"GRANT SELECT, INSERT ({', '.join(INSERT_DA_FALTA)}), "
        f"UPDATE ({', '.join(UPDATE_DA_FALTA)}) ON {FALTAS} TO kamba_app"
    )
    op.execute(f"GRANT SELECT ON {FALTAS} TO kamba_batch")


def _guarda() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.order_preparations_guardar()
          RETURNS trigger
          LANGUAGE plpgsql
          SET search_path = pg_catalog, platform
        AS $$
        DECLARE
          v_estado text;
          v_meio   text;
        BEGIN
          IF TG_OP = 'UPDATE' THEN
            -- Nada mudou, ou alguem tenta dar a linha a outra loja: quem o recusa e a politica.
            IF NEW IS NOT DISTINCT FROM OLD OR NEW.tenant_id <> OLD.tenant_id THEN
              RETURN NEW;
            END IF;
            IF NEW.version <> OLD.version + 1 OR (OLD.estado, NEW.estado) NOT IN (
                 ('em_preparacao', 'em_conferencia'), ('em_preparacao', 'pronta'), ('em_conferencia', 'pronta')) THEN
              RAISE EXCEPTION 'order_preparations: de % para % nao se passa', OLD.estado, NEW.estado
                USING ERRCODE = 'check_violation', CONSTRAINT = 'order_preparations_passo_ck';
            END IF;
            NEW.mudada_at := now();
          ELSIF NEW.estado <> 'em_preparacao' OR NEW.version <> 1 THEN
            RAISE EXCEPTION 'order_preparations: uma preparacao comeca em em_preparacao'
              USING ERRCODE = 'check_violation', CONSTRAINT = 'order_preparations_passo_ck';
          END IF;
          SELECT o.estado, o.meio_pagamento INTO v_estado, v_meio
            FROM {ENCOMENDAS} o
           WHERE o.tenant_id = NEW.tenant_id AND o.id = NEW.order_id;
          IF NOT FOUND THEN
            -- Nao existe, ou e de outra loja: recusam-na a FK e a politica, que correm depois.
            RETURN NEW;
          END IF;
          IF NOT (coalesce(v_estado = 'paga', false)
                  OR (coalesce(v_estado IN ('aguarda_pagamento', 'pendente_confirmacao'), false)
                      AND coalesce(v_meio IN ('numerario_loja', 'numerario_entrega'), false))) THEN
            RAISE EXCEPTION 'order_preparations: a encomenda % esta em % e nao se prepara', NEW.order_id, v_estado
              USING ERRCODE = 'check_violation', CONSTRAINT = 'order_preparations_encomenda_ck';
          END IF;
          IF NEW.estado = 'pronta' AND EXISTS (
               SELECT 1 FROM {FALTAS} f
                WHERE f.tenant_id = NEW.tenant_id AND f.order_id = NEW.order_id AND {POR_RESOLVER}) THEN
            RAISE EXCEPTION 'order_preparations: a encomenda % tem um artigo em falta por resolver', NEW.order_id
              USING ERRCODE = 'check_violation', CONSTRAINT = 'order_preparations_falta_ck';
          END IF;
          RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        f"""
        CREATE FUNCTION platform.order_preparations_registar()
          RETURNS trigger
          LANGUAGE plpgsql
          SET search_path = pg_catalog, platform
        AS $$
        DECLARE
          v_de text;
        BEGIN
          IF TG_OP = 'UPDATE' THEN
            IF NEW.version = OLD.version THEN
              RETURN NULL;
            END IF;
            v_de := OLD.estado;
          END IF;
          INSERT INTO {REGISTO} (tenant_id, order_id, de, para, version, causa, evento_id, actor_kind, actor_id)
          VALUES (NEW.tenant_id, NEW.order_id, v_de, NEW.estado, NEW.version, NEW.causa, NEW.evento_id,
                  NEW.actor_kind, NEW.actor_id);
          RETURN NULL;
        END;
        $$
        """
    )
    for nome, quando, funcao in (
        ("order_preparations_guardada", "BEFORE", "guardar"),
        ("order_preparations_registada", "AFTER", "registar"),
    ):
        op.execute(f"REVOKE ALL ON FUNCTION platform.order_preparations_{funcao}() FROM PUBLIC")
        op.execute(
            f"CREATE TRIGGER {nome} {quando} INSERT OR UPDATE ON {PREPARACOES} "
            f"FOR EACH ROW EXECUTE FUNCTION platform.order_preparations_{funcao}()"
        )
        op.execute(f"ALTER TABLE {PREPARACOES} ENABLE ALWAYS TRIGGER {nome}")
    for consumer, tipo, versao_max, finalidade, exige_ordem in LINHAS:
        op.execute(
            f"""
            INSERT INTO platform.evt_subscricoes
                   (consumer, tipo, versao_max, finalidade, exige_ordem, activo)
            VALUES ('{consumer}', '{tipo}', {versao_max}, '{finalidade}', {exige_ordem}, true)
            """
        )


def downgrade() -> None:
    """Desce, e **recusa** se ha preparacoes."""
    # Com o `FORCE`, o dono ve zero linhas e a guarda passava sempre (KAM-050).
    op.execute(f"ALTER TABLE {PREPARACOES} NO FORCE ROW LEVEL SECURITY")
    linhas = op.get_bind().exec_driver_sql(f"SELECT count(*) FROM {PREPARACOES}").scalar_one()
    op.execute(f"ALTER TABLE {PREPARACOES} FORCE ROW LEVEL SECURITY")
    if linhas:
        raise RuntimeError(
            f"downgrade da {revision} recusado: ha {linhas} preparacao(oes) que so esta revisao explica. "
            "Exporte-as e decida antes de descer."
        )
    op.execute(
        "DELETE FROM platform.evt_subscricoes WHERE consumer = 'agr_vendedor' "
        "AND tipo IN ('order.preparation_changed', 'order.exception')"
    )
    for tabela in ("order_missing_items", "order_preparation_log", "order_preparations"):
        rls.disable_tenant_rls(tabela)
        op.execute(f"DROP TABLE platform.{tabela}")
    op.execute("DROP FUNCTION platform.order_preparations_guardar()")
    op.execute("DROP FUNCTION platform.order_preparations_registar()")
