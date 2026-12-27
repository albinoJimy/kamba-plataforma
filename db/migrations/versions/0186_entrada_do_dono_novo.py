"""O codigo de entrada segue o dono que trocou de numero (KAM-545).

O telefone do registo escreve-se uma vez, no `INSERT` do caso, e a troca de numero (KAM-223) nao o muda. Era para
ele que iam os codigos de entrada: depois de uma troca feita, o numero antigo entrava na loja e o novo nao.

```text
telefone_enc                     o numero novo, cifrado, guardado quando ele prova a posse
onboarding_otp.destinos          a que numero foi o codigo, por HMAC
registo_casos_do_dono(hmac)      os registos vivos cujo dono, hoje, tem este telefone
```

**O telefone do registo fica como estava.** E ele que diz qual e o numero da loja (KAM-093, KAM-216), e a troca e
do dono, nao do numero que vende.

**So a troca pendente ou feita guarda o numero cifrado**, e quem o tira e o codigo: cancelada, sai; feita outra, sai o
da anterior. **Sem `CHECK` que o obrigue, de proposito**: o codigo anterior cancela sem saber da coluna, e o `CHECK`
recusava-lhe o cancelamento durante uma instalacao. Uma troca feita pelo codigo anterior fica com a coluna a nulo:
nenhuma sessao da loja serve ate o dono escrever o numero novo, que entra pelo HMAC e nessa altura se guarda. Ate la,
os caminhos que mandam o codigo sem o dono escrever o numero nao o mandam a ninguem.

O `kamba_app` passa a ler da troca o que decide a entrada, dentro da loja do contexto. Nao le o desafio nem o HMAC
do numero antigo, e nao escreve nada.

O `downgrade` apaga os numeros cifrados e os destinos. Com o codigo anterior, os codigos voltam a ir para o telefone do registo.
"""

from __future__ import annotations

from alembic import op

revision = "0186"
down_revision = "0177"
branch_labels = None
depends_on = None
# So alarga: a versao anterior nao le nem escreve as colunas, e a funcao e nova.
fase = "expand"

CASOS = "platform.onboarding_case"
TROCAS = "platform.owner_phone_changes"
OTP = "platform.onboarding_otp"
#: As fases fora do «vivo», como na `0084`.
FASES_MORTAS = "'cancelado', 'rejeitado', 'abandonado'"
FUNCAO = "platform.registo_casos_do_dono(text)"
LE_O_APP = "change_id, tenant_id, telefone_hmac, estado, decidido_at, telefone_enc"


def upgrade() -> None:
    op.execute(f"ALTER TABLE {TROCAS} ADD COLUMN telefone_enc bytea")
    op.execute(f"ALTER TABLE {OTP} ADD COLUMN destinos text[]")
    op.execute(
        f"COMMENT ON COLUMN {OTP}.destinos IS "
        "'Os HMAC do numero a que o codigo foi (KAM-545), um por chave do anel. Depois de uma troca, um codigo que "
        "nao foi ao numero do dono, ou que nao diz a que numero foi, nao serve.'"
    )
    op.execute(f"GRANT INSERT (destinos), UPDATE (destinos) ON {OTP} TO kamba_app")
    op.execute(
        f"COMMENT ON COLUMN {TROCAS}.telefone_enc IS "
        "'O numero novo, cifrado com a KEK do telefone do caso e com esta troca no contexto (KAM-545). "
        "Nulo antes da prova, depois de cancelada, e nas trocas feitas pelo codigo anterior.'"
    )
    # Cada pedido do painel pergunta se houve troca, e a busca pelo telefone nao tem loja no contexto.
    op.execute(
        f"CREATE INDEX owner_phone_changes_feitas_idx ON {TROCAS} (tenant_id, decidido_at DESC) WHERE estado = 'feita'"
    )
    op.execute(f"CREATE INDEX owner_phone_changes_telefone_idx ON {TROCAS} (telefone_hmac) WHERE estado = 'feita'")
    op.execute(f"GRANT UPDATE (telefone_enc) ON {TROCAS} TO kamba_identity")
    op.execute(f"GRANT SELECT ({LE_O_APP}) ON {TROCAS} TO kamba_app")
    # A mesma porta das buscas da `0084`: so dentro da funcao, e so para quem a possui.
    op.execute(
        f"CREATE POLICY registo_busca ON {TROCAS} FOR SELECT TO kamba_migrator "
        "USING (current_setting('app.registo_busca', true) = 'on')"
    )
    op.execute(
        f"""
        CREATE FUNCTION platform.registo_casos_do_dono(p_phone_hmac text)
          RETURNS TABLE (id uuid, tenant_id uuid)
          LANGUAGE plpgsql SECURITY DEFINER
          SET search_path = pg_catalog, platform AS $func$
        BEGIN
          PERFORM set_config('app.registo_busca', 'on', true);
          -- Dois ramos e nao um `OR`: assim cada um usa o seu indice, e esta busca corre sem sessao.
          RETURN QUERY SELECT x.id, x.tenant_id FROM (
            SELECT c.id, c.tenant_id, c.criado_at FROM {CASOS} c
             WHERE c.phone_hmac = decode(p_phone_hmac, 'hex') AND c.fase NOT IN ({FASES_MORTAS})
               AND NOT EXISTS (SELECT 1 FROM {TROCAS} t WHERE t.tenant_id = c.tenant_id AND t.estado = 'feita')
            UNION ALL
            SELECT c.id, c.tenant_id, c.criado_at FROM {TROCAS} t JOIN {CASOS} c ON c.tenant_id = t.tenant_id
             WHERE t.estado = 'feita' AND t.telefone_hmac = p_phone_hmac AND c.fase NOT IN ({FASES_MORTAS})
               AND NOT EXISTS (SELECT 1 FROM {TROCAS} n WHERE n.tenant_id = t.tenant_id AND n.estado = 'feita'
                                  AND (n.decidido_at, n.change_id) > (t.decidido_at, t.change_id))) x
           ORDER BY x.criado_at, x.id;
          PERFORM set_config('app.registo_busca', 'off', true);
          RETURN;
        END
        $func$
        """
    )
    op.execute(f"REVOKE ALL ON FUNCTION {FUNCAO} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FUNCAO} TO kamba_app")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {FUNCAO}")
    op.execute(f"DROP POLICY registo_busca ON {TROCAS}")
    op.execute(f"REVOKE SELECT ({LE_O_APP}) ON {TROCAS} FROM kamba_app")
    op.execute(f"REVOKE UPDATE (telefone_enc) ON {TROCAS} FROM kamba_identity")
    op.execute("DROP INDEX platform.owner_phone_changes_telefone_idx")
    op.execute("DROP INDEX platform.owner_phone_changes_feitas_idx")
    op.execute(f"ALTER TABLE {TROCAS} DROP COLUMN telefone_enc")
    op.execute(f"ALTER TABLE {OTP} DROP COLUMN destinos")
