"""Os documentos da loja nova: quem os abre, quem decide e o aviso ao dono (KAM-531).

A primeira linha e **sem acentos**: e a mensagem que o `alembic history` imprime.

## O que muda

```text
onboarding_aviso              o que ha a dizer ao dono de um registo, e quando saiu
kyc_acesso                    a chave de uma so vez com que uma pessoa abre um documento
revisao_documentos_ler        os casos de um registo que esperam por uma pessoa, de todos os registos
revisao_documentos_abrir      regista quem vai ver que documento, e so depois guarda a chave
revisao_documentos_decidir    uma pessoa aprova, recusa ou pede outro documento
```

**Porque nao entram na `breakglass_ler`**: essa percorre a `tenants`, e um registo por aprovar ainda la nao
esta (a loja nasce no primeiro passo da saga). Aqui parte-se do caso de revisao.

**Quem aplica a decisao e o lote** (`reaplicarEfeitos`, KAM-198), como nos nomes (`0151`): a base so marca que
ha um efeito por aplicar. As regras sao as do `ServicoDeRevisao`: um caso de risco alto pede duas pessoas, e um
recurso nao o decide quem decidiu primeiro.

**O documento nao passa pela base nem pela consola.** A consola gera a chave, a base so guarda o SHA-256 dela,
e quem a gasta e o lote, uma vez e em cinco minutos (*proposta*).

As duas tabelas saem com a purga do encerramento, antes do caso, como o OTP do registo (`0101`): por isso o
`kamba_batch` tem `DELETE` nelas.

## Ler os casos de todos os registos

O dono das funcoes e `NOBYPASSRLS`. A politica `documentos_por_decidir` deixa-o ver a `review_case` so com a
variavel que estas funcoes ligam e desligam; o resto le-se com o contexto da loja de cada caso. A politica nao e
de mais nenhum papel: a aplicacao pode ligar a variavel, e nao ganha nada.

## O `downgrade`

Tira o que acrescentou. As decisoes ficam. Os avisos por dar perdem-se, porque so ela os tem.
"""

from __future__ import annotations

from alembic import op

import rls

revision = "0172"
down_revision = "0168"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao le estas tabelas nem chama as funcoes.
fase = "expand"

AVISOS = "platform.onboarding_aviso"
ACESSOS = "platform.kyc_acesso"
CASOS = "platform.review_case"
LER = "platform.revisao_documentos_ler()"
ABRIR = "platform.revisao_documentos_abrir(uuid, bytea, text)"
DECIDIR = "platform.revisao_documentos_decidir(uuid, text, text, text, text)"


def upgrade() -> None:
    _avisos()
    _acessos()
    # Um ficheiro posto no sitio errado le-se outra vez no certo, na mesma linha.
    op.execute("GRANT UPDATE (doc_tipo, criado_at) ON platform.kyc_check TO kamba_batch")
    _ler()
    _abrir()
    _decidir()


def _avisos() -> None:
    op.execute(
        f"""
        CREATE TABLE {AVISOS} (
          id             uuid CONSTRAINT onboarding_aviso_pkey PRIMARY KEY DEFAULT gen_random_uuid(),
          onboarding_id  uuid NOT NULL,
          tenant_id      uuid NOT NULL,
          aviso          text NOT NULL
                         CONSTRAINT onboarding_aviso_aviso_ck
                         CHECK (aviso IN ('aprovado', 'rejeitado', 'pedir_info', 'recurso_decidido', 'falta_aceitar')),
          motivo_publico text
                         CONSTRAINT onboarding_aviso_motivo_publico_ck
                         CHECK (motivo_publico IN ('nao_foi_possivel_validar', 'documento_expirado',
                           'categoria_nao_permitida', 'informacao_em_falta')),
          criado_at      timestamptz NOT NULL DEFAULT clock_timestamp(),
          enviado_at     timestamptz,
          tentativas     integer NOT NULL DEFAULT 0
                         CONSTRAINT onboarding_aviso_tentativas_ck CHECK (tentativas >= 0),
          tentado_at     timestamptz,
          CONSTRAINT onboarding_aviso_motivo_ck
            CHECK (aviso IN ('aprovado', 'recurso_decidido', 'falta_aceitar') OR motivo_publico IS NOT NULL),
          CONSTRAINT onboarding_aviso_caso_fk FOREIGN KEY (onboarding_id, tenant_id)
            REFERENCES platform.onboarding_case (id, tenant_id)
        )
        """
    )
    op.execute(f"CREATE INDEX onboarding_aviso_tenant_idx ON {AVISOS} (tenant_id)")
    op.execute(f"CREATE INDEX onboarding_aviso_caso_idx ON {AVISOS} (onboarding_id, criado_at)")
    op.execute(f"CREATE INDEX onboarding_aviso_por_dar_idx ON {AVISOS} (criado_at) WHERE enviado_at IS NULL")
    op.execute(
        f"COMMENT ON TABLE {AVISOS} IS "
        "'O que ha a dizer ao dono de um registo que ainda nao tem loja (KAM-531): so codigos de listas "
        "fechadas, sem telefone nem texto. enviado_at quando o SMS saiu.'"
    )
    rls.enable_tenant_rls("onboarding_aviso")
    op.execute(f"REVOKE ALL ON {AVISOS} FROM PUBLIC")
    op.execute(
        f"GRANT SELECT, INSERT (onboarding_id, tenant_id, aviso, motivo_publico), "
        f"UPDATE (enviado_at, tentativas, tentado_at), DELETE ON {AVISOS} TO kamba_batch"
    )


