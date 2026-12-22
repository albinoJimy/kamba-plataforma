"""Definicoes da loja: a tabela tenant_settings e a accao settings.update (KAM-425).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que e, e o que nao e

Uma definicao da loja e o valor que **um tenant** escolheu para um
comportamento, dentro de limites, sem *deploy*. Nao e a configuracao da
vertical (`registry/*.yaml`, igual para todas as lojas), nem um limite do plano
(`entitlements`), nem um interruptor da plataforma (`KAMBA_*`).

## So de acrescentar: a linha mais recente e o valor

Cada alteracao e uma **linha nova**, com a `versao` seguinte da mesma chave. O
valor em vigor e o da `versao` mais alta; sem linha, ou com `valor` nulo, vale
a omissao da plataforma. Uma tabela so da as tres coisas que o ticket pede:

* o **valor** em vigor, pela chave primaria lida ao contrario;
* o **historico** legivel: quem, quando e para que valor (o `audit_log` so
  guarda *hashes*, e por isso nao chega para o mostrar);
* a **concorrencia**: dois pedidos sobre a mesma versao escrevem a mesma chave
  primaria, e so um entra.

**A versao nao salta**: o `tenant_settings_em_ordem` (`BEFORE INSERT`) recusa uma
que passe da seguinte. Sem ele, um numero alto escrito por engano trancava a
definicao para sempre, porque a aplicacao nao muda nem apaga. As iguais e as de
tras ficam para a chave primaria, para que o `ON CONFLICT DO NOTHING` sirva.

**Duas gravacoes da mesma loja esperam uma pela outra.** O `tenant_settings_em_ordem`
comeca por uma tranca consultiva por tenant (a forma da `0056` e da `0065`): sem ela,
duas transaccoes com mais de uma instrucao tomavam a chave primaria e a cabeca do
`audit_log` por ordens diferentes, e davam `40P01`.

**O limite que fica: grava-se antes de qualquer outra accao auditada da mesma
transaccao**, e em `READ COMMITTED`. Quem audite primeiro ja tem a cabeca da cadeia, e
contra outra gravacao da loja da `40P01`: uma cai inteira e repete-se, sem corrupcao.

**Com varias chaves numa instrucao, menos linhas gravadas do que pedidas e um
conflito**, e quem escreve desfaz a transaccao: o `ON CONFLICT DO NOTHING` sozinho
gravava metade.

## As chaves e os limites nao estao na base

O `CHECK` fecha a **forma** da chave e do valor, e nao a lista das chaves nem os
limites de cada uma: esses vivem no catalogo versionado do codigo. Se
estivessem aqui, cada definicao nova pedia uma revisao, e so pode haver uma por
fundir de cada vez. E a escolha da `entitlements.modulo`.

## Nenhum texto livre

O `valor` e um booleano, um inteiro nao negativo que o JavaScript le exacto, ou
um codigo (`^[a-z][a-z0-9_]{0,63}$`). A base recusa frases, espacos, maiusculas
e pontuacao, e **nao sabe** se um inteiro e um telefone ou se um codigo e um
nome: isso fecha-o o catalogo, com o tipo, os limites e a lista de codigos de
cada chave. O que e texto da loja tem tabela propria, com a finalidade dela. Uma loja com pontos de levantamento, zonas ou contas bancarias tambem nao
as guarda aqui, porque uma encomenda tem de as apontar por FK.

## A auditoria e um *trigger*

O `tenant_settings_auditado` (`AFTER INSERT`, `ENABLE ALWAYS`) escreve a linha
`settings.update` na cadeia do tenant: nao ha escrita sem registo. O
`payload_hash` cobre a chave, a versao e o valor, e a linha da tabela confere-se
com ele. **A escrita pelo superutilizador nao se audita**, pela razao medida na
`0065`: as sementes das suites escrevem com ele e *committed*, e uma linha de
`audit_log` tirava-lhes a descida. O superutilizador desliga qualquer *trigger*.

## Privilegios

O `kamba_app` le e insere por coluna: **nao escolhe o `criado_at`**, nao muda e
nao apaga. O `kamba_batch` so tem o `DELETE` da purga do encerramento, e o
`SELECT` do `tenant_id` que o filtro dela pede (a forma da `0086`). O
`kamba_pay_encomendas` le a chave, a versao e o valor, sem o autor: o ticket pede a
mesma leitura no COM, no PAY e no AGR, e sem isto a primeira definicao de pagamento
pedia outra revisao. O COM e o AGR leem como `kamba_app`.

## O `downgrade`

**Recusa** se o `audit_log` ja tem linhas `settings.update`: o registo e
*append-only* e o dominio da `0099` nao as aceita. Sem elas, larga a tabela com
as definicoes das lojas, que voltam todas a omissao. As que o superutilizador
tenha escrito nao se auditam, e por isso **nao fazem recusar**: saem com a tabela.
"""

