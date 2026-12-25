"""Quem decide pagamentos identifica-se pela chave, e nao pelo nome (KAM-484).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

Decisao do fundador de 2026-12-25: alargar o acesso de excepcao, com um perfil proprio.

## O que faltava

Libertar um retido (`0129`), levantar uma suspensao (`0139`) e descartar um `payment.*` da fila de
mortos (`0005`) pedem duas pessoas, e cada uma era um nome escrito num argumento de quem tinha a
credencial do lote. Uma so pessoa passava por duas.

## O que muda

```text
retido_decidir, confirmacoes_suspender, confirmacoes_levantar   as mesmas; o EXECUTE passa do
                                                               kamba_batch para o kamba_breakglass
dlq_descartar_pagamento     nova: as duas pessoas e o motivo, na base
breakglass_ler              nova: o que o portao mostra a quem vai decidir, de todas as lojas
dlq_pagamento_pela_porta    nenhum servico descarta nem aprova um payment.*: so ela
```

**Quem autentica e o portao do acesso de excepcao** (`infra/modules/host-base/kamba_breakglass.py`), que e
quem tem a credencial do `kamba_breakglass`: da chave com que a sessao entrou tira o codigo da pessoa, e
e esse que chega em `p_operador`. Duas chaves da mesma pessoa tem o mesmo codigo.

**O limite:** quem for root no servidor le essa credencial, e passa por quem quiser.

## As aprovacoes que ja la estavam

As dadas com um nome escrito, de decisoes ainda abertas, saem: contavam como uma das duas pessoas. Sem
isto uma so libertava o que outra «aprovou» pelo argumento.

## Ler de todas as lojas

O `kamba_breakglass` e o dono das funcoes sao `NOBYPASSRLS`. A `breakglass_ler` percorre as lojas e poe o
contexto de cada uma, e a politica `breakglass_lojas` deixa o dono, e so com a variavel que ela liga,
saber que lojas ha. Nada mais fica a vista: com a variavel desligada, o dono continua a nao ver nada.

## O `downgrade`

Devolve o `EXECUTE` ao `kamba_batch`. As aprovacoes apagadas nao voltam.
"""

from __future__ import annotations

from alembic import op

revision = "0142"
down_revision = "0141"
branch_labels = None
depends_on = None
# A versao anterior da aplicacao nao chama nenhuma destas funcoes: sao de quem opera.
fase = "expand"

RETIDO_DECIDIR = "platform.retido_decidir(uuid, text, text, text)"
SUSPENDER = "platform.confirmacoes_suspender(uuid, text, text)"
LEVANTAR = "platform.confirmacoes_levantar(uuid, text, text, text)"
DESCARTAR = "platform.dlq_descartar_pagamento(bigint, text, text)"
LER = "platform.breakglass_ler(text, text)"
PELA_PORTA = "platform.dlq_pagamento_pela_porta()"
APROVACOES = "platform.evt_dlq_aprovacoes"

#: A decisao de um retido nao deixava linha no `audit_log`.
A_DECISAO = "ON CONFLICT ON CONSTRAINT retained_payment_reviews_pessoa_uq DO NOTHING;"
A_AUDITORIA = """
          IF FOUND THEN
            PERFORM platform.audit_append(
              v_charge.tenant_id, 'staff', lower(btrim(p_operador)), 'payment.manual_confirm',
              'retained_payment_reviews', p_confirmacao_id::text || ':' || p_decisao, NULL,
              sha256(convert_to(
                p_confirmacao_id::text || chr(31) || p_decisao || chr(31) || btrim(p_motivo), 'UTF8')));
          END IF;"""


def upgrade() -> None:
    _lojas()
    _sem_os_nomes_escritos()
    _descartar()
    _ler()
    _trocar(RETIDO_DECIDIR, A_DECISAO, A_DECISAO + A_AUDITORIA)
    _quem_executa(RETIDO_DECIDIR, "kamba_batch", "kamba_breakglass")
    _quem_executa(SUSPENDER, "kamba_batch", "kamba_breakglass")
    _quem_executa(LEVANTAR, "kamba_batch", "kamba_breakglass")


def _quem_executa(funcao: str, antes: str, depois: str) -> None:
    op.execute(f"REVOKE EXECUTE ON FUNCTION {funcao} FROM {antes}")
    op.execute(f"GRANT EXECUTE ON FUNCTION {funcao} TO {depois}")
    # O comentario de cada uma diz quem a executa.
    op.execute(
        f"""
        DO $diz$ BEGIN
          EXECUTE format('COMMENT ON FUNCTION {funcao} IS %L',
            replace(obj_description('{funcao}'::regprocedure, 'pg_proc'), 'so a {antes} a', 'so a {depois} a'));
        END $diz$
        """
    )


