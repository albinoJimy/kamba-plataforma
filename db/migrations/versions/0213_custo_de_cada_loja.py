"""A consola diz o que cada loja custou num mes, ao lado do que ela paga (KAM-081).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a mensagem que o `alembic history` imprime.

A `v_tenant_cost_daily` (`0041`) ja calculava o custo, e so o `kamba_batch` a lia: os paineis que a mostravam sao do Grafana, que
nao corre. Entra uma funcao, `platform.custo_das_lojas_ler(p_mes)`, que so o `kamba_breakglass` executa. So le.

Junta o que a vista nao tem: as imagens (dos `image_jobs`: o `module_cost_ledger` so se enche a mao), quantos SMS sairam para o dono, e o
que se cobrou a loja nesse mes.
O custo sai em dolares: o cambio e o preco do SMS sao da consola, que os mostra ao lado do resultado.
"""

from __future__ import annotations

from alembic import op

revision = "0213"
down_revision = "0208"
branch_labels = None
depends_on = None
# So acrescenta.
fase = "expand"

LER = "platform.custo_das_lojas_ler(date)"


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION platform.custo_das_lojas_ler(p_mes date) RETURNS jsonb
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_antes text := coalesce(current_setting('app.tenant_id', true), '');
          v_fim   date := (p_mes + interval '1 month')::date;
          v_loja  record;
          v_uma   jsonb;
          v_lojas jsonb := '[]'::jsonb;
        BEGIN
          IF p_mes IS NULL OR p_mes <> date_trunc('month', p_mes)::date THEN
            RAISE EXCEPTION 'custo_das_lojas_ler: o mes diz-se pelo primeiro dia dele (KAM-081)' USING ERRCODE = 'check_violation';
          END IF;
          PERFORM set_config('app.leitura_breakglass', 'on', true);
          FOR v_loja IN SELECT t.id, t.nome FROM platform.tenants t ORDER BY t.nome, t.id LOOP
            PERFORM set_config('app.tenant_id', v_loja.id::text, true);
            -- Os dolares vao em texto: um numero de JSON passava por virgula flutuante a chegada.
            SELECT jsonb_build_object(
                     'loja', v_loja.id, 'nome', v_loja.nome,
                     'modelo_usd', coalesce(c.modelo, 0)::text, 'chamadas', coalesce(c.chamadas, 0),
                     'sem_preco', coalesce(c.sem_preco, 0),
                     'meta_usd', coalesce(c.meta, 0)::text, 'meta_sem_preco', coalesce(c.meta_sem_preco, 0),
                     'imagens_usd', coalesce(i.usd, 0)::text, 'sms', m.quantos, 'sms_incertos', m.incertos,
                     'teste_ate', s.teste_ate,
                     'cobrado_minor', b.cobrado, 'pago_minor', b.pago)
              INTO v_uma
              FROM (SELECT sum(v.custo_usd) FILTER (WHERE v.rubrica = 'llm') AS modelo,
                           sum(v.unidades) FILTER (WHERE v.rubrica = 'llm') AS chamadas,
                           sum(v.custo_usd) FILTER (WHERE v.rubrica <> 'llm') AS meta,
                           sum(v.sem_preco) FILTER (WHERE v.rubrica = 'llm') AS sem_preco,
                           sum(v.sem_preco) FILTER (WHERE v.rubrica <> 'llm') AS meta_sem_preco
                      -- shortcut: o dia e uma expressao, e cada loja percorre o registo todo dela; rever antes de 50 lojas activas.
                      FROM platform.v_tenant_cost_daily v
                     WHERE v.tenant_id = v_loja.id AND v.dia >= p_mes AND v.dia < v_fim) c
              CROSS JOIN (SELECT sum(j.custo_usd) AS usd FROM platform.image_jobs j
                           WHERE j.tenant_id = v_loja.id AND platform.ten_periodo(j.criado_at) = p_mes) i
              CROSS JOIN (SELECT count(*) FILTER (WHERE n.estado = 'entregue') AS quantos,
                                 -- Ficou pendente: a ligacao caiu a meio, e o SMS pode ter saido.
                                 count(*) FILTER (WHERE n.estado = 'pendente') AS incertos
                            FROM platform.owner_notices n
                           WHERE n.tenant_id = v_loja.id AND n.canal = 'sms'
                             AND platform.ten_periodo(coalesce(n.entregue_at, n.criado_at)) = p_mes) m
              -- O mes de uma loja comeca no dia dela: conta para o mes em que comeca.
              CROSS JOIN (SELECT sum(y.valor_minor)::bigint AS cobrado,
                                 coalesce(sum(y.valor_minor) FILTER (WHERE y.estado = 'paga'), 0)::bigint AS pago
                            FROM platform.billing_cycles y
                           WHERE y.tenant_id = v_loja.id AND y.estado <> 'anulado' AND lower(y.periodo) >= p_mes AND lower(y.periodo) < v_fim) b
              LEFT JOIN platform.subscriptions s ON s.tenant_id = v_loja.id
             WHERE c.chamadas > 0 OR c.meta IS NOT NULL OR c.meta_sem_preco > 0 OR i.usd > 0 OR m.quantos + m.incertos > 0 OR b.cobrado IS NOT NULL
                -- A assinatura de hoje nao poe a loja num mes em que ela ainda nao existia.
                OR (s.estado <> 'cancelada' AND platform.ten_periodo(s.criado_at) <= p_mes);
            IF FOUND THEN
              v_lojas := v_lojas || v_uma;
            END IF;
          END LOOP;
          PERFORM set_config('app.tenant_id', v_antes, true);
          PERFORM set_config('app.leitura_breakglass', 'off', true);
          RETURN jsonb_build_object(
            'lojas', v_lojas,
            -- O preco no ultimo dia do mes: a base nasceu a meio de um. Se a linha mais nova ja acabou, nao ha preco.
            'base_minor', (SELECT CASE WHEN p.valido_ate IS NULL OR p.valido_ate >= v_fim THEN p.valor_minor END
                             FROM platform.price_book p
                            WHERE p.plano = 'vendedor' AND p.valido_de < v_fim ORDER BY p.valido_de DESC LIMIT 1));
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {LER} IS "
        "'O que cada loja custou num mes, em dolares, quantos SMS recebeu o dono e o que se lhe cobrou (KAM-081). So le, e sem nada de "
        "clientes. SECURITY DEFINER porque o kamba_breakglass nao le tabelas.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {LER} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {LER} TO kamba_breakglass")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {LER}")