def _acessos() -> None:
    op.execute(
        f"""
        CREATE TABLE {ACESSOS} (
          id             uuid CONSTRAINT kyc_acesso_pkey PRIMARY KEY DEFAULT gen_random_uuid(),
          token_sha256   bytea NOT NULL
                         CONSTRAINT kyc_acesso_token_uq UNIQUE
                         CONSTRAINT kyc_acesso_token_sha256_ck CHECK (octet_length(token_sha256) = 32),
          verificacao_id uuid NOT NULL
                         CONSTRAINT kyc_acesso_verificacao_fk REFERENCES platform.kyc_check (id),
          tenant_id      uuid NOT NULL,
          operador       text NOT NULL
                         CONSTRAINT kyc_acesso_operador_ck CHECK (operador ~ '^[a-z][a-z0-9-]{{1,31}}$'),
          criado_at      timestamptz NOT NULL DEFAULT clock_timestamp(),
          expira_at      timestamptz NOT NULL,
          usado_at       timestamptz,
          CONSTRAINT kyc_acesso_prazo_ck CHECK (expira_at <= criado_at + interval '5 minutes')
        )
        """
    )
    op.execute(f"CREATE INDEX kyc_acesso_tenant_idx ON {ACESSOS} (tenant_id)")
    op.execute(f"CREATE INDEX kyc_acesso_verificacao_idx ON {ACESSOS} (verificacao_id, criado_at)")
    op.execute(
        f"COMMENT ON TABLE {ACESSOS} IS "
        "'A chave de uma so vez com que uma pessoa da KAMBA abre um documento de um registo (KAM-531). So o "
        "SHA-256 dela. Escreve-a a revisao_documentos_abrir, depois do audit_log; gasta-a o lote.'"
    )
    rls.enable_tenant_rls("kyc_acesso")
    op.execute(f"REVOKE ALL ON {ACESSOS} FROM PUBLIC")
    op.execute(f"GRANT SELECT, UPDATE (usado_at), DELETE ON {ACESSOS} TO kamba_batch")