def _lojas() -> None:
    op.execute(
        "CREATE POLICY breakglass_lojas ON platform.tenants FOR SELECT TO kamba_migrator "
        "USING (current_setting('app.leitura_breakglass', true) = 'on')"
    )


def _sem_os_nomes_escritos() -> None:
    op.execute(
        f"""
        DO $limpa$
        DECLARE v_loja uuid;
        BEGIN
          PERFORM set_config('app.leitura_breakglass', 'on', true);
          FOR v_loja IN SELECT t.id FROM platform.tenants t LOOP
            PERFORM set_config('app.tenant_id', v_loja::text, true);
            DELETE FROM platform.retained_payment_reviews d
             WHERE d.decisao = 'liberta'
               AND NOT EXISTS (SELECT 1 FROM platform.manual_confirmations m
                                WHERE m.canal_msg_id = 'retido' || ':' || d.confirmacao_id::text);
            UPDATE platform.payment_confirmation_suspensions
               SET aprovado_por = NULL, aprovado_motivo = NULL, aprovado_prova = NULL, aprovado_at = NULL
             WHERE levantado_at IS NULL AND aprovado_por IS NOT NULL;
            DELETE FROM {APROVACOES} a USING platform.events_dlq d
             WHERE a.dlq_id = d.id AND d.estado = 'aberta' AND d.tipo LIKE 'payment.%';
          END LOOP;
          PERFORM set_config('app.tenant_id', '', true);
          PERFORM set_config('app.leitura_breakglass', 'off', true);
        END $limpa$
        """
    )


def _descartar() -> None:
    op.execute(
        f"ALTER TABLE {APROVACOES} ADD COLUMN motivo text "
        "CONSTRAINT evt_dlq_aprovacoes_motivo_ck "
        "CHECK (length(btrim(motivo)) BETWEEN 5 AND 300 AND motivo !~ '([0-9][ .-]*){9}')"
    )
    op.execute(
        f"COMMENT ON COLUMN {APROVACOES}.motivo IS "
        "'Porque se descarta. Obrigatorio num payment.*, pela dlq_descartar_pagamento (KAM-484).'"
    )
    op.execute(
        f"""
        CREATE FUNCTION platform.dlq_descartar_pagamento(p_dlq_id bigint, p_motivo text, p_operador text)
        RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_operador text := lower(btrim(p_operador));
          v_entrada  platform.events_dlq;
          v_quem     text;
        BEGIN
          SELECT * INTO v_entrada FROM platform.events_dlq d
           WHERE d.id = p_dlq_id AND d.tipo LIKE 'payment.%' FOR UPDATE;
          IF NOT FOUND THEN
            RETURN 'desconhecida';
          ELSIF v_entrada.estado <> 'aberta' THEN
            RETURN 'ja_fechada';
          END IF;
          INSERT INTO {APROVACOES} (dlq_id, aprovador, motivo)
          VALUES (p_dlq_id, v_operador, coalesce(btrim(p_motivo), ''))
          ON CONFLICT (dlq_id, aprovador) DO NOTHING;
          IF FOUND THEN
            PERFORM platform.audit_append(
              v_entrada.tenant_id, 'staff', v_operador, 'payment.manual_confirm', 'events_dlq',
              p_dlq_id::text || ':' || 'descarta', NULL,
              sha256(convert_to(p_dlq_id::text || chr(31) || 'descarta' || chr(31) || btrim(p_motivo), 'UTF8')));
          END IF;
          IF (SELECT count(*) FROM {APROVACOES} a WHERE a.dlq_id = p_dlq_id) < 2 THEN
            RETURN 'falta_outra_pessoa';
          END IF;
          SELECT string_agg(a.aprovador, ', ' ORDER BY a.criado_at, a.aprovador) INTO v_quem
            FROM {APROVACOES} a WHERE a.dlq_id = p_dlq_id;
          UPDATE platform.events_dlq SET estado = 'descartada', resolvido_at = now(), resolvido_por = v_quem
           WHERE id = p_dlq_id;
          RETURN 'descartada';
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {DESCARTAR} IS "
        "'Duas pessoas da KAMBA descartam um payment.* da fila de mortos, cada uma com o motivo (KAM-484). "
        "Devolve descartada, falta_outra_pessoa, ja_fechada ou desconhecida. SECURITY DEFINER porque o "
        "kamba_breakglass nao toca na tabela; so ele a executa, e so no tenant do contexto.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {DESCARTAR} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {DESCARTAR} TO kamba_breakglass")
    # O `BYPASSRLS` do lote salta uma politica, e nao salta um *trigger*. Dentro da porta o utilizador
    # corrente e o dono dela.
    op.execute(
        """
        CREATE FUNCTION platform.dlq_pagamento_pela_porta() RETURNS trigger
        LANGUAGE plpgsql SECURITY INVOKER
        SET search_path = pg_catalog, platform AS $func$
        BEGIN
          IF pg_has_role(current_user, 'kamba_migrator', 'USAGE') THEN
            RETURN NEW;
          ELSIF TG_TABLE_NAME = 'evt_dlq_aprovacoes' THEN
            PERFORM 1 FROM platform.events_dlq d WHERE d.id = NEW.dlq_id AND d.tipo LIKE 'payment.%';
          END IF;
          IF TG_TABLE_NAME = 'events_dlq' OR FOUND THEN
            RAISE EXCEPTION 'um payment.* so se descarta pelo acesso de excepcao (KAM-484)'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          RETURN NEW;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {PELA_PORTA} IS "
        "'Recusa a quem nao seja o dono descartar um payment.* ou aprovar o descarte dele: e da "
        "dlq_descartar_pagamento, com a identidade de quem decide (KAM-484).'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {PELA_PORTA} FROM PUBLIC")
    op.execute(
        "CREATE TRIGGER events_dlq_pagamento_pela_porta BEFORE INSERT OR UPDATE OF estado, resolvido_por "
        "ON platform.events_dlq "
        "FOR EACH ROW WHEN (NEW.estado = 'descartada' AND NEW.tipo LIKE 'payment.%') "
        f"EXECUTE FUNCTION {PELA_PORTA}"
    )
    op.execute(
        f"CREATE TRIGGER evt_dlq_aprovacoes_pela_porta BEFORE INSERT ON {APROVACOES} "
        f"FOR EACH ROW EXECUTE FUNCTION {PELA_PORTA}"
    )


