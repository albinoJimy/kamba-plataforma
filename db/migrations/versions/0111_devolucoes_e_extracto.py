"""Devolucoes que o dono resolve e as entradas do extracto do banco (KAM-404).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que muda

1. `platform.refund_decisions`: o que o dono decidiu sobre um caso de reembolso.
   So de acrescentar. Uma tentativa que falhou fica escrita e o caso continua
   aberto; **uma** decisao final por caso (`refund_decisions_final_uq`).
2. `platform.fechar_caso_de_reembolso(p_tenant_id, p_refund_case_id)`: fecha o
   caso com a decisao que la esta escrita.
3. `platform.bank_entries`: as entradas do extracto do banco que o dono carrega
   ou escreve, e a que encomenda pertence cada uma.
4. O `audit_log` ganha `refund.decide` e `bank_entry.settle`.

## O COM decide, e o PAY fecha

A `refund_cases` tem um so dono, que e o PAY (fundador, 2026-11-12), e o COM
nunca lhe escreve. Por isso o COM grava a decisao na tabela dele e emite
`order.refund_resolved`; quem fecha o caso e o consumidor do PAY, pela funcao, que
so o `kamba_pay` executa. **A funcao nao recebe o desfecho**: le a decisao final
da base, sob a RLS do tenant do contexto. Um evento forjado nao fecha nada que o
dono nao tenha decidido, e o mesmo evento repetido nao muda nada.

## Uma entrada do banco nunca paga uma encomenda

O dinheiro no extracto e uma linha que o dono escreveu, e nao um pagamento
autenticado (ADR-013). Associar diz a que encomenda a entrada pertence, e so a uma
encomenda que ja esta paga, cancelada ou expirada. O `pagamento` e o que a pagou: no
maximo um por encomenda (`bank_entries_pagamento_uq`). O `excedente` e dinheiro a mais,
todo ele. Os dois podem levar o `id` do `order.refund_requested` de um caso: o
`excedente` sempre, e o `pagamento` quando a transferencia passa do total e **a
diferenca** e para devolver. O `abriu_caso` diz se foi a entrada que o abriu: a que se
junta a um caso que ja havia (o mesmo dinheiro, confirmado a mao) nao pode abrir um
segundo, nem anular o primeiro ao desfazer-se.

**A mesma linha duas vezes e a mesma entrada** (`bank_entries_entrada_uq`): o dono
carrega o extracto do mes por cima do da semana. A `ordem` distingue duas
transferencias iguais no mesmo dia, e e a posicao entre iguais no ficheiro.

## Sem nomes de pessoas

A descricao de um extracto traz o nome de quem transferiu. O `CHECK` da `referencia`
so trava a **forma**: letras maiusculas sem acento, digitos e `. / _ -`, sem espacos.
Uma palavra so, um telefone e um IBAN cabem nela, e quem os recusa e o COM, em
`referenciaServe` (`services/com/src/devolucoes/extracto.ts`), antes de chegar aqui.

## O `downgrade`

**Recusa** se ha decisoes, entradas ou linhas de `audit_log` com as accoes novas:
sao o registo de dinheiro que saiu ou entrou fora da plataforma.
"""

from __future__ import annotations

from alembic import op

import rls

revision = "0111"
down_revision = "0109"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao conhece as tabelas nem a funcao.
fase = "expand"

CASOS = "platform.refund_cases"
DECISOES = "platform.refund_decisions"
ENTRADAS = "platform.bank_entries"
AUDIT_LOG = "platform.audit_log"
RESTRICAO_DA_ACCAO = "audit_log_action"
PORTA = "platform.fechar_caso_de_reembolso(uuid, uuid)"
PAPEL_DO_PAY = "kamba_pay"