from __future__ import annotations

from alembic import op

import rls

revision = "0107"
down_revision = "0106"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao conhece a tabela nem a accao.
fase = "expand"

TABELA = "platform.tenant_settings"

AUDIT_LOG = "platform.audit_log"
RESTRICAO_DA_ACCAO = "audit_log_action"

#: O dominio da accao da `0099` (vinte e tres), e o de agora, com a nova no fim.
#: Por extenso, porque o *gate* 3b le a revisao sem a correr e nao resolve um
#: `", ".join(...)` (a licao da `0006`).
LITERAIS_DE_ACCAO_0099 = (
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
    "'settings.update'"
)


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE {TABELA} (
          tenant_id   uuid NOT NULL
                      CONSTRAINT tenant_settings_tenant_fk REFERENCES platform.tenants (id),
          chave       text NOT NULL
                      CONSTRAINT tenant_settings_chave_ck
                      CHECK (chave ~ '^[a-z][a-z0-9_]{{0,39}}\\.[a-z][a-z0-9_]{{0,59}}$'),
          versao      integer NOT NULL
                      CONSTRAINT tenant_settings_versao_ck CHECK (versao >= 1),
          valor       jsonb
                      CONSTRAINT tenant_settings_valor_ck
                      -- O `CASE` e a ordem: o `::numeric` de um texto levantava
                      -- erro em vez de recusar. O `null` do JSON nao e o nulo da
                      -- coluna, e recusa-se: a omissao escreve-se de uma maneira.
                      CHECK (valor IS NULL
                             OR CASE jsonb_typeof(valor)
                                  WHEN 'boolean' THEN true
                                  WHEN 'number' THEN (valor #>> '{{}}')::numeric
                                         BETWEEN 0 AND 9007199254740991
                                     AND (valor #>> '{{}}') ~ '^[0-9]+$'
                                  WHEN 'string' THEN (valor #>> '{{}}') ~ '^[a-z][a-z0-9_]{{0,63}}$'
                                  ELSE false END),
          actor_type  text NOT NULL
                      CONSTRAINT tenant_settings_actor_type_ck
                      CHECK (actor_type IN ('owner', 'staff', 'system')),
          actor_id    text NOT NULL
                      CONSTRAINT tenant_settings_actor_id_ck
                      -- Um identificador interno. Sem `@` e nao so digitos: um
                      -- e-mail ou um telefone ficavam copiados no `audit_log`,
                      -- que nao se apaga.
                      CHECK (actor_id ~ '^[A-Za-z0-9][A-Za-z0-9_.:=/+-]{{0,119}}$'
                             AND actor_id !~ '^[0-9]+$'),
          criado_at   timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT tenant_settings_pkey PRIMARY KEY (tenant_id, chave, versao)
        )
        """
    )
    op.execute(
        f"COMMENT ON TABLE {TABELA} IS "
        "'As definicoes de cada loja (KAM-425), so de acrescentar: vale a linha da versao mais "
        "alta de cada chave, e sem linha ou com valor nulo vale a omissao da plataforma. As chaves "
        "e os limites vivem no catalogo do codigo. Nunca texto livre nem dados de cliente.'"
    )
    _ordenar()
    _auditar()
    _trocar_a_accao(LITERAIS_DE_ACCAO)

    rls.enable_tenant_rls("tenant_settings")
    op.execute(f"REVOKE ALL ON {TABELA} FROM PUBLIC")
    op.execute(f"GRANT SELECT ON {TABELA} TO kamba_app")
    op.execute(
        f"GRANT INSERT (tenant_id, chave, versao, valor, actor_type, actor_id) ON {TABELA} TO kamba_app"
    )
    op.execute(f"GRANT SELECT (tenant_id, chave, versao, valor) ON {TABELA} TO kamba_pay_encomendas")
    op.execute(f"GRANT SELECT (tenant_id), DELETE ON {TABELA} TO kamba_batch")


def _ordenar() -> None:
    """Recusa uma versao que salte a seguinte. `SECURITY INVOKER`: le sob a RLS do tenant."""
    op.execute(
        """
        CREATE FUNCTION platform.tenant_settings_ordenar()
          RETURNS trigger
          LANGUAGE plpgsql
          SET search_path = pg_catalog, platform
        AS $$
        BEGIN
          PERFORM pg_advisory_xact_lock(hashtextextended('tenant_settings:' || NEW.tenant_id::text, 0));
          IF NEW.versao > 1 AND NOT EXISTS (
            SELECT 1 FROM platform.tenant_settings s
             WHERE s.tenant_id = NEW.tenant_id AND s.chave = NEW.chave AND s.versao = NEW.versao - 1
          ) THEN
            RAISE EXCEPTION 'tenant_settings: a versao % salta a seguinte', NEW.versao
              USING ERRCODE = 'check_violation', CONSTRAINT = 'tenant_settings_em_ordem';
          END IF;
          RETURN NEW;
        END;
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION platform.tenant_settings_ordenar() FROM PUBLIC")
    op.execute(
        f"""
        CREATE TRIGGER tenant_settings_em_ordem
          BEFORE INSERT ON {TABELA}
          FOR EACH ROW EXECUTE FUNCTION platform.tenant_settings_ordenar()
        """
    )
    op.execute(f"ALTER TABLE {TABELA} ENABLE ALWAYS TRIGGER tenant_settings_em_ordem")


def _auditar() -> None:
    """Cada escrita no `audit_log`, na mesma transaccao, com o actor da linha."""
    op.execute(
        """
        CREATE FUNCTION platform.tenant_settings_auditar()
          RETURNS trigger
          LANGUAGE plpgsql
          SET search_path = pg_catalog, platform
        AS $$
        BEGIN
          IF (SELECT r.rolsuper FROM pg_catalog.pg_roles r WHERE r.rolname = current_user) THEN
            RETURN NULL;
          END IF;
          PERFORM platform.audit_append(
            NEW.tenant_id, NEW.actor_type, NEW.actor_id, 'settings.update', 'tenant_settings',
            NEW.chave || ':' || NEW.versao::text, NULL,
            sha256(convert_to(
              NEW.chave || chr(31) || NEW.versao::text || chr(31) || coalesce(NEW.valor::text, ''),
              'UTF8')));
          RETURN NULL;
        END;
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION platform.tenant_settings_auditar() FROM PUBLIC")
    op.execute(
        f"""
        CREATE TRIGGER tenant_settings_auditado
          AFTER INSERT ON {TABELA}
          FOR EACH ROW EXECUTE FUNCTION platform.tenant_settings_auditar()
        """
    )
    op.execute(f"ALTER TABLE {TABELA} ENABLE ALWAYS TRIGGER tenant_settings_auditado")


def _trocar_a_accao(literais: str) -> None:
    """Troca o `CHECK` da accao, com `NO FORCE` a volta (a armadilha da `0038`, como a `0086`)."""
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
    """Desce, e **recusa** se o `audit_log` ja tem linhas `settings.update`."""
    # A contagem corre com o `FORCE` desligado: com ele, o dono ve zero linhas e a
    # guarda passava sempre (a armadilha que o KAM-050 mediu na `0038`).
    op.execute(f"ALTER TABLE {AUDIT_LOG} NO FORCE ROW LEVEL SECURITY")
    linhas = (
        op.get_bind()
        .exec_driver_sql("SELECT count(*) FROM platform.audit_log WHERE action = 'settings.update'")
        .scalar_one()
    )
    if linhas:
        op.execute(f"ALTER TABLE {AUDIT_LOG} FORCE ROW LEVEL SECURITY")
        raise RuntimeError(
            f"downgrade da 0107 recusado: ha {linhas} linha(s) de audit_log com accao "
            "settings.update e o dominio da 0099 nao as aceita. O audit_log e append-only e "
            "nenhum papel tem DELETE: exporte a cadeia e decida o que fazer a essas linhas "
            "antes de descer."
        )
    _trocar_a_accao(LITERAIS_DE_ACCAO_0099)
    rls.disable_tenant_rls("tenant_settings")
    op.execute(f"DROP TABLE {TABELA}")
    op.execute("DROP FUNCTION platform.tenant_settings_auditar()")
    op.execute("DROP FUNCTION platform.tenant_settings_ordenar()")
