"""As accoes da sessao de acesso de excepcao escrevem-se no `audit_log` (KAM-263).

Revisao: 0099
Anterior: 0098

Decisao do fundador de 2026-11-27 (bloco do KAM-262): a opcao 3, com perfil por
chave, e a resposta (a) a pergunta 3 — uma linha por accao no `audit_log`, escrita
antes de a accao correr, com falha fechada. O portao do *host*
(`infra/modules/host-base/kamba_breakglass.py`) passa a correr, dentro de uma
sessao aberta, as accoes do perfil da chave: o estado dos servicos, os registos e
o reinicio de um servico, e a entrada num contentor.

Esta revisao traz o lado da base, e e pequena: a accao nova, e as duas pecas da
`0093` que a conhecem.

    breakglass.action       a accao, no dominio de `audit_log.action` (a vigesima
                            terceira, emenda 1.164 do dicionario).
    breakglass_registar     a porta da `0093`, que passa a aceitar as tres accoes
                            de *break-glass*. O corpo e o mesmo; muda a lista.
    breakglass_registo      a politica da `0093`, com a mesma lista.

## O que nao muda

O papel, os privilegios e a forma da linha. O `kamba_breakglass` continua sem
privilegio de tabela e com o `EXECUTE` so desta porta; o `CREATE OR REPLACE`
mantem os `GRANT` da funcao, e o `ALTER POLICY` mantem o papel da politica. A
linha continua sem tenant, com `actor_type = 'staff'` e `entity = 'host'`, e o
encadeamento continua do *trigger* `audit_encadear`.

O que distingue as accoes umas das outras (qual, sobre que servico, de que
sessao) vai no `payload_hash`, como a razao e o prazo da abertura: o `audit_log`
so guarda *hashes* e identificadores (`docs/tecnica/08` §7.1).
"""

from __future__ import annotations

from alembic import op

revision = "0099"
down_revision = "0098"
branch_labels = None
depends_on = None

AUDIT_LOG = "platform.audit_log"
RESTRICAO_DA_ACCAO = "audit_log_action"
ACCAO_NOVA = "breakglass.action"

#: A porta da `0093`, com a assinatura completa.
PORTA = "platform.breakglass_registar(text, text, text, bytea)"

#: A politica do dono da `0093`, e a variavel que a abre.
POLITICA = "breakglass_registo"
VARIAVEL = "app.registo_breakglass"

#: O dominio da accao da `0093` (vinte e duas), e o de agora, com a nova no fim.
#: Por extenso, porque o *gate* 3b le a revisao sem a correr e nao resolve um
#: `", ".join(...)` (a licao da `0006`).
LITERAIS_DE_ACCAO_0093 = (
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
    "'breakglass.close'"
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
    "'breakglass.action'"
)

#: As accoes que a porta e a politica aceitam: as duas da `0093` e as tres de agora.
LITERAIS_DO_BREAKGLASS_0093 = "'breakglass.open', 'breakglass.close'"
LITERAIS_DO_BREAKGLASS = "'breakglass.open', 'breakglass.close', 'breakglass.action'"

#: O comentario da porta, antes e depois.
COMENTARIO_0093 = (
    "Escreve breakglass.open ou breakglass.close na cadeia de plataforma do\n"
    "         audit_log, com actor_type staff e entity host. A porta do portao do host\n"
    "         (infra/modules/host-base/kamba_breakglass.py). SECURITY DEFINER porque o\n"
    "         kamba_breakglass nao tem INSERT em tabela nenhuma; o encadeamento e do\n"
    "         trigger audit_encadear, como nas outras linhas (KAM-259)."
)
COMENTARIO = (
    "Escreve breakglass.open, breakglass.close ou breakglass.action na cadeia de\n"
    "         plataforma do audit_log, com actor_type staff e entity host. A porta do\n"
    "         portao do host (infra/modules/host-base/kamba_breakglass.py). SECURITY\n"
    "         DEFINER porque o kamba_breakglass nao tem INSERT em tabela nenhuma; o\n"
    "         encadeamento e do trigger audit_encadear, como nas outras linhas\n"
    "         (KAM-259, KAM-263)."
)