#: O dominio da accao da `0107` (vinte e quatro), e o de agora, com as duas novas no
#: fim. Por extenso, porque o *gate* 3b le a revisao sem a correr (a licao da `0006`).
LITERAIS_DE_ACCAO_0107 = (
    "'price.update', 'stock.adjust', 'payment.manual_confirm', "
    "'access.conversation', 'batch.run', 'breakglass.open', 'audit.read', "
    "'privacy.dsar_recusado', 'privacy.dsar_rectificado', "
    "'retention.hold_aplicado', 'retention.hold_levantado', "
    "'order.refund_record', "
    "'review.acesso', 'review.recusa', "
    "'llm.orcamento_zerado', 'llm.orcamento_reposto', "
    "'trust.tecto', "
    "'secret.rotate', 'secret.revoke', "
    "'order.contact_view', "
    "'privacy.telefones_exportados', "
    "'breakglass.close', "
    "'breakglass.action', "
    "'settings.update'"
)
LITERAIS_DE_ACCAO = (
    "'price.update', 'stock.adjust', 'payment.manual_confirm', "
    "'access.conversation', 'batch.run', 'breakglass.open', 'audit.read', "
    "'privacy.dsar_recusado', 'privacy.dsar_rectificado', "
    "'retention.hold_aplicado', 'retention.hold_levantado', "
    "'order.refund_record', "
    "'review.acesso', 'review.recusa', "
    "'llm.orcamento_zerado', 'llm.orcamento_reposto', "
    "'trust.tecto', "
    "'secret.rotate', 'secret.revoke', "
    "'order.contact_view', "
    "'privacy.telefones_exportados', "
    "'breakglass.close', "
    "'breakglass.action', "
    "'settings.update', "
    "'refund.decide', "
    "'bank_entry.settle'"
)

#: Um identificador interno: nem e-mail nem telefone, que ficavam no `audit_log`.
_ACTOR_ID = "actor_id ~ '^[A-Za-z0-9][A-Za-z0-9_.:=/+-]{0,119}$' AND actor_id !~ '^[0-9]+$'"

INSERT_DA_DECISAO = (
    "tenant_id", "refund_case_id", "desfecho", "motivo_da_falha", "prova_ref", "actor_type", "actor_id",
)
INSERT_DA_ENTRADA = (
    "tenant_id", "data_movimento", "valor_minor", "referencia", "ordem", "origem", "actor_type", "actor_id",
)
UPDATE_DA_ENTRADA = ("estado", "order_id", "pedido_evento_id", "abriu_caso", "actor_type", "actor_id")


def upgrade() -> None:
    op.execute(f"ALTER TABLE {CASOS} ADD CONSTRAINT refund_cases_tenant_id_uq UNIQUE (tenant_id, id)")
    _decisoes()
    _entradas()
    _trocar_a_accao(LITERAIS_DE_ACCAO)
    _porta()


