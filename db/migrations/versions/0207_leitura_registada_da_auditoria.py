"""KAM-601: quem le o registo de auditoria de uma loja deixa la o nome antes de o ler.

O criterio 9 do KAM-012 pede leitura «so por papel de auditoria, com registo da propria leitura». O `kamba_audit`
lia a tabela por `SELECT` directo e nada ficava escrito. Passa a ler por duas portas, e perde o `SELECT`:

    audit_leitura_abrir(loja, quem, motivo)   escreve a linha `audit.read` na cadeia da loja e devolve uma chave
    audit_leitura_linhas(loja, chave)         devolve as linhas e a cabeca da cadeia, se a abertura ja foi confirmada

**Sao duas e nao uma porque um `ROLLBACK` apagava o registo e deixava a leitura feita.** A segunda so aceita uma
abertura com `criado_at` anterior a transaccao que le: o `criado_at` e o `now()` de quem escreveu, igual dentro da
mesma transaccao, logo uma linha mais antiga e visivel ja esta confirmada. A abertura vale quinze minutos (proposta).

**A chave e aleatoria e a linha guarda so o resumo dela**, no `payload_hash`: com o numero da linha, que e seguido,
outra pessoa com o mesmo papel lia pela abertura da primeira e sem registo seu.

A abertura por confirmar segura a cabeca da cadeia, e as escritas daquela loja esperam. Por isso corta-se ao fim de dez
segundos parada (proposta).

O que isto nao faz, dito aqui: o nome de quem le e declarado, porque o papel e um so; e o `kamba_batch` continua com
`SELECT`, porque a verificacao nocturna e as purgas leem o registo sem pessoa nenhuma (docs/auditoria.md §7).
"""

from __future__ import annotations

from alembic import op

revision = "0207"
down_revision = "0206"
branch_labels = None
depends_on = None
# Retira o `SELECT` ao `kamba_audit`. Nenhum processo instalado usa esse papel: so o `db/auditoria.py --papel audit`,
# a mao, e o desta versao ja le pelas portas. Nao leva `depois_de`: nenhuma versao anterior deixou de usar o `SELECT`, e
# escrever uma era inventa-la. O `release prod` recusa-a sobre uma producao ja instalada, e quem la chegar decide.
fase = "contract"

ABRIR = "platform.audit_leitura_abrir(uuid, text, text)"
LINHAS = "platform.audit_leitura_linhas(uuid, uuid)"


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION platform.audit_leitura_abrir(p_tenant uuid, p_quem text, p_motivo text)
          RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_antes text := coalesce(current_setting('app.tenant_id', true), '');
          v_chave uuid := gen_random_uuid();
        BEGIN
          IF p_tenant IS NULL OR p_quem IS NULL OR p_quem !~ '^[A-Za-z0-9][A-Za-z0-9._:+/=@-]{2,127}$'
             OR p_motivo IS NULL OR p_motivo !~ '^[A-Za-z0-9][A-Za-z0-9._-]{2,63}$' THEN
            RAISE EXCEPTION 'audit_leitura_abrir: faltam a loja, quem le ou o motivo, ou tem outra forma (KAM-601)'
              USING ERRCODE = 'check_violation';
          END IF;
          PERFORM set_config('app.tenant_id', p_tenant::text, true);
          -- Um engano no identificador respondia «cadeia intacta» sobre nada, e deixava uma cadeia que nao se apaga.
          IF NOT EXISTS (SELECT 1 FROM platform.tenants t WHERE t.id = p_tenant)
             AND NOT EXISTS (SELECT 1 FROM platform.audit_heads h WHERE h.tenant_id = p_tenant) THEN
            RAISE EXCEPTION 'audit_leitura_abrir: essa loja nao existe (KAM-601)' USING ERRCODE = 'no_data_found';
          END IF;
          PERFORM set_config('idle_in_transaction_session_timeout', '10s', true);
          INSERT INTO platform.audit_log
            (tenant_id, actor_type, actor_id, action, entity, entity_id, turn_id, payload_hash)
          VALUES (p_tenant, 'staff', p_quem, 'audit.read', 'audit_log', p_motivo, NULL,
                  sha256(convert_to(v_chave::text, 'UTF8')));
          PERFORM set_config('app.tenant_id', v_antes, true);
          RETURN v_chave;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {ABRIR} IS 'Regista que uma pessoa vai ler o audit_log de uma loja, antes de o ler: "
        "escreve audit.read na cadeia dela e devolve a chave que a audit_leitura_linhas pede, de que so fica o resumo. SECURITY "
        "DEFINER porque o kamba_audit nao escreve em tabela nenhuma (KAM-601).'"
    )
    op.execute(
        """
        CREATE FUNCTION platform.audit_leitura_linhas(p_tenant uuid, p_chave uuid)
          RETURNS TABLE (tenant_id uuid, id bigint, criado_at timestamptz, actor_type text, actor_id text, action text,
                         entity text, entity_id text, turn_id text, payload_hash bytea, prev_hash bytea,
                         row_hash bytea, cabeca bytea)
          LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_antes text := coalesce(current_setting('app.tenant_id', true), '');
        BEGIN
          IF p_tenant IS NULL OR p_chave IS NULL THEN
            RAISE EXCEPTION 'audit_leitura_linhas: faltam a loja ou a abertura (KAM-601)'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          PERFORM set_config('app.tenant_id', p_tenant::text, true);
          -- `criado_at < now()`: a abertura e de outra transaccao, e se a vemos esta confirmada.
          IF NOT EXISTS (SELECT 1 FROM platform.audit_log a
                          WHERE a.tenant_id = p_tenant AND a.payload_hash = sha256(convert_to(p_chave::text, 'UTF8'))
                            AND a.action = 'audit.read' AND a.entity = 'audit_log' AND a.actor_type = 'staff'
                            AND a.criado_at < now() AND a.criado_at > now() - interval '15 minutes') THEN
            RAISE EXCEPTION 'audit_leitura_linhas: a leitura nao foi aberta, nao foi confirmada ou ja passou (KAM-601)'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          RETURN QUERY
            SELECT a.tenant_id, a.id, a.criado_at, a.actor_type, a.actor_id, a.action, a.entity, a.entity_id,
                   a.turn_id, a.payload_hash, a.prev_hash, a.row_hash,
                   (SELECT h.last_hash FROM platform.audit_heads h WHERE h.tenant_id = p_tenant)
              FROM platform.audit_log a WHERE a.tenant_id = p_tenant ORDER BY a.id;
          PERFORM set_config('app.tenant_id', v_antes, true);
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {LINHAS} IS 'As linhas do audit_log de uma loja e a cabeca da cadeia, numa so consulta, "
        "para quem abriu a leitura ha menos de quinze minutos noutra transaccao ja confirmada. SECURITY DEFINER "
        "porque o kamba_audit deixou de ter SELECT na tabela (KAM-601).'"
    )
    for porta in (ABRIR, LINHAS):
        op.execute(f"REVOKE ALL ON FUNCTION {porta} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {porta} TO kamba_audit")
    op.execute("REVOKE SELECT ON platform.audit_log FROM kamba_audit")
    op.execute("REVOKE SELECT ON platform.audit_heads FROM kamba_audit")


def downgrade() -> None:
    op.execute("GRANT SELECT ON platform.audit_log TO kamba_audit")
    op.execute("GRANT SELECT ON platform.audit_heads TO kamba_audit")
    op.execute(f"DROP FUNCTION {LINHAS}")
    op.execute(f"DROP FUNCTION {ABRIR}")
