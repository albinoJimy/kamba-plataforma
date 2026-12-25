"""Saida para entrega e entrega da encomenda, separadas do pagamento (KAM-408).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## Porque nao basta o estado da encomenda

O grafo ja tem `paga -> em_entrega -> entregue | entrega_falhada`, e uma encomenda paga segue por
ai. Uma em **numerario na entrega** sai por pagar: continua `aguarda_pagamento`, porque so o
dinheiro na mao da loja a passa a `paga`, e nada dizia que ja ia a caminho. O cliente
cancelava-a com o estafeta na rua, e o prazo do pagamento fechava-a. A `order_deliveries` diz
onde esta a entrega, como a `order_preparations` diz onde esta a preparacao.

## O que muda

1. `platform.order_deliveries`: uma linha por encomenda, desde que sai ou que se levanta;
2. `platform.order_delivery_log`: uma linha por passo, escrita pelo *trigger* da primeira;
3. enquanto a entrega esta em curso, a cobranca nao expira e a encomenda nao se cancela, nao
   expira nem muda de meio de pagamento, **seja quem for que escreva**;
4. o `agr_vendedor` recebe o `order.delivery_changed`.

## Os passos

```text
nada         -> em_transito              numa entrega ja pronta, paga ou em numerario na entrega
nada         -> entregue                 num levantamento ja pronto e pago
em_transito  -> entregue | falhada
falhada      -> em_transito
falhada      -> falhada                  o cliente escolheu outro dia: uma vez por falha
entregue     -> falhada                  so por pagar: a loja enganou-se, ou o cliente nao pagou
```

## O que esta em curso

Em transito, entregue, ou falhada ha menos de tres dias ou com um dia combinado que ainda nao
passou (*proposta*). Passado isso, uma por pagar volta a expirar como as outras. Uma falhada
pode cancelar-se: ja nao vai ninguem a caminho.

## O `downgrade`

**Recusa** se ha entregas: sao o registo de quem recebeu.
"""

from __future__ import annotations

import rls
from alembic import op

revision = "0134"
down_revision = "0133"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao conhece as tabelas, e sem linhas nelas os
# gatilhos deixam passar tudo.
fase = "expand"

ENTREGAS = "platform.order_deliveries"
REGISTO = "platform.order_delivery_log"
PREPARACOES = "platform.order_preparations"
ENCOMENDAS = "platform.orders_mirror"
COBRANCAS = "platform.payment_charges"

ESTADOS = "'em_transito', 'falhada', 'entregue'"
MOTIVOS = "'cliente_ausente', 'morada_nao_encontrada', 'cliente_recusou', 'outro'"
QUEM_RECEBE = "'cliente', 'outra_pessoa'"
PERIODOS = "'manha', 'tarde', 'noite'"
#: Quanto tempo uma falhada por pagar espera por um novo dia antes de poder expirar. *Proposta*.
ESPERA_DA_FALHADA = "interval '3 days'"

INSERT_DA_ENTREGA = ("tenant_id", "order_id", "estado", "prazo_at", "recebido_por", "actor_kind", "actor_id")
UPDATE_DA_ENTREGA = (
    "estado", "version", "prazo_at", "motivo_falha", "recebido_por", "nova_data", "novo_periodo",
    "actor_kind", "actor_id",
)
INSERT_DO_REGISTO = (
    "tenant_id", "order_id", "version", "de", "para", "motivo_falha", "recebido_por", "nova_data",
    "novo_periodo", "actor_kind", "actor_id",
)

#: O que o AGR passa a receber, na forma da `0052`.
LINHAS = (("agr_vendedor", "order.delivery_changed", "1", "transacao", "false"),)

EM_CURSO = "platform.entrega_em_curso(uuid, uuid)"
EM_CONVERSA = "platform.cobranca_manual_em_conversa(uuid)"
#: O corpo da `0117`, que o `downgrade` repoe.
SO_A_CONVERSA = """
          SELECT EXISTS (
            SELECT 1 FROM platform.manual_confirmations m
             WHERE m.charge_id = p_charge_id
               AND m.criado_at > now() - interval '24 hours')
"""
CONVERSA_OU_ENTREGA = """
          SELECT EXISTS (
            SELECT 1 FROM platform.manual_confirmations m
             WHERE m.charge_id = p_charge_id
               AND m.criado_at > now() - interval '24 hours')
              OR EXISTS (
            SELECT 1 FROM platform.payment_charges c
             WHERE c.id = p_charge_id AND platform.entrega_em_curso(c.tenant_id, c.order_id))
"""