def _decisoes() -> None:
    op.execute(
        f"""
        CREATE TABLE {DECISOES} (
          id               uuid NOT NULL DEFAULT gen_random_uuid(),
          tenant_id        uuid NOT NULL
                           CONSTRAINT refund_decisions_tenant_fk REFERENCES platform.tenants (id),
          refund_case_id   uuid NOT NULL,
          desfecho         text NOT NULL
                           CONSTRAINT refund_decisions_desfecho_ck
                           CHECK (desfecho IN ('reembolsado', 'credito', 'engano', 'falhou')),
          motivo_da_falha  text
                           CONSTRAINT refund_decisions_motivo_ck
                           CHECK (motivo_da_falha IN ('conta_errada', 'recusado_pelo_banco', 'cliente_nao_responde', 'outro')),
          prova_ref        text
                           CONSTRAINT refund_decisions_prova_ck
                           CHECK (prova_ref ~ '^[0-9A-Z][0-9A-Z./_-]{{0,39}}$'),
          actor_type       text NOT NULL
                           CONSTRAINT refund_decisions_actor_type_ck CHECK (actor_type IN ('owner', 'staff')),
          actor_id         text NOT NULL
                           CONSTRAINT refund_decisions_actor_id_ck CHECK ({_ACTOR_ID}),
          criado_at        timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT refund_decisions_pkey PRIMARY KEY (id),
          CONSTRAINT refund_decisions_caso_do_mesmo_tenant_fk
            FOREIGN KEY (tenant_id, refund_case_id) REFERENCES {CASOS} (tenant_id, id),
          -- So a que falhou tem motivo, e so a que devolveu tem prova.
          CONSTRAINT refund_decisions_falha_ck
            CHECK ((desfecho = 'falhou') = (motivo_da_falha IS NOT NULL)),
          CONSTRAINT refund_decisions_prova_do_reembolso_ck
            CHECK (prova_ref IS NULL OR desfecho = 'reembolsado')
        )
        """
    )
    op.execute(
        f"CREATE UNIQUE INDEX refund_decisions_final_uq ON {DECISOES} (tenant_id, refund_case_id) "
        "WHERE desfecho <> 'falhou'"
    )
    op.execute(
        f"CREATE INDEX refund_decisions_caso_idx ON {DECISOES} (tenant_id, refund_case_id, criado_at)"
    )
    op.execute(
        f"COMMENT ON TABLE {DECISOES} IS "
        "'O que o dono decidiu sobre um caso de reembolso (KAM-404), so de acrescentar. A plataforma nao "
        "move dinheiro (ADR-004): reembolsado quer dizer que a loja devolveu da conta dela. Um falhou "
        "deixa o caso aberto; ha no maximo uma decisao final por caso.'"
    )
    _auditar(
        "refund_decisions", DECISOES, "INSERT", "refund.decide", "refund_cases", "NEW.refund_case_id::text",
        "NEW.id::text, NEW.refund_case_id::text, NEW.desfecho, coalesce(NEW.motivo_da_falha, ''), "
        "coalesce(NEW.prova_ref, '')",
    )
    rls.enable_tenant_rls("refund_decisions")
    op.execute(f"REVOKE ALL ON {DECISOES} FROM PUBLIC")
    op.execute(f"GRANT SELECT, INSERT ({', '.join(INSERT_DA_DECISAO)}) ON {DECISOES} TO kamba_app")
    op.execute(f"GRANT SELECT ON {DECISOES} TO kamba_batch, kamba_audit")


