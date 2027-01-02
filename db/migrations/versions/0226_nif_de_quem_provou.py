"""So um registo com o telefone provado reserva o NIF (KAM-662).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que faltava

Quem se enganava no telefone ao registar a loja ficava preso: o registo por provar reservava o NIF, e cada nova tentativa,
mesmo com o numero certo, mandava o codigo para o numero errado. Da mesma maneira, qualquer pessoa prendia o NIF de outra
loja sem provar nada.

## O que muda

```text
onboarding_nif_vivo          deixa de contar `registo` e `otp_pendente`: reserva o NIF quem provou o telefone
onboarding_nif_por_provar    novo: o mesmo NIF com o mesmo telefone continua a ser um so registo por provar
registo_caso_vivo_por_nif    o mesmo predicado do primeiro indice
```

Os registos por provar que ja existem deixam de prender o NIF logo que a revisao corre.

O `downgrade` volta ao indice antigo, e **falha sozinho** se entretanto houver dois registos vivos com o mesmo NIF: fecha-se
primeiro o que nao provou.
"""

from __future__ import annotations

from alembic import op

revision = "0226"
down_revision = "0225"
branch_labels = None
depends_on = None
# O codigo anterior corre com a base nova: deixa de encontrar os por provar, e com outro telefone cria outro registo. Com o
# mesmo telefone leva um erro do servidor, ate o codigo novo entrar.
fase = "expand"

CASOS = "platform.onboarding_case"


def upgrade() -> None:
    op.execute("DROP INDEX platform.onboarding_nif_vivo")
    op.execute(
        f"CREATE UNIQUE INDEX onboarding_nif_vivo ON {CASOS} (nif_hmac) "
        "WHERE fase NOT IN ('registo', 'otp_pendente', 'rejeitado', 'abandonado', 'cancelado')"
    )
    op.execute(
        f"CREATE UNIQUE INDEX onboarding_nif_por_provar ON {CASOS} (nif_hmac, phone_hmac) "
        "WHERE fase IN ('registo', 'otp_pendente')"
    )
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION platform.registo_caso_vivo_por_nif(p_nif_hmac text)
          RETURNS TABLE (id uuid, tenant_id uuid)
          LANGUAGE plpgsql SECURITY DEFINER
          SET search_path = pg_catalog, platform AS $func$
        BEGIN
          PERFORM set_config('app.registo_busca', 'on', true);
          RETURN QUERY SELECT c.id, c.tenant_id FROM {CASOS} c
           WHERE c.nif_hmac = decode(p_nif_hmac, 'hex')
             AND c.fase NOT IN ('registo', 'otp_pendente', 'rejeitado', 'abandonado', 'cancelado');
          PERFORM set_config('app.registo_busca', 'off', true);
          RETURN;
        END
        $func$
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX platform.onboarding_nif_vivo")
    op.execute(
        f"CREATE UNIQUE INDEX onboarding_nif_vivo ON {CASOS} (nif_hmac) "
        "WHERE fase NOT IN ('rejeitado', 'abandonado', 'cancelado')"
    )
    op.execute("DROP INDEX platform.onboarding_nif_por_provar")
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION platform.registo_caso_vivo_por_nif(p_nif_hmac text)
          RETURNS TABLE (id uuid, tenant_id uuid)
          LANGUAGE plpgsql SECURITY DEFINER
          SET search_path = pg_catalog, platform AS $func$
        BEGIN
          PERFORM set_config('app.registo_busca', 'on', true);
          RETURN QUERY SELECT c.id, c.tenant_id FROM {CASOS} c
           WHERE c.nif_hmac = decode(p_nif_hmac, 'hex')
             AND c.fase NOT IN ('rejeitado', 'abandonado', 'cancelado');
          PERFORM set_config('app.registo_busca', 'off', true);
          RETURN;
        END
        $func$
        """
    )