def _ler() -> None:
    # shortcut: percorre todas as lojas a cada leitura, rever quando passarem de algumas centenas.
    op.execute(
        f"""
        CREATE FUNCTION platform.breakglass_ler(p_o_que text, p_alvo text) RETURNS jsonb
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_loja   record;
          v_linhas jsonb;
          v_tudo   jsonb := '[]'::jsonb;
        BEGIN
          IF p_o_que IS NULL OR p_o_que NOT IN ('retidos', 'paradas', 'mortos', 'lojas', 'loja') THEN
            RAISE EXCEPTION 'breakglass_ler: nao ha nada chamado %', p_o_que USING ERRCODE = 'check_violation';
          END IF;
          PERFORM set_config('app.leitura_breakglass', 'on', true);
          FOR v_loja IN
            SELECT t.id, t.nome, t.estado FROM platform.tenants t
             WHERE CASE p_o_que WHEN 'lojas' THEN strpos(lower(t.nome), lower(p_alvo)) > 0
                                WHEN 'loja' THEN t.id = p_alvo::uuid ELSE true END
             ORDER BY t.nome, t.id
          LOOP
            PERFORM set_config('app.tenant_id', v_loja.id::text, true);
            CASE p_o_que
            WHEN 'lojas' THEN
              v_linhas := jsonb_build_array(jsonb_build_object('estado', v_loja.estado));
            WHEN 'retidos' THEN
              SELECT jsonb_agg(jsonb_build_object(
                       'id', r.confirmacao_id, 'segundos', extract(epoch FROM now() - r.retido_at)::bigint,
                       'numero', coalesce(r.numero_publico, '-'), 'metodo', r.metodo,
                       'valor_minor', r.amount_minor, 'moeda', r.currency, 'razao', r.motivo,
                       'aprovou', (SELECT jsonb_agg(d.operador || ' (' || d.motivo || ')' ORDER BY d.criado_at)
                                     FROM platform.retained_payment_reviews d
                                    WHERE d.confirmacao_id = r.confirmacao_id AND d.decisao = 'liberta')))
                INTO v_linhas FROM platform.pagamentos_retidos() r;
            WHEN 'paradas' THEN
              SELECT jsonb_agg(jsonb_build_object(
                       'id', s.id, 'segundos', extract(epoch FROM now() - s.criado_at)::bigint,
                       'pessoa', s.contact_id, 'parou', s.operador || ' (' || s.motivo || ')',
                       'aprovou', s.aprovado_por || ' (' || s.aprovado_prova || ', ' || s.aprovado_motivo || ')'))
                INTO v_linhas FROM platform.payment_confirmation_suspensions s WHERE s.levantado_at IS NULL;
            WHEN 'mortos' THEN
              -- Sem o `erro`: e texto livre do consumidor.
              SELECT jsonb_agg(jsonb_build_object(
                       'id', d.id, 'segundos', extract(epoch FROM now() - d.criado_at)::bigint,
                       'tipo', d.tipo, 'consumidor', d.consumer, 'falha', d.ultima_falha,
                       'aprovou', (SELECT jsonb_agg(a.aprovador || ' (' || a.motivo || ')' ORDER BY a.criado_at)
                                     FROM {APROVACOES} a WHERE a.dlq_id = d.id)))
                INTO v_linhas FROM platform.events_dlq d
               WHERE d.estado = 'aberta' AND d.tipo LIKE 'payment.%';
            ELSE
              -- Sem o valor: quem confirma ve-o no banco, e o que se le ao telefone chega a quem o roubou.
              v_linhas := jsonb_build_array(jsonb_build_object(
                'pessoas', (SELECT jsonb_agg(jsonb_build_object(
                              'id', p.contact_id, 'papel', p.papel, 'activa', p.ativo,
                              'segunda', p.pode_segunda_aprovacao) ORDER BY p.papel, p.criado_at)
                              FROM platform.payment_confirmers p),
                'por_confirmar', (SELECT jsonb_agg(jsonb_build_object(
                                    'numero', x.numero_publico, 'primeira', x.primeira,
                                    'segundos', extract(epoch FROM now() - x.desde)::bigint) ORDER BY x.desde)
                  FROM (SELECT o.numero_publico, max(m.criado_at) AS desde,
                               coalesce(bool_or(m.decisao = 'exige_segunda'), false) AS primeira
                          FROM platform.payment_charges c
                          JOIN platform.orders_mirror o ON o.tenant_id = c.tenant_id AND o.id = c.order_id
                          JOIN platform.manual_confirmations m
                            ON m.tenant_id = c.tenant_id AND m.charge_id = c.id
                           AND m.fase <> 'comprovativo_cliente'
                         WHERE c.provider = 'manual' AND c.estado = 'pendente_confirmacao'
                         GROUP BY o.id, o.numero_publico) x)));
            END CASE;
            SELECT v_tudo || coalesce(jsonb_agg(
                     l || jsonb_build_object('loja', v_loja.id, 'nome', v_loja.nome)), '[]'::jsonb)
              INTO v_tudo FROM jsonb_array_elements(v_linhas) l;
          END LOOP;
          PERFORM set_config('app.tenant_id', '', true);
          PERFORM set_config('app.leitura_breakglass', 'off', true);
          RETURN v_tudo;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {LER} IS "
        "'O que o portao do acesso de excepcao mostra a quem decide pagamentos (KAM-484): retidos, paradas, "
        "mortos (payment.*), lojas pelo nome, ou uma loja. De todas as lojas, uma a uma. SECURITY DEFINER "
        "porque o kamba_breakglass nao le tabela nenhuma; so ele a executa.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {LER} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {LER} TO kamba_breakglass")


def _trocar(funcao: str, antes: str, depois: str) -> None:
    """A da `0129`: troca uma linha no corpo que a base tem, e falha se nao a encontrar uma so vez."""
    op.execute(
        f"""
        DO $troca$
        DECLARE
          v_corpo text := pg_get_functiondef('{funcao}'::regprocedure);
          v_antes text := $a${antes}$a$;
        BEGIN
          IF (length(v_corpo) - length(replace(v_corpo, v_antes, ''))) <> length(v_antes) THEN
            RAISE EXCEPTION 'a {funcao} nao tem uma, e uma so, linha para trocar';
          END IF;
          EXECUTE replace(v_corpo, v_antes, $d${depois}$d$);
        END $troca$
        """
    )


def downgrade() -> None:
    _quem_executa(RETIDO_DECIDIR, "kamba_breakglass", "kamba_batch")
    _quem_executa(SUSPENDER, "kamba_breakglass", "kamba_batch")
    _quem_executa(LEVANTAR, "kamba_breakglass", "kamba_batch")
    _trocar(RETIDO_DECIDIR, A_DECISAO + A_AUDITORIA, A_DECISAO)
    op.execute(f"DROP TRIGGER evt_dlq_aprovacoes_pela_porta ON {APROVACOES}")
    op.execute("DROP TRIGGER events_dlq_pagamento_pela_porta ON platform.events_dlq")
    for funcao in (PELA_PORTA, LER, DESCARTAR):
        op.execute(f"DROP FUNCTION {funcao}")
    op.execute(f"ALTER TABLE {APROVACOES} DROP COLUMN motivo")
    op.execute("DROP POLICY breakglass_lojas ON platform.tenants")