def _ler() -> None:
    op.execute(
        f"CREATE POLICY documentos_por_decidir ON {CASOS} FOR SELECT TO kamba_migrator "
        "USING (current_setting('app.leitura_documentos', true) = 'on')"
    )
    op.execute(
        f"""
        CREATE FUNCTION {LER} RETURNS jsonb
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_casos platform.review_case[];
          v_caso  platform.review_case;
          v_linha jsonb;
          v_tudo  jsonb := '[]'::jsonb;
        BEGIN
          PERFORM set_config('app.leitura_documentos', 'on', true);
          SELECT array_agg(r ORDER BY r.prioridade, r.fila_at) INTO v_casos FROM {CASOS} r
           WHERE r.onboarding_id IS NOT NULL AND r.tipo IN ('kyc', 'categoria', 'duplicado')
             AND r.estado IN ('aberto', 'em_analise', 'recurso_aberto');
          PERFORM set_config('app.leitura_documentos', 'off', true);
          FOREACH v_caso IN ARRAY coalesce(v_casos, ARRAY[]::platform.review_case[]) LOOP
            PERFORM set_config('app.tenant_id', v_caso.tenant_id::text, true);
            SELECT jsonb_build_object(
                     'id', v_caso.id, 'tipo', v_caso.tipo, 'recurso', v_caso.estado = 'recurso_aberto',
                     -- Um recurso guarda a hora da fila da primeira decisao: conta-se do prazo dele.
                     'segundos', greatest(0, extract(epoch FROM now() - CASE v_caso.estado
                        WHEN 'recurso_aberto' THEN greatest(v_caso.fila_at, v_caso.sla_due_at - interval '1 day')
                        ELSE v_caso.fila_at END))::bigint,
                     'loja', v_caso.tenant_id, 'nome', c.nome_negocio, 'categoria', c.categoria_declarada,
                     'razoes', v_caso.motivo_interno, 'duas_pessoas', v_caso.prioridade <= 2,
                     -- Pediu-se um documento, e o dono ainda nao mandou nenhum depois disso.
                     'espera_pelo_dono', coalesce(u.decisao = 'pedir_info' AND NOT EXISTS (
                        SELECT 1 FROM platform.kyc_check k
                         WHERE k.onboarding_id = c.id AND k.criado_at > u.em), false),
                     'aprovacoes', (SELECT count(DISTINCT a.revisor_id) FROM platform.review_decision_log a
                                     WHERE a.case_id = v_caso.id AND a.decisao = 'aprovar'
                                       AND (a.instancia = 'recurso') = (v_caso.estado = 'recurso_aberto')
                                       AND NOT EXISTS (SELECT 1 FROM platform.kyc_check k
                                                        WHERE k.onboarding_id = c.id AND k.criado_at > a.em)
                                       AND NOT EXISTS (SELECT 1 FROM platform.review_decision_log d
                                                        WHERE d.case_id = a.case_id AND d.instancia = a.instancia
                                                          AND d.decisao <> 'aprovar' AND d.em > a.em)),
                     'documentos', (SELECT jsonb_agg(jsonb_build_object(
                                             'id', k.id, 'tipo', k.doc_tipo, 'marcas', k.flags,
                                             'segundos', extract(epoch FROM now() - k.criado_at)::bigint)
                                             ORDER BY k.doc_tipo, k.criado_at)
                                      FROM platform.kyc_check k
                                     WHERE k.onboarding_id = c.id AND k.extraido_enc IS NOT NULL))
              INTO v_linha
              FROM platform.onboarding_case c
              LEFT JOIN LATERAL (SELECT l.decisao, l.em FROM platform.review_decision_log l
                                  WHERE l.case_id = v_caso.id ORDER BY l.em DESC LIMIT 1) u ON true
             WHERE c.id = v_caso.onboarding_id;
            v_tudo := v_tudo || jsonb_build_array(v_linha);
          END LOOP;
          PERFORM set_config('app.tenant_id', '', true);
          RETURN v_tudo;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {LER} IS "
        "'Os casos de um registo que esperam por uma pessoa da KAMBA, e os documentos de cada um por "
        "referencia (KAM-531). Sem NIF, telefone nem conteudo. SECURITY DEFINER porque o kamba_breakglass "
        "nao le tabela nenhuma; so ele a executa.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {LER} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {LER} TO kamba_breakglass")


def _abrir() -> None:
    # O `audit_append` vai antes do `INSERT`: sem a linha de quem viu, nao ha chave.
    op.execute(
        f"""
        CREATE FUNCTION platform.revisao_documentos_abrir(p_verificacao uuid, p_token_sha256 bytea, p_operador text)
        RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_operador  text := lower(btrim(p_operador));
          v_documento platform.kyc_check;
        BEGIN
          IF v_operador IS NULL OR v_operador !~ '^[a-z][a-z0-9-]{{1,31}}$' THEN
            RAISE EXCEPTION 'quem abre tem de ter identidade' USING ERRCODE = 'check_violation';
          END IF;
          SELECT * INTO v_documento FROM platform.kyc_check k
           WHERE k.id = p_verificacao AND k.extraido_enc IS NOT NULL
             AND EXISTS (SELECT 1 FROM {CASOS} r
                          WHERE r.onboarding_id = k.onboarding_id AND r.tipo IN ('kyc', 'categoria', 'duplicado')
                            AND r.estado IN ('aberto', 'em_analise', 'recurso_aberto'));
          IF NOT FOUND THEN
            RETURN 'documento_desconhecido';
          END IF;
          PERFORM platform.audit_append(
            v_documento.tenant_id, 'staff', v_operador, 'review.acesso', 'kyc_check',
            v_documento.id::text || ':' || 'documento', NULL, sha256(convert_to(v_documento.id::text, 'UTF8')));
          INSERT INTO {ACESSOS} (token_sha256, verificacao_id, tenant_id, operador, expira_at)
          VALUES (p_token_sha256, v_documento.id, v_documento.tenant_id, v_operador, now() + interval '5 minutes');
          RETURN 'documento_aberto';
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {ABRIR} IS "
        "'Regista que uma pessoa da KAMBA vai ver um documento de um caso por decidir, e guarda o SHA-256 da "
        "chave com que o abre, uma vez e em cinco minutos (KAM-531). Devolve documento_aberto ou "
        "documento_desconhecido. So o kamba_breakglass a executa, e so no tenant do contexto.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {ABRIR} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {ABRIR} TO kamba_breakglass")