FUNCOES_DOS_GATILHOS = (
    ("order_deliveries", "order_deliveries_guardar", "order_deliveries_guardada", "BEFORE INSERT OR UPDATE", ""),
    ("order_deliveries", "order_deliveries_registar", "order_deliveries_registada", "AFTER INSERT OR UPDATE", ""),
    (
        "orders_mirror", "order_deliveries_prender_encomenda", "orders_mirror_entrega_em_curso", "BEFORE UPDATE",
        "WHEN (NEW.estado IS DISTINCT FROM OLD.estado OR NEW.meio_pagamento IS DISTINCT FROM OLD.meio_pagamento)",
    ),
    (
        "payment_charges", "order_deliveries_prender_cobranca", "payment_charges_entrega_em_curso", "BEFORE UPDATE",
        "WHEN (NEW.estado = 'expirada' AND OLD.estado <> 'expirada' AND NEW.order_id IS NOT NULL)",
    ),
)


def upgrade() -> None:
    _entregas()
    _registo()
    _em_curso()
    _guarda()
    _prender()
    for tabela, funcao, gatilho, quando, condicao in FUNCOES_DOS_GATILHOS:
        op.execute(f"REVOKE ALL ON FUNCTION platform.{funcao}() FROM PUBLIC")
        op.execute(
            f"CREATE TRIGGER {gatilho} {quando} ON platform.{tabela} "
            f"FOR EACH ROW {condicao} EXECUTE FUNCTION platform.{funcao}()"
        )
        op.execute(f"ALTER TABLE platform.{tabela} ENABLE ALWAYS TRIGGER {gatilho}")
    for consumer, tipo, versao_max, finalidade, exige_ordem in LINHAS:
        op.execute(
            f"""
            INSERT INTO platform.evt_subscricoes
                   (consumer, tipo, versao_max, finalidade, exige_ordem, activo)
            VALUES ('{consumer}', '{tipo}', {versao_max}, '{finalidade}', {exige_ordem}, true)
            """
        )


def _entregas() -> None:
    op.execute(
        f"""
        CREATE TABLE {ENTREGAS} (
          tenant_id     uuid NOT NULL
                        CONSTRAINT order_deliveries_tenant_fk REFERENCES platform.tenants (id),
          order_id      uuid NOT NULL,
          estado        text NOT NULL
                        CONSTRAINT order_deliveries_estado_ck CHECK (estado IN ({ESTADOS})),
          version       integer NOT NULL DEFAULT 1
                        CONSTRAINT order_deliveries_version_ck CHECK (version >= 1),
          saiu_at       timestamptz,
          prazo_at      timestamptz,
          falhas        integer NOT NULL DEFAULT 0
                        CONSTRAINT order_deliveries_falhas_ck CHECK (falhas >= 0),
          motivo_falha  text
                        CONSTRAINT order_deliveries_motivo_ck CHECK (motivo_falha IN ({MOTIVOS})),
          recebido_por  text
                        CONSTRAINT order_deliveries_recebido_ck CHECK (recebido_por IN ({QUEM_RECEBE})),
          entregue_at   timestamptz,
          nova_data     date,
          novo_periodo  text
                        CONSTRAINT order_deliveries_periodo_ck CHECK (novo_periodo IN ({PERIODOS})),
          actor_kind    text NOT NULL
                        CONSTRAINT order_deliveries_actor_ck CHECK (actor_kind IN ('dono', 'agente')),
          actor_id      text NOT NULL
                        CONSTRAINT order_deliveries_actor_id_ck CHECK (actor_id <> ''),
          criada_at     timestamptz NOT NULL DEFAULT now(),
          mudada_at     timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT order_deliveries_pkey PRIMARY KEY (tenant_id, order_id),
          CONSTRAINT order_deliveries_em_transito_ck
            CHECK (estado <> 'em_transito' OR (saiu_at IS NOT NULL AND prazo_at IS NOT NULL)),
          CONSTRAINT order_deliveries_falhada_ck
            CHECK ((estado = 'falhada') = (motivo_falha IS NOT NULL)),
          CONSTRAINT order_deliveries_entregue_ck
            CHECK ((estado = 'entregue') = (recebido_por IS NOT NULL)
                   AND (estado = 'entregue') = (entregue_at IS NOT NULL)),
          CONSTRAINT order_deliveries_nova_data_ck
            CHECK ((nova_data IS NULL) = (novo_periodo IS NULL) AND (nova_data IS NULL OR estado = 'falhada')),
          CONSTRAINT order_deliveries_order_fk FOREIGN KEY (tenant_id, order_id)
            REFERENCES {PREPARACOES} (tenant_id, order_id)
        )
        """
    )
    op.execute(
        f"COMMENT ON TABLE {ENTREGAS} IS "
        "'Onde esta a entrega de uma encomenda (KAM-408), a parte de estar paga ou nao. Sem linha, ainda "
        "nao saiu nem se levantou. O actor e o do ultimo passo; todos estao na order_delivery_log.'"
    )
    op.execute(
        f"COMMENT ON COLUMN {ENTREGAS}.recebido_por IS "
        "'Se recebeu o cliente ou outra pessoa. Sem nome, de proposito: o de quem abre a porta nao faz "
        "falta para fechar a venda.'"
    )
    op.execute(
        f"COMMENT ON COLUMN {ENTREGAS}.prazo_at IS "
        "'Ate quando a loja conta ter entregue. Passado, o painel avisa; nada muda sozinho.'"
    )
    rls.enable_tenant_rls("order_deliveries")
    op.execute(f"REVOKE ALL ON {ENTREGAS} FROM PUBLIC")
    op.execute(
        f"GRANT SELECT, INSERT ({', '.join(INSERT_DA_ENTREGA)}), "
        f"UPDATE ({', '.join(UPDATE_DA_ENTREGA)}) ON {ENTREGAS} TO kamba_app"
    )
    op.execute(f"GRANT SELECT ON {ENTREGAS} TO kamba_batch")