def upgrade() -> None:
    _trocar_a_accao(LITERAIS_DE_ACCAO)
    _politica(LITERAIS_DO_BREAKGLASS)
    _porta(LITERAIS_DO_BREAKGLASS, "breakglass.open, breakglass.close e breakglass.action (KAM-263)")
    _comentario(COMENTARIO)


def _trocar_a_accao(literais: str) -> None:
    """Troca o `CHECK` da accao, com `NO FORCE` a volta (a armadilha da `0038`)."""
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


def _politica(literais: str) -> None:
    """A mesma politica da `0093`, com a lista nova. O `ALTER` mantem o papel."""
    op.execute(
        f"ALTER POLICY {POLITICA} ON {AUDIT_LOG} "
        f"WITH CHECK (tenant_id IS NULL AND action IN ({literais}) "
        f"AND current_setting('{VARIAVEL}', true) = 'on')"
    )


def _porta(literais: str, mensagem: str) -> None:
    """A porta da `0093`, com a lista nova. O `CREATE OR REPLACE` mantem os `GRANT`.

    O corpo e o da `0093` palavra por palavra, menos a lista e a mensagem: o
    `search_path` sem `public`, a variavel ligada antes do `INSERT` e desligada
    depois, e a accao conferida aqui e outra vez pela politica.
    """
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION platform.breakglass_registar(
          p_accao text, p_actor text, p_host text, p_payload_hash bytea)
          RETURNS void
          LANGUAGE plpgsql SECURITY DEFINER
          SET search_path = pg_catalog, platform AS $func$
        BEGIN
          IF p_accao IS NULL OR p_accao NOT IN ({literais}) THEN
            RAISE EXCEPTION
              'breakglass_registar: so {mensagem}'
              USING ERRCODE = 'check_violation';
          END IF;
          PERFORM set_config('app.registo_breakglass', 'on', true);
          INSERT INTO platform.audit_log
            (tenant_id, actor_type, actor_id, action, entity, entity_id, turn_id, payload_hash)
          VALUES (NULL, 'staff', p_actor, p_accao, 'host', p_host, NULL, p_payload_hash);
          PERFORM set_config('app.registo_breakglass', 'off', true);
        END
        $func$
        """
    )


def _comentario(texto: str) -> None:
    op.execute(f"COMMENT ON FUNCTION {PORTA} IS\n        '{texto}'")


def downgrade() -> None:
    # A contagem corre com o `FORCE` desligado: com ele, o dono ve zero linhas e
    # a guarda passava sempre (a armadilha que o KAM-050 mediu na `0038`).
    op.execute(f"ALTER TABLE {AUDIT_LOG} NO FORCE ROW LEVEL SECURITY")
    linhas = (
        op.get_bind()
        .exec_driver_sql(
            "SELECT count(*) FROM platform.audit_log WHERE action = 'breakglass.action'"
        )
        .scalar_one()
    )
    op.execute(f"ALTER TABLE {AUDIT_LOG} FORCE ROW LEVEL SECURITY")
    if linhas:
        raise RuntimeError(
            f"downgrade da 0099 recusado: ha {linhas} linha(s) de audit_log com "
            f"accao {ACCAO_NOVA} e o dominio da 0093 nao as aceita. O audit_log e "
            "append-only e nenhum papel tem DELETE: exporte a cadeia e decida o que "
            "fazer a essas linhas antes de descer."
        )
    _porta(LITERAIS_DO_BREAKGLASS_0093, "breakglass.open e breakglass.close (KAM-259)")
    _comentario(COMENTARIO_0093)
    _politica(LITERAIS_DO_BREAKGLASS_0093)
    _trocar_a_accao(LITERAIS_DE_ACCAO_0093)