def _entradas() -> None:
    op.execute(
        f"""
        CREATE TABLE {ENTRADAS} (
          id                uuid NOT NULL DEFAULT gen_random_uuid(),
          tenant_id         uuid NOT NULL
                            CONSTRAINT bank_entries_tenant_fk REFERENCES platform.tenants (id),
          data_movimento    date NOT NULL,
          valor_minor       bigint NOT NULL
                            CONSTRAINT bank_entries_valor_ck CHECK (valor_minor BETWEEN 1 AND 9007199254740991),
          currency          text NOT NULL DEFAULT 'AOA'
                            CONSTRAINT bank_entries_currency_ck CHECK (currency IN ('AOA')),
          referencia        text NOT NULL DEFAULT ''
                            CONSTRAINT bank_entries_referencia_ck CHECK (referencia ~ '^[0-9A-Z./_-]{{0,40}}$'),
          ordem             integer NOT NULL DEFAULT 1
                            CONSTRAINT bank_entries_ordem_ck CHECK (ordem >= 1),
          origem            text NOT NULL
                            CONSTRAINT bank_entries_origem_ck CHECK (origem IN ('extracto', 'escrita')),
          estado            text NOT NULL DEFAULT 'por_associar'
                            CONSTRAINT bank_entries_estado_ck
                            CHECK (estado IN ('por_associar', 'pagamento', 'excedente', 'fora')),
          order_id          uuid,
          pedido_evento_id  uuid,
          abriu_caso        boolean NOT NULL DEFAULT false,
          versao            integer NOT NULL DEFAULT 1
                            CONSTRAINT bank_entries_versao_ck CHECK (versao >= 1),
          actor_type        text NOT NULL
                            CONSTRAINT bank_entries_actor_type_ck CHECK (actor_type IN ('owner', 'staff')),
          actor_id          text NOT NULL
                            CONSTRAINT bank_entries_actor_id_ck CHECK ({_ACTOR_ID}),
          criado_at         timestamptz NOT NULL DEFAULT now(),
          atualizado_at     timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT bank_entries_pkey PRIMARY KEY (id),
          CONSTRAINT bank_entries_entrada_uq
            UNIQUE (tenant_id, data_movimento, valor_minor, referencia, ordem),
          CONSTRAINT bank_entries_encomenda_do_mesmo_tenant_fk
            FOREIGN KEY (tenant_id, order_id) REFERENCES platform.orders_mirror (tenant_id, id),
          -- So um pagamento ou um excedente tem encomenda. O excedente pediu sempre devolucao;
          -- o pagamento, so quando a transferencia passou do total.
          CONSTRAINT bank_entries_encomenda_ck
            CHECK ((estado IN ('pagamento', 'excedente')) = (order_id IS NOT NULL)),
          CONSTRAINT bank_entries_pedido_ck
            CHECK (CASE estado WHEN 'excedente' THEN pedido_evento_id IS NOT NULL
                               WHEN 'pagamento' THEN true
                               ELSE pedido_evento_id IS NULL END),
          CONSTRAINT bank_entries_abriu_caso_ck
            CHECK (pedido_evento_id IS NOT NULL OR NOT abriu_caso)
        )
        """
    )
    op.execute(
        f"CREATE UNIQUE INDEX bank_entries_pagamento_uq ON {ENTRADAS} (tenant_id, order_id) "
        "WHERE estado = 'pagamento'"
    )
    op.execute(
        f"CREATE UNIQUE INDEX bank_entries_pedido_uq ON {ENTRADAS} (tenant_id, pedido_evento_id) "
        "WHERE pedido_evento_id IS NOT NULL"
    )
    op.execute(
        f"CREATE INDEX bank_entries_estado_idx ON {ENTRADAS} (tenant_id, estado, data_movimento DESC)"
    )
    op.execute(
        f"COMMENT ON TABLE {ENTRADAS} IS "
        "'As entradas do extracto do banco que o dono carrega ou escreve, e a que encomenda pertence cada "
        "uma (KAM-404). Nunca paga uma encomenda (ADR-013). A referencia e um numero: o CHECK trava a forma, "
        "e e o COM que recusa nomes, telefones e IBAN.'"
    )
    op.execute(
        """
        CREATE FUNCTION platform.bank_entries_guardar()
          RETURNS trigger
          LANGUAGE plpgsql
          SET search_path = pg_catalog, platform
        AS $$
        BEGIN
          -- Nada mudou, ou alguem tenta dar a linha a outra loja: quem o recusa e a politica.
          IF NEW IS NOT DISTINCT FROM OLD OR NEW.tenant_id <> OLD.tenant_id THEN
            RETURN NEW;
          END IF;
          -- Associa-se o que esta por associar, e so se desfaz para la. Trocar de encomenda
          -- num passo escondia a primeira associacao.
          IF (OLD.estado = 'por_associar') = (NEW.estado = 'por_associar') THEN
            RAISE EXCEPTION 'bank_entries: de % para % nao se passa; desfaca primeiro', OLD.estado, NEW.estado
              USING ERRCODE = 'check_violation', CONSTRAINT = 'bank_entries_passo_ck';
          END IF;
          NEW.versao := OLD.versao + 1;
          NEW.atualizado_at := now();
          RETURN NEW;
        END;
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION platform.bank_entries_guardar() FROM PUBLIC")
    op.execute(
        f"""
        CREATE TRIGGER bank_entries_guardada
          BEFORE UPDATE ON {ENTRADAS}
          FOR EACH ROW EXECUTE FUNCTION platform.bank_entries_guardar()
        """
    )
    op.execute(f"ALTER TABLE {ENTRADAS} ENABLE ALWAYS TRIGGER bank_entries_guardada")
    # So as associacoes: carregar um extracto de mil linhas nao sao mil actos do dono.
    _auditar(
        "bank_entries", ENTRADAS, "UPDATE", "bank_entry.settle", "bank_entries",
        "NEW.id::text || ':' || NEW.versao::text",
        "NEW.id::text, NEW.versao::text, NEW.estado, coalesce(NEW.order_id::text, ''), "
        "coalesce(NEW.pedido_evento_id::text, ''), NEW.abriu_caso::text, NEW.valor_minor::text, NEW.data_movimento::text, NEW.referencia",
        # Um `UPDATE` que nao muda nada nao e um acto do dono.
        "WHEN (NEW.versao <> OLD.versao) ",
    )
    rls.enable_tenant_rls("bank_entries")
    op.execute(f"REVOKE ALL ON {ENTRADAS} FROM PUBLIC")
    op.execute(
        f"GRANT SELECT, INSERT ({', '.join(INSERT_DA_ENTRADA)}), UPDATE ({', '.join(UPDATE_DA_ENTRADA)}) "
        f"ON {ENTRADAS} TO kamba_app"
    )
    op.execute(f"GRANT SELECT ON {ENTRADAS} TO kamba_batch, kamba_audit")


def _auditar(
    nome: str, tabela: str, verbo: str, accao: str, entidade: str, entidade_id: str, campos: str, quando: str = "",
) -> None:
    """Uma linha no `audit_log` por escrita da aplicacao, na mesma transaccao, com o actor da linha.

    A do superutilizador nao se audita, pela razao medida na `0065`.
    """
    op.execute(
        f"""
        CREATE FUNCTION platform.{nome}_auditar()
          RETURNS trigger
          LANGUAGE plpgsql
          SET search_path = pg_catalog, platform
        AS $$
        BEGIN
          IF (SELECT r.rolsuper FROM pg_catalog.pg_roles r WHERE r.rolname = current_user) THEN
            RETURN NULL;
          END IF;
          PERFORM platform.audit_append(
            NEW.tenant_id, NEW.actor_type, NEW.actor_id, '{accao}', '{entidade}',
            {entidade_id}, NULL,
            sha256(convert_to(concat_ws(chr(31), {campos}), 'UTF8')));
          RETURN NULL;
        END;
        $$
        """
    )
    op.execute(f"REVOKE ALL ON FUNCTION platform.{nome}_auditar() FROM PUBLIC")
    op.execute(
        f"""
        CREATE TRIGGER {nome}_auditada
          AFTER {verbo} ON {tabela}
          FOR EACH ROW {quando}EXECUTE FUNCTION platform.{nome}_auditar()
        """
    )
    op.execute(f"ALTER TABLE {tabela} ENABLE ALWAYS TRIGGER {nome}_auditada")


def _porta() -> None:
    """`true` se fechou agora, `false` se ja estava fechado com o mesmo desfecho."""
    op.execute(
        f"""
        CREATE FUNCTION platform.fechar_caso_de_reembolso(p_tenant_id uuid, p_refund_case_id uuid)
          RETURNS boolean
          LANGUAGE plpgsql SECURITY DEFINER
          SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_caso    {CASOS};
          v_decisao {DECISOES};
          v_estado  text;
        BEGIN
          SELECT * INTO v_caso FROM {CASOS} c
           WHERE c.tenant_id = p_tenant_id AND c.id = p_refund_case_id
             FOR UPDATE;
          IF NOT FOUND THEN
            RAISE EXCEPTION
              'fechar_caso_de_reembolso: o caso % nao existe ou nao e visivel no contexto desta '
              'transaccao (RLS)', p_refund_case_id
              USING ERRCODE = 'check_violation';
          END IF;
          SELECT * INTO v_decisao FROM {DECISOES} d
           WHERE d.tenant_id = p_tenant_id AND d.refund_case_id = p_refund_case_id
             AND d.desfecho <> 'falhou';
          IF NOT FOUND THEN
            RAISE EXCEPTION
              'fechar_caso_de_reembolso: o caso % nao tem decisao final do dono, e a porta nao decide '
              'por ele', p_refund_case_id
              USING ERRCODE = 'check_violation';
          END IF;
          v_estado := CASE v_decisao.desfecho WHEN 'engano' THEN 'recusado' ELSE 'concluido' END;
          IF v_caso.fechado_at IS NOT NULL THEN
            IF v_caso.estado = v_estado THEN
              RETURN false;
            END IF;
            RAISE EXCEPTION
              'fechar_caso_de_reembolso: o caso % ja esta %, e a decisao do dono pede %',
              p_refund_case_id, v_caso.estado, v_estado
              USING ERRCODE = 'check_violation';
          END IF;
          UPDATE {CASOS} c
             SET estado = v_estado, prova_ref = v_decisao.prova_ref, fechado_at = now()
           WHERE c.tenant_id = p_tenant_id AND c.id = p_refund_case_id;
          RETURN true;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {PORTA} IS "
        "'Fecha um caso de reembolso com a decisao final do dono que esta na refund_decisions (KAM-404). "
        "Nao recebe o desfecho: le-o da base. Sem decisao recusa; repetida, nao muda nada. So o kamba_pay "
        "a executa: a refund_cases tem um so dono (fundador, 2026-11-12).'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {PORTA} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {PORTA} TO {PAPEL_DO_PAY}")