def _registo() -> None:
    op.execute(
        f"""
        CREATE TABLE {REGISTO} (
          tenant_id     uuid NOT NULL
                        CONSTRAINT order_delivery_log_tenant_fk REFERENCES platform.tenants (id),
          order_id      uuid NOT NULL,
          version       integer NOT NULL,
          de            text,
          para          text NOT NULL
                        CONSTRAINT order_delivery_log_para_ck CHECK (para IN ({ESTADOS})),
          motivo_falha  text,
          recebido_por  text,
          nova_data     date,
          novo_periodo  text,
          actor_kind    text NOT NULL,
          actor_id      text NOT NULL,
          criado_at     timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT order_delivery_log_pkey PRIMARY KEY (tenant_id, order_id, version),
          CONSTRAINT order_delivery_log_order_fk FOREIGN KEY (tenant_id, order_id)
            REFERENCES {ENCOMENDAS} (tenant_id, id)
        )
        """
    )
    op.execute(
        f"COMMENT ON TABLE {REGISTO} IS "
        "'Um passo da entrega por linha, com quem o deu (KAM-408). Escreve-a o trigger da "
        "order_deliveries, na mesma transaccao.'"
    )
    rls.enable_tenant_rls("order_delivery_log")
    op.execute(f"REVOKE ALL ON {REGISTO} FROM PUBLIC")
    op.execute(f"GRANT SELECT, INSERT ({', '.join(INSERT_DO_REGISTO)}) ON {REGISTO} TO kamba_app")
    op.execute(f"GRANT SELECT ON {REGISTO} TO kamba_batch")


def _em_curso() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.entrega_em_curso(p_tenant_id uuid, p_order_id uuid)
        RETURNS boolean
        LANGUAGE sql STABLE
        SET search_path = pg_catalog
        AS $func$
          SELECT EXISTS (
            SELECT 1 FROM {ENTREGAS} d
              JOIN {ENCOMENDAS} o ON o.tenant_id = d.tenant_id AND o.id = d.order_id
             WHERE d.tenant_id = p_tenant_id AND d.order_id = p_order_id
               -- Depois de uma falha o cliente pode mudar de meio, e esse paga-se antes de voltar a sair.
               AND (d.estado <> 'falhada'
                    OR (o.meio_pagamento = 'numerario_entrega'
                        AND (d.mudada_at > now() - {ESPERA_DA_FALHADA}
                        OR d.nova_data >= (now() AT TIME ZONE 'Africa/Luanda')::date))))
        $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {EM_CURSO} IS "
        "'Se a encomenda saiu, foi entregue, ou espera por uma nova entrega (KAM-408). Enquanto for "
        "verdade, a cobranca dela nao expira.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {EM_CURSO} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {EM_CURSO} TO kamba_app")
    _conversa(CONVERSA_OU_ENTREGA)
    op.execute(
        f"COMMENT ON FUNCTION {EM_CONVERSA} IS "
        "'Se o cliente declarou ou a loja respondeu nas ultimas 24 h (KAM-401), ou se a encomenda esta a "
        "ser entregue (KAM-408): o pay nao expira essa cobranca. SECURITY DEFINER para devolver so um "
        "booleano ao papel dele, que nao le essas tabelas.'"
    )


