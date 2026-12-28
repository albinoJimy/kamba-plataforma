"""As fichas que se juntaram com as que o lote ja conhece (KAM-570).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

Um *hold* aponta para uma ficha, e juntar duas passa os ficheiros para a que fica. O `kamba_batch` nao le a
`contacts` (e o cofre de identidade, e ele tem `BYPASSRLS`): a funcao devolve so os `contact_id` ligados por
`merged_into`, nos dois sentidos, aos que lhe derem.

`SECURITY DEFINER` corre como o dono, que o `FORCE` tambem obriga: por isso poe o contexto da loja pedida, e repoe o
que havia.
"""

from __future__ import annotations

from alembic import op

revision = "0200"
down_revision = "0199"
branch_labels = None
depends_on = None

fase = "expand"

FUNCAO = "platform.fichas_do_mesmo_cliente(uuid, uuid[])"


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION platform.fichas_do_mesmo_cliente(p_tenant_id uuid, p_contactos uuid[]) RETURNS uuid[]
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_antes text := coalesce(current_setting('app.tenant_id', true), '');
          v_fichas uuid[];
        BEGIN
          PERFORM set_config('app.tenant_id', p_tenant_id::text, true);
          -- `UNION` e nao `UNION ALL`: sem repetidas, uma cadeia de qualquer tamanho acaba.
          WITH RECURSIVE fichas(contacto) AS (
            SELECT unnest(p_contactos)
            UNION
            SELECT CASE WHEN k.contact_id = f.contacto THEN k.merged_into ELSE k.contact_id END
              FROM fichas f JOIN platform.contacts k ON k.contact_id = f.contacto OR k.merged_into = f.contacto
             WHERE k.tenant_id = p_tenant_id AND k.merged_into IS NOT NULL)
          SELECT array_agg(contacto) INTO v_fichas FROM fichas;
          PERFORM set_config('app.tenant_id', v_antes, true);
          RETURN coalesce(v_fichas, ARRAY[]::uuid[]);
        END
        $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {FUNCAO} IS "
        "'As fichas de uma loja juntas com as dadas, incluindo as dadas (KAM-570). SECURITY DEFINER para o "
        "kamba_batch seguir uma juncao sem ler a contacts.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {FUNCAO} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FUNCAO} TO kamba_batch")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {FUNCAO}")