def _decidir() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.revisao_documentos_decidir(
          p_caso uuid, p_decisao text, p_motivo text, p_documento text, p_operador text)
        RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_operador  text := lower(btrim(p_operador));
          v_pessoa    uuid := md5('pessoa:' || lower(btrim(p_operador)))::uuid;
          v_caso      {CASOS};
          v_instancia text;
          v_desde     timestamptz;
          v_regra     text := btrim(p_motivo);
        BEGIN
          IF p_decisao IS NULL OR p_decisao NOT IN ('aprovar', 'rejeitar', 'pedir_info') THEN
            RAISE EXCEPTION 'aprova-se, rejeita-se ou pede-se um documento' USING ERRCODE = 'check_violation';
          ELSIF v_operador IS NULL OR v_operador !~ '^[a-z][a-z0-9-]{{1,31}}$' THEN
            RAISE EXCEPTION 'quem decide tem de ter identidade' USING ERRCODE = 'check_violation';
          ELSIF v_regra IS NULL OR length(v_regra) NOT BETWEEN 5 AND 100 THEN
            RAISE EXCEPTION 'o motivo leva 5 a 100 letras' USING ERRCODE = 'check_violation';
          ELSIF p_decisao = 'pedir_info' AND coalesce(p_documento, '') NOT IN ('nif', 'alvara', 'bi', 'banco') THEN
            RAISE EXCEPTION 'falta dizer que documento se pede' USING ERRCODE = 'check_violation';
          END IF;
          SELECT * INTO v_caso FROM {CASOS} r
           WHERE r.id = p_caso AND r.onboarding_id IS NOT NULL
             AND r.tipo IN ('kyc', 'categoria', 'duplicado') FOR UPDATE;
          IF NOT FOUND THEN
            RETURN 'registo_desconhecido';
          ELSIF v_caso.estado NOT IN ('aberto', 'em_analise', 'recurso_aberto') THEN
            RETURN 'registo_ja_decidido';
          ELSIF p_decisao = 'pedir_info' AND (v_caso.tipo <> 'kyc' OR v_caso.estado = 'recurso_aberto') THEN
            RETURN 'registo_sem_documento_a_pedir';
          -- Um recurso de um ilegivel abre o caso com o que houver: aprova-se com os quatro a vista.
          ELSIF p_decisao = 'aprovar' AND v_caso.tipo = 'kyc'
                AND (SELECT count(DISTINCT k.doc_tipo) FROM platform.kyc_check k
                      WHERE k.onboarding_id = v_caso.onboarding_id AND k.extraido_enc IS NOT NULL) < 4 THEN
            RETURN 'registo_incompleto';
          END IF;
          v_instancia := CASE v_caso.estado WHEN 'recurso_aberto' THEN 'recurso' ELSE 'primeira' END;
          -- O recurso existe para outra pessoa olhar.
          IF v_instancia = 'recurso' AND EXISTS (
               SELECT 1 FROM platform.review_decision_log l
                WHERE l.case_id = v_caso.id AND l.instancia = 'primeira' AND l.revisor_id = v_pessoa) THEN
            RETURN 'registo_pede_outra_pessoa';
          END IF;
          IF p_decisao = 'pedir_info' THEN
            -- O dono le por aqui que documento tem de repetir.
            v_regra := 'pedir_' || p_documento || ': ' || v_regra;
          END IF;
          IF p_decisao = 'aprovar' AND v_caso.prioridade <= 2 THEN
            -- Uma decisao diferente pelo meio recomeca a contagem, e um documento novo tambem: as duas aprovam o mesmo.
            SELECT greatest(
                     (SELECT max(l.em) FROM platform.review_decision_log l
                       WHERE l.case_id = v_caso.id AND l.instancia = v_instancia AND l.decisao <> 'aprovar'),
                     (SELECT max(k.criado_at) FROM platform.kyc_check k
                       WHERE k.onboarding_id = v_caso.onboarding_id)) INTO v_desde;
            IF NOT EXISTS (SELECT 1 FROM platform.review_decision_log l
                            WHERE l.case_id = v_caso.id AND l.instancia = v_instancia AND l.decisao = 'aprovar'
                              AND l.revisor_id <> v_pessoa AND l.em > coalesce(v_desde, '-infinity')) THEN
              IF NOT EXISTS (SELECT 1 FROM platform.review_decision_log l
                              WHERE l.case_id = v_caso.id AND l.instancia = v_instancia AND l.decisao = 'aprovar'
                                AND l.revisor_id = v_pessoa AND l.em > coalesce(v_desde, '-infinity')) THEN
                INSERT INTO platform.review_decision_log (case_id, tenant_id, revisor_id, decisao, instancia, regra)
                VALUES (v_caso.id, v_caso.tenant_id, v_pessoa, 'aprovar', v_instancia, v_regra);
                PERFORM platform.audit_append(
                  v_caso.tenant_id, 'staff', v_operador, 'review.acesso', 'review_case',
                  v_caso.id::text || ':' || 'primeira_de_duas', NULL,
                  sha256(convert_to(v_caso.id::text || chr(31) || p_decisao || chr(31) || v_regra, 'UTF8')));
              END IF;
              UPDATE {CASOS} SET estado = 'em_analise' WHERE id = v_caso.id AND estado = 'aberto';
              RETURN 'falta_outra_pessoa';
            END IF;
          END IF;
          INSERT INTO platform.review_decision_log (case_id, tenant_id, revisor_id, decisao, instancia, regra)
          VALUES (v_caso.id, v_caso.tenant_id, v_pessoa, p_decisao, v_instancia, v_regra);
          UPDATE {CASOS}
             SET estado = CASE WHEN p_decisao = 'pedir_info' THEN 'em_analise'
                               WHEN v_instancia = 'recurso' THEN 'decidido_final' ELSE 'decidido' END,
                 efeito_pendente_at = clock_timestamp()
           WHERE id = v_caso.id;
          PERFORM platform.audit_append(
            v_caso.tenant_id, 'staff', v_operador, 'review.acesso', 'review_case',
            v_caso.id::text || ':' || p_decisao, NULL,
            sha256(convert_to(v_caso.id::text || chr(31) || p_decisao || chr(31) || v_regra, 'UTF8')));
          RETURN CASE p_decisao WHEN 'aprovar' THEN 'registo_aprovado' WHEN 'rejeitar' THEN 'registo_recusado'
                                ELSE 'registo_documento_pedido' END;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {DECIDIR} IS "
        "'Uma pessoa da KAMBA aprova, rejeita ou pede outro documento num caso de um registo (KAM-531). Duas "
        "pessoas aprovam um caso de risco alto, e um recurso decide-o outra pessoa. O lote aplica a decisao na "
        "volta seguinte. So o kamba_breakglass a executa, e so no tenant do contexto.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {DECIDIR} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {DECIDIR} TO kamba_breakglass")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {DECIDIR}")
    op.execute(f"DROP FUNCTION {ABRIR}")
    op.execute(f"DROP FUNCTION {LER}")
    op.execute(f"DROP POLICY documentos_por_decidir ON {CASOS}")
    op.execute("REVOKE UPDATE (doc_tipo, criado_at) ON platform.kyc_check FROM kamba_batch")
    rls.disable_tenant_rls("kyc_acesso")
    op.execute(f"DROP TABLE {ACESSOS}")
    rls.disable_tenant_rls("onboarding_aviso")
    op.execute(f"DROP TABLE {AVISOS}")