def _conversa(corpo: str) -> None:
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION platform.cobranca_manual_em_conversa(p_charge_id uuid)
        RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $func${corpo}        $func$
        """
    )


def _guarda() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.order_deliveries_guardar()
          RETURNS trigger
          LANGUAGE plpgsql
          SET search_path = pg_catalog, platform
        AS $$
        DECLARE
          v_estado text;
          v_meio   text;
          v_modo   text;
          v_por_pagar boolean;
        BEGIN
          IF TG_OP = 'INSERT' OR NEW.estado <> OLD.estado THEN
            IF NEW.estado = 'em_transito' THEN
              NEW.saiu_at := now();
            ELSIF NEW.estado = 'entregue' THEN
              NEW.entregue_at := now();
            ELSE
              NEW.entregue_at := NULL;
            END IF;
          END IF;
          SELECT o.estado, o.meio_pagamento, o.entrega_modo INTO v_estado, v_meio, v_modo
            FROM {ENCOMENDAS} o
           WHERE o.tenant_id = NEW.tenant_id AND o.id = NEW.order_id;
          IF NOT FOUND THEN
            -- Nao existe, ou e de outra loja: recusam-na a FK e a politica, que correm depois.
            RETURN NEW;
          END IF;
          -- Por pagar, so sai a que se paga em numerario ao receber. Um levantamento paga-se antes.
          v_por_pagar := v_estado IN ('aguarda_pagamento', 'pendente_confirmacao')
                         AND coalesce(v_meio = 'numerario_entrega', false) AND v_modo = 'entrega';
          IF TG_OP = 'UPDATE' THEN
            -- Nada mudou, ou alguem tenta dar a linha a outra loja: quem o recusa e a politica.
            IF NEW IS NOT DISTINCT FROM OLD OR NEW.tenant_id <> OLD.tenant_id THEN
              RETURN NEW;
            END IF;
            IF NEW.version <> OLD.version + 1 OR NOT (
                 (OLD.estado = 'em_transito' AND NEW.estado IN ('entregue', 'falhada') AND NEW.nova_data IS NULL)
                 OR (OLD.estado = 'falhada' AND NEW.estado = 'em_transito')
                 OR (OLD.estado = 'entregue' AND NEW.estado = 'falhada' AND NEW.nova_data IS NULL AND v_por_pagar)
                 OR (OLD.estado = 'falhada' AND NEW.estado = 'falhada' AND OLD.nova_data IS NULL
                     AND NEW.nova_data IS NOT NULL AND NEW.motivo_falha = OLD.motivo_falha)) THEN
              RAISE EXCEPTION 'order_deliveries: de % para % nao se passa', OLD.estado, NEW.estado
                USING ERRCODE = 'check_violation', CONSTRAINT = 'order_deliveries_passo_ck';
            END IF;
            IF OLD.estado = 'em_transito' AND NEW.estado = 'falhada' THEN
              NEW.falhas := OLD.falhas + 1;
            END IF;
            NEW.mudada_at := now();
          ELSIF NEW.version <> 1 OR NEW.estado IS DISTINCT FROM
                (CASE v_modo WHEN 'levantamento' THEN 'entregue' ELSE 'em_transito' END) THEN
            RAISE EXCEPTION 'order_deliveries: uma entrega comeca por sair, e um levantamento por se levantar'
              USING ERRCODE = 'check_violation', CONSTRAINT = 'order_deliveries_passo_ck';
          END IF;
          IF NOT (v_por_pagar OR v_estado = 'paga'
                  OR (TG_OP = 'UPDATE' AND v_estado = 'em_entrega' AND NEW.estado <> 'em_transito')
                  OR (TG_OP = 'UPDATE' AND v_estado = 'entrega_falhada')) THEN
            RAISE EXCEPTION 'order_deliveries: a encomenda % esta em % e nao se entrega', NEW.order_id, v_estado
              USING ERRCODE = 'check_violation', CONSTRAINT = 'order_deliveries_encomenda_ck';
          END IF;
          IF NOT EXISTS (SELECT 1 FROM {PREPARACOES} p
                          WHERE p.tenant_id = NEW.tenant_id AND p.order_id = NEW.order_id AND p.estado = 'pronta') THEN
            RAISE EXCEPTION 'order_deliveries: a encomenda % ainda nao esta pronta', NEW.order_id
              USING ERRCODE = 'check_violation', CONSTRAINT = 'order_deliveries_pronta_ck';
          END IF;
          RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        f"""
        CREATE FUNCTION platform.order_deliveries_registar()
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
          INSERT INTO {REGISTO} (tenant_id, order_id, version, de, para, motivo_falha, recebido_por, nova_data,
                                 novo_periodo, actor_kind, actor_id)
          VALUES (NEW.tenant_id, NEW.order_id, NEW.version, v_de, NEW.estado, NEW.motivo_falha, NEW.recebido_por,
                  NEW.nova_data, NEW.novo_periodo, NEW.actor_kind, NEW.actor_id);
          RETURN NULL;
        END;
        $$
        """
    )


def _prender() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.order_deliveries_prender_encomenda()
          RETURNS trigger
          LANGUAGE plpgsql
          SET search_path = pg_catalog, platform
        AS $$
        BEGIN
          IF (NEW.estado IN ('cancelada', 'expirada') AND NEW.estado <> OLD.estado
              OR NEW.meio_pagamento IS DISTINCT FROM OLD.meio_pagamento)
             AND EXISTS (SELECT 1 FROM {ENTREGAS} d
                          WHERE d.tenant_id = NEW.tenant_id AND d.order_id = NEW.id AND d.estado <> 'falhada') THEN
            RAISE EXCEPTION 'orders_mirror: a encomenda % ja saiu ou ja foi entregue', NEW.id
              USING ERRCODE = 'check_violation', CONSTRAINT = 'orders_mirror_entrega_em_curso_ck';
          END IF;
          RETURN NEW;
        END;
        $$
        """
    )
    # Quem marca a saida tranca a encomenda antes de ler a cobranca. Esta tranca e a mesma: ou a
    # saida ja se ve aqui, ou quem a marca encontra a cobranca expirada. So se toma com a encomenda
    # pronta, que e quando ela pode sair.
    op.execute(
        f"""
        CREATE FUNCTION platform.order_deliveries_prender_cobranca()
          RETURNS trigger
          LANGUAGE plpgsql
          SET search_path = pg_catalog, platform
        AS $$
        BEGIN
          IF EXISTS (SELECT 1 FROM {PREPARACOES} p
                      WHERE p.tenant_id = NEW.tenant_id AND p.order_id = NEW.order_id AND p.estado = 'pronta') THEN
            PERFORM 1 FROM {ENCOMENDAS} o
              WHERE o.tenant_id = NEW.tenant_id AND o.id = NEW.order_id FOR SHARE;
            IF platform.entrega_em_curso(NEW.tenant_id, NEW.order_id) THEN
              RAISE EXCEPTION 'payment_charges: a encomenda da cobranca % esta a ser entregue', NEW.id
                USING ERRCODE = 'check_violation', CONSTRAINT = 'payment_charges_entrega_em_curso_ck';
            END IF;
          END IF;
          RETURN NEW;
        END;
        $$
        """
    )