def _trocar_a_accao(literais: str) -> None:
    """Troca o dominio da accao com o `FORCE` desligado, que senao a validacao nao via as linhas."""
    op.execute(f"ALTER TABLE {AUDIT_LOG} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {AUDIT_LOG} DROP CONSTRAINT {RESTRICAO_DA_ACCAO}")
    op.execute(
        f"""
        ALTER TABLE {AUDIT_LOG}
          ADD CONSTRAINT {RESTRICAO_DA_ACCAO}
          CHECK (action IN ({literais}))
        """
    )
    op.execute(f"ALTER TABLE {AUDIT_LOG} FORCE ROW LEVEL SECURITY")


def downgrade() -> None:
    """Desce, e **recusa** se ha decisoes, entradas ou linhas de auditoria desta revisao."""
    # Com o `FORCE`, o dono ve zero linhas e a guarda passava sempre (KAM-050).
    for tabela, condicao in (
        (DECISOES, "true"),
        (ENTRADAS, "true"),
        (AUDIT_LOG, "action IN ('refund.decide', 'bank_entry.settle')"),
    ):
        op.execute(f"ALTER TABLE {tabela} NO FORCE ROW LEVEL SECURITY")
        linhas = op.get_bind().exec_driver_sql(f"SELECT count(*) FROM {tabela} WHERE {condicao}").scalar_one()
        op.execute(f"ALTER TABLE {tabela} FORCE ROW LEVEL SECURITY")
        if linhas:
            raise RuntimeError(
                f"downgrade da {revision} recusado: ha {linhas} linha(s) em {tabela} que so esta revisao "
                "explica. Sao o registo de dinheiro que a loja recebeu ou devolveu: exporte-as e decida "
                "antes de descer."
            )
    op.execute(f"DROP FUNCTION {PORTA}")
    _trocar_a_accao(LITERAIS_DE_ACCAO_0107)
    for tabela in ("bank_entries", "refund_decisions"):
        rls.disable_tenant_rls(tabela)
        op.execute(f"DROP TABLE platform.{tabela}")
        op.execute(f"DROP FUNCTION platform.{tabela}_auditar()")
    op.execute("DROP FUNCTION platform.bank_entries_guardar()")
    op.execute(f"ALTER TABLE {CASOS} DROP CONSTRAINT refund_cases_tenant_id_uq")
