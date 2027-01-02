"""A KAMBA muda o plano de uma loja, e os limites dele valem na encomenda seguinte (KAM-439).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

Os limites do `free` e do `vendedor` vao escritos na funcao, para a consola nao poder escolher numeros: o
`test_uma_pessoa_muda_o_plano.py` confronta-os com o `registry/plans.yaml`. So mexe na linha do modulo `vendedor`, e guarda nela
as chaves que o plano nao traz (o prazo de reclamacao e da loja). Le-se no pedido seguinte: a `ten_tecto` nao tem cache.

Uma loja com mensalidade por acabar nao volta ao `free`: pagava sem ter o que paga.

**O nivel de confianca fica como esta**, e a `trust_level_piloto_ck` tambem: o nivel 2 pede uma visita a loja (fundador,
2027-01-02), e quem a regista e quem abre o nivel, no KAM-677.

O `downgrade` tira a funcao. Os planos das lojas ficam como estao.
"""

from __future__ import annotations

from alembic import op

revision = "0228"
down_revision = "0227"
branch_labels = None
depends_on = None
# A versao anterior da aplicacao nao conhece a funcao.
fase = "expand"

MUDAR = "platform.loja_mudar_plano(uuid, text, text, text)"


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION platform.loja_mudar_plano(p_loja uuid, p_plano text, p_motivo text, p_operador text)
        RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_operador text := lower(btrim(p_operador));
          v_limites  jsonb;
          v_antes    text;
        BEGIN
          IF v_operador IS NULL OR v_operador !~ '^[a-z][a-z0-9-]{1,31}$' THEN
            RAISE EXCEPTION 'quem decide tem de ter identidade' USING ERRCODE = 'check_violation';
          ELSIF p_motivo IS NULL OR NOT (length(btrim(p_motivo)) BETWEEN 5 AND 300 AND p_motivo !~ '([0-9][ .-]*){9}') THEN
            RAISE EXCEPTION 'o motivo leva 5 a 300 letras, sem telefone nem IBAN' USING ERRCODE = 'check_violation';
          END IF;
          PERFORM set_config('app.tenant_id', p_loja::text, true);
          v_limites := CASE p_plano
            WHEN 'free' THEN '{"msgs_ai_mes": 1000, "valor_max_pedido_minor": 5000000, "manual_max_minor": 5000000, "manual_dupla_acima_minor": 2000000, "manual_daily_max_minor": 20000000, "manual_max_por_contacto_24h": 2}'::jsonb
            WHEN 'vendedor' THEN '{"msgs_ai_mes": 1000, "valor_max_pedido_minor": 50000000, "manual_max_minor": 50000000, "manual_dupla_acima_minor": 2000000, "manual_daily_max_minor": 200000000, "manual_max_por_contacto_24h": 2}'::jsonb
          END;
          IF v_limites IS NULL THEN
            RETURN 'plano_desconhecido';
          END IF;
          SELECT t.plano INTO v_antes FROM platform.tenants t
           WHERE t.id = p_loja AND t.estado <> 'encerrado' AND t.deleted_at IS NULL FOR UPDATE;
          IF v_antes IS NULL THEN
            RETURN 'plano_sem_loja';
          ELSIF v_antes = p_plano THEN
            RETURN 'plano_ja_e_esse';
          ELSIF v_antes NOT IN ('free', 'vendedor') THEN
            RETURN 'plano_de_outro_modulo';
          ELSIF p_plano = 'free' AND EXISTS (SELECT 1 FROM platform.subscriptions s
                                              WHERE s.tenant_id = p_loja AND s.estado <> 'cancelada') THEN
            RETURN 'plano_com_mensalidade';
          END IF;
          UPDATE platform.entitlements e SET limites = e.limites || v_limites
           WHERE e.tenant_id = p_loja AND e.modulo = 'vendedor' AND e.ativo;
          IF NOT FOUND THEN
            RETURN 'plano_sem_venda';
          END IF;
          UPDATE platform.tenants SET plano = p_plano WHERE id = p_loja;
          -- A linha no `audit_log`, na transaccao da decisao.
          PERFORM platform.audit_append(p_loja, 'staff', v_operador, 'price.update', 'tenants', p_loja::text, NULL,
              sha256(convert_to(v_antes || chr(31) || p_plano || chr(31) || btrim(p_motivo), 'UTF8')));
          -- Acima do limiar, uma transferencia pede duas pessoas da loja (KAM-433): quem muda o plano avisa o dono.
          IF p_plano <> 'free' AND NOT EXISTS (
               SELECT 1 FROM platform.payment_confirmers s
                 JOIN platform.payment_confirmers o ON o.tenant_id = s.tenant_id AND o.contact_id <> s.contact_id AND o.ativo
                WHERE s.tenant_id = p_loja AND s.ativo AND s.pode_segunda_aprovacao) THEN
            RETURN 'plano_mudado_falta_pessoa';
          END IF;
          RETURN 'plano_mudado';
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {MUDAR} IS "
        "'Uma pessoa da KAMBA muda o plano de uma loja, e os limites dele valem no pedido seguinte (KAM-439). O tecto de confianca "
        "nao muda: vale o menor dos dois. So o kamba_breakglass a executa.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {MUDAR} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {MUDAR} TO kamba_breakglass")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {MUDAR}")