def downgrade() -> None:
    """Desce, e **recusa** se ha entregas."""
    # Com o `FORCE`, o dono ve zero linhas e a guarda passava sempre (KAM-050).
    op.execute(f"ALTER TABLE {ENTREGAS} NO FORCE ROW LEVEL SECURITY")
    linhas = op.get_bind().exec_driver_sql(f"SELECT count(*) FROM {ENTREGAS}").scalar_one()
    op.execute(f"ALTER TABLE {ENTREGAS} FORCE ROW LEVEL SECURITY")
    if linhas:
        raise RuntimeError(
            f"downgrade da {revision} recusado: ha {linhas} entrega(s) que so esta revisao explica. "
            "Exporte-as e decida antes de descer."
        )
    op.execute(
        "DELETE FROM platform.evt_subscricoes WHERE consumer = 'agr_vendedor' AND tipo = 'order.delivery_changed'"
    )
    for tabela, _, gatilho, _, _ in FUNCOES_DOS_GATILHOS:
        op.execute(f"DROP TRIGGER {gatilho} ON platform.{tabela}")
    _conversa(SO_A_CONVERSA)
    op.execute(
        f"COMMENT ON FUNCTION {EM_CONVERSA} IS "
        "'Se o cliente declarou ou a loja respondeu nas ultimas 24 h (KAM-401): o pay nao "
        "expira essa cobranca. SECURITY DEFINER para devolver so um booleano ao papel dele, "
        "que nao le a manual_confirmations.'"
    )
    op.execute(f"DROP FUNCTION {EM_CURSO}")
    for tabela in ("order_delivery_log", "order_deliveries"):
        rls.disable_tenant_rls(tabela)
        op.execute(f"DROP TABLE platform.{tabela}")
    for _, funcao, _, _, _ in FUNCOES_DOS_GATILHOS:
        op.execute(f"DROP FUNCTION platform.{funcao}()")
