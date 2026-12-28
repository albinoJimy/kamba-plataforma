"""Duas pessoas da KAMBA devolvem a loja ao dono que perdeu o telemovel (KAM-556).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que faltava

O codigo para entrar no painel vai para o numero do dono, e a troca de numero pede-se dentro do painel. Quem perdeu o numero, e
nao tem uma sessao aberta, nao entra nem troca.

## O que muda

```text
owner_recovery                o pedido: quem o abriu, quem confirmou o dono e como, e o resumo de cada metade do codigo
dono_recuperacoes_ler         os pedidos vivos, e o bilhete guardado de cada loja, por referencia
dono_recuperacao_abrir        uma pessoa abre o pedido; nada muda na loja
dono_recuperacao_confirmar    cada uma de duas pessoas, depois de ver o bilhete; a segunda fecha as sessoes do painel
dono_recuperacao_parar        uma pessoa para o pedido, e a troca que ele tiver a espera
dono_recuperacao_procurar     das duas metades para o pedido, so para o kamba_identity
revisao_documentos_abrir      passa a abrir tambem o bilhete de uma loja com um pedido vivo
```

**A base nao conhece o codigo.** A consola gera cada metade, mostra-a a quem confirmou, e manda so o SHA-256.

**A troca continua a ser a da `0077`.** Quem ja tem as duas metades prova o numero novo e espera as 72 horas, com o aviso ao
numero antigo. Aqui guarda-se quando o aviso saiu, porque antes disso as 72 horas nao contam.

**As sessoes do painel caem com a segunda confirmacao.** Um telemovel roubado podia cancelar a troca durante meses, com a
sessao que la ficou. O dono verdadeiro, se o pedido for falso, ainda tem o numero e volta a entrar.

## O `downgrade`

Tira o que acrescentou, e com a tabela perde-se quem confirmou cada dono. As linhas do `audit_log` ficam. Uma troca a espera
continua a espera, e so se conclui no painel.
"""

from __future__ import annotations

from alembic import op

import rls

revision = "0197"
down_revision = "0189"
branch_labels = None
depends_on = None
# So acrescenta, e a funcao que se troca fica com a mesma assinatura e aceita o que ja aceitava.
fase = "expand"

PEDIDOS = "platform.owner_recovery"
TROCAS = "platform.owner_phone_changes"
CASOS = "platform.review_case"
LER = "platform.dono_recuperacoes_ler()"
ABRIR = "platform.dono_recuperacao_abrir(uuid, text, text)"
CONFIRMAR = "platform.dono_recuperacao_confirmar(uuid, text, text, bytea, text)"
PARAR = "platform.dono_recuperacao_parar(uuid, text, text)"
PROCURAR = "platform.dono_recuperacao_procurar(bytea, bytea)"

OPERADOR = "'^[a-z][a-z0-9-]{1,31}$'"
PROVAS = "'presencial', 'videochamada'"
VIVOS = "'aberta', 'confirmada'"
#: Quanto tempo as duas pessoas tem para confirmar, e quanto tempo o dono tem para comecar a usar o codigo (*proposta*).
PRAZO_DAS_PESSOAS = "interval '24 hours'"
PRAZO_DO_DONO = "interval '48 hours'"
#: O tecto de uma sessao do painel (`TECTO_DO_PAINEL_S`): depois dele o corte ja nao faz falta.
TECTO_DO_PAINEL = "interval '90 days'"
#: Como a troca diz de que pedido e (`pedidoDaRecuperacao`, em `packages/core-ts/src/dono/recuperacao.ts`).
PEDIDO_DA_TROCA = "'recuperacao:' || v_pedido.recovery_id::text"


def upgrade() -> None:
    _pedidos()
    _ler()
    _abrir()
    _confirmar()
    _parar()
    _procurar()
    _bilhete(f"""
             AND (EXISTS (SELECT 1 FROM {CASOS} r
                          WHERE r.onboarding_id = k.onboarding_id AND r.tipo IN ('kyc', 'categoria', 'duplicado')
                            AND r.estado IN ('aberto', 'em_analise', 'recurso_aberto'))
                  -- Para confirmar quem e o dono (KAM-556): so o bilhete, e so com o pedido vivo.
                  OR (k.doc_tipo = 'bi' AND EXISTS (SELECT 1 FROM {PEDIDOS} p
                       WHERE p.tenant_id = k.tenant_id AND p.estado = 'aberta' AND p.expira_em > now())))""")


def _pedidos() -> None:
    op.execute(
        f"""
        CREATE TABLE {PEDIDOS} (
          recovery_id     uuid CONSTRAINT owner_recovery_pkey PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id       uuid NOT NULL,
          estado          text NOT NULL DEFAULT 'aberta'
                          CONSTRAINT owner_recovery_estado_ck CHECK (estado IN ('aberta', 'confirmada', 'feita', 'parada', 'caducada')),
          aberta_por      text NOT NULL CONSTRAINT owner_recovery_aberta_por_ck CHECK (aberta_por ~ {OPERADOR}),
          motivo          text NOT NULL,
          criado_at       timestamptz NOT NULL DEFAULT now(),
          expira_em       timestamptz NOT NULL,
          primeira_por    text CONSTRAINT owner_recovery_primeira_por_ck CHECK (primeira_por ~ {OPERADOR}),
          primeira_prova  text CONSTRAINT owner_recovery_primeira_prova_ck CHECK (primeira_prova IN ({PROVAS})),
          primeira_nota   text,
          primeira_sha256 bytea CONSTRAINT owner_recovery_primeira_sha256_ck CHECK (octet_length(primeira_sha256) = 32),
          primeira_em     timestamptz,
          segunda_por     text CONSTRAINT owner_recovery_segunda_por_ck CHECK (segunda_por ~ {OPERADOR}),
          segunda_prova   text CONSTRAINT owner_recovery_segunda_prova_ck CHECK (segunda_prova IN ({PROVAS})),
          segunda_nota    text,
          segunda_sha256  bytea CONSTRAINT owner_recovery_segunda_sha256_ck CHECK (octet_length(segunda_sha256) = 32),
          segunda_em      timestamptz,
          avisado_em      timestamptz,
          parada_por      text CONSTRAINT owner_recovery_parada_por_ck CHECK (parada_por ~ {OPERADOR}),
          parada_nota     text,
          decidido_at     timestamptz,
          CONSTRAINT owner_recovery_tenant_fk FOREIGN KEY (tenant_id) REFERENCES platform.tenants (id),
          -- Cada confirmacao e inteira ou nao e nenhuma, e a segunda e de outra pessoa.
          CONSTRAINT owner_recovery_primeira_ck CHECK (
            num_nonnulls(primeira_por, primeira_prova, primeira_nota, primeira_sha256, primeira_em) IN (0, 5)),
          CONSTRAINT owner_recovery_segunda_ck CHECK (
            num_nonnulls(segunda_por, segunda_prova, segunda_nota, segunda_sha256, segunda_em) IN (0, 5)
            AND (segunda_por IS NULL OR (primeira_por IS NOT NULL AND segunda_por <> primeira_por))),
          CONSTRAINT owner_recovery_confirmada_ck CHECK (estado NOT IN ('confirmada', 'feita') OR segunda_por IS NOT NULL)
        )
        """
    )
    op.execute(f"CREATE UNIQUE INDEX owner_recovery_viva_uq ON {PEDIDOS} (tenant_id) WHERE estado IN ({VIVOS})")
    op.execute(
        f"COMMENT ON TABLE {PEDIDOS} IS "
        "'Um pedido para devolver a loja ao dono que perdeu o telemovel (KAM-556): quem o abriu, as duas pessoas que confirmaram "
        "quem ele e, e o SHA-256 da metade do codigo que cada uma lhe deu. Sem telefone, sem codigo e sem o que se viu no bilhete.'"
    )
    rls.enable_tenant_rls("owner_recovery")
    # As duas metades, e a lista, procuram-se sem loja no contexto: so dentro das funcoes.
    op.execute(
        f"CREATE POLICY recuperacoes ON {PEDIDOS} FOR SELECT TO kamba_migrator "
        "USING (current_setting('app.leitura_recuperacoes', true) = 'on')"
    )
    op.execute(f"REVOKE ALL ON {PEDIDOS} FROM PUBLIC")
    op.execute(
        f"GRANT SELECT (recovery_id, tenant_id, estado, expira_em, avisado_em), "
        f"UPDATE (estado, expira_em, avisado_em, decidido_at) ON {PEDIDOS} TO kamba_identity"
    )
    # A purga do encerramento da loja.
    op.execute(f"GRANT SELECT (tenant_id), DELETE ON {PEDIDOS} TO kamba_batch")


def _ler() -> None:
    op.execute(
        f"""
        CREATE FUNCTION {LER} RETURNS jsonb
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_vivos  {PEDIDOS}[];
          v_pedido {PEDIDOS};
          v_linha  jsonb;
          v_tudo   jsonb := '[]'::jsonb;
        BEGIN
          PERFORM set_config('app.leitura_recuperacoes', 'on', true);
          SELECT array_agg(p ORDER BY p.criado_at) INTO v_vivos FROM {PEDIDOS} p
           WHERE p.estado IN ({VIVOS}) AND p.expira_em > now();
          PERFORM set_config('app.leitura_recuperacoes', 'off', true);
          FOREACH v_pedido IN ARRAY coalesce(v_vivos, ARRAY[]::{PEDIDOS}[]) LOOP
            PERFORM set_config('app.tenant_id', v_pedido.tenant_id::text, true);
            SELECT jsonb_build_object(
                     'id', v_pedido.recovery_id, 'loja', v_pedido.tenant_id, 'nome', t.nome,
                     'segundos', extract(epoch FROM now() - v_pedido.criado_at)::bigint,
                     'faltam', extract(epoch FROM v_pedido.expira_em - now())::bigint,
                     'estado', v_pedido.estado, 'abriu', v_pedido.aberta_por, 'motivo', v_pedido.motivo,
                     'primeira', v_pedido.primeira_por, 'prova', v_pedido.primeira_prova, 'nota', v_pedido.primeira_nota,
                     'segunda', v_pedido.segunda_por,
                     'troca', (SELECT c.estado FROM {TROCAS} c WHERE c.pedido = {PEDIDO_DA_TROCA}
                                ORDER BY c.criado_at DESC, c.change_id LIMIT 1),
                     'avisado', v_pedido.avisado_em IS NOT NULL,
                     'documentos', (SELECT jsonb_agg(jsonb_build_object(
                                             'id', k.id, 'tipo', k.doc_tipo, 'marcas', k.flags,
                                             'segundos', extract(epoch FROM now() - k.criado_at)::bigint) ORDER BY k.criado_at DESC)
                                      FROM platform.kyc_check k
                                     WHERE k.doc_tipo = 'bi' AND k.extraido_enc IS NOT NULL AND v_pedido.estado = 'aberta'))
              INTO v_linha FROM platform.tenants t WHERE t.id = v_pedido.tenant_id;
            v_tudo := v_tudo || jsonb_build_array(v_linha);
          END LOOP;
          PERFORM set_config('app.tenant_id', '', true);
          RETURN v_tudo;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {LER} IS "
        "'Os pedidos vivos para devolver uma loja ao dono, em que ponto estao, e o bilhete guardado, por referencia (KAM-556). Sem "
        "telefone nem codigo. SECURITY DEFINER porque o kamba_breakglass nao le tabelas; so ele a executa.'"
    )
    _so_para(LER, "kamba_breakglass")


def _abrir() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.dono_recuperacao_abrir(p_loja uuid, p_motivo text, p_operador text)
        RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_operador text := lower(btrim(p_operador));
          v_novo     uuid;
        BEGIN
          {_quem_e_motivo("quem abre", "p_motivo", 100)}
          -- A tranca da troca, pela razao do `parar`.
          PERFORM pg_advisory_xact_lock(hashtextextended('platform.owner_phone_changes:' || p_loja::text, 0));
          -- A troca fez-se e o processo morreu antes de o anotar: o pedido acabou, e o dono pode precisar de outro.
          UPDATE {PEDIDOS} v_pedido SET estado = 'feita', decidido_at = now()
           WHERE tenant_id = p_loja AND estado = 'confirmada'
             AND EXISTS (SELECT 1 FROM {TROCAS} c WHERE c.pedido = {PEDIDO_DA_TROCA} AND c.estado = 'feita');
          UPDATE {PEDIDOS} SET estado = 'caducada', decidido_at = now()
           WHERE tenant_id = p_loja AND estado IN ({VIVOS}) AND expira_em <= now();
          -- Sem o pedido, ninguem conclui a troca dele, e ela segurava a que o dono pedisse no painel.
          UPDATE {TROCAS} c SET estado = 'cancelada', decidido_at = now(), telefone_enc = NULL
            FROM {PEDIDOS} v_pedido
           WHERE v_pedido.tenant_id = p_loja AND v_pedido.estado = 'caducada' AND c.tenant_id = p_loja
             AND c.pedido = {PEDIDO_DA_TROCA} AND c.estado IN ('pedida', 'pendente');
          IF NOT EXISTS (SELECT 1 FROM platform.onboarding_case c WHERE c.tenant_id = p_loja AND c.fase = 'activo') THEN
            RETURN 'recuperacao_sem_loja';
          ELSIF NOT EXISTS (SELECT 1 FROM platform.kyc_check k
                             WHERE k.tenant_id = p_loja AND k.doc_tipo = 'bi' AND k.extraido_enc IS NOT NULL) THEN
            RETURN 'recuperacao_sem_bilhete';
          END IF;
          INSERT INTO {PEDIDOS} (tenant_id, aberta_por, motivo, expira_em)
          VALUES (p_loja, v_operador, btrim(p_motivo), now() + {PRAZO_DAS_PESSOAS})
          ON CONFLICT (tenant_id) WHERE estado IN ({VIVOS}) DO NOTHING
          RETURNING recovery_id INTO v_novo;
          IF v_novo IS NULL THEN
            RETURN 'recuperacao_ja_aberta';
          END IF;
          {_rasto("p_loja", "v_novo", "'aberta'", "p_motivo")}
          RETURN 'recuperacao_aberta';
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {ABRIR} IS "
        "'Uma pessoa da KAMBA abre um pedido para devolver a loja ao dono (KAM-556). So numa loja aberta, com bilhete guardado e sem "
        "outro pedido vivo. Nada muda na loja. So o kamba_breakglass a executa, e so no tenant do contexto.'"
    )
    _so_para(ABRIR, "kamba_breakglass")


def _confirmar() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.dono_recuperacao_confirmar(p_pedido uuid, p_prova text, p_nota text, p_sha256 bytea, p_operador text)
        RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_operador text := lower(btrim(p_operador));
          v_pedido   {PEDIDOS};
        BEGIN
          {_quem_e_motivo("quem confirma", "p_nota", 100)}
          IF p_prova IS NULL OR p_prova NOT IN ({PROVAS}) THEN
            RAISE EXCEPTION 'falta dizer como se confirmou quem e o dono' USING ERRCODE = 'check_violation';
          ELSIF p_sha256 IS NULL OR octet_length(p_sha256) <> 32 THEN
            RAISE EXCEPTION 'falta o resumo da metade do codigo' USING ERRCODE = 'check_violation';
          END IF;
          SELECT * INTO v_pedido FROM {PEDIDOS} p WHERE p.recovery_id = p_pedido FOR UPDATE;
          IF NOT FOUND THEN
            RETURN 'recuperacao_desconhecida';
          ELSIF v_pedido.estado <> 'aberta' OR v_pedido.expira_em <= now() THEN
            RETURN 'recuperacao_fechada';
          ELSIF v_pedido.primeira_por = v_operador THEN
            RETURN 'recuperacao_mesma_pessoa';
          ELSIF NOT EXISTS (SELECT 1 FROM platform.kyc_acesso a JOIN platform.kyc_check k ON k.id = a.verificacao_id
                             WHERE a.tenant_id = v_pedido.tenant_id AND a.operador = v_operador AND k.doc_tipo = 'bi'
                               AND a.usado_at >= v_pedido.criado_at) THEN
            -- Conta quando a pagina o mostrou, e nao quando a consola deu o endereco.
            RETURN 'recuperacao_bilhete_por_ver';
          END IF;
          IF v_pedido.primeira_por IS NULL THEN
            UPDATE {PEDIDOS} SET primeira_por = v_operador, primeira_prova = p_prova, primeira_nota = btrim(p_nota),
                                 primeira_sha256 = p_sha256, primeira_em = now()
             WHERE recovery_id = v_pedido.recovery_id;
            {_rasto("v_pedido.tenant_id", "v_pedido.recovery_id", "'primeira'", "p_prova || chr(31) || p_nota")}
            RETURN 'recuperacao_falta_outra';
          END IF;
          UPDATE {PEDIDOS} SET segunda_por = v_operador, segunda_prova = p_prova, segunda_nota = btrim(p_nota),
                               segunda_sha256 = p_sha256, segunda_em = now(), estado = 'confirmada',
                               expira_em = now() + {PRAZO_DO_DONO}
           WHERE recovery_id = v_pedido.recovery_id;
          INSERT INTO platform.painel_revogacao AS r (tenant_id, ate, expira_at)
          VALUES (v_pedido.tenant_id, extract(epoch FROM now())::bigint, now() + {TECTO_DO_PAINEL})
          ON CONFLICT (tenant_id) WHERE ate IS NOT NULL DO UPDATE
             SET ate = greatest(r.ate, EXCLUDED.ate), expira_at = greatest(r.expira_at, EXCLUDED.expira_at);
          {_rasto("v_pedido.tenant_id", "v_pedido.recovery_id", "'segunda'", "p_prova || chr(31) || p_nota")}
          RETURN 'recuperacao_confirmada';
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {CONFIRMAR} IS "
        "'Uma de duas pessoas da KAMBA confirma quem e o dono, depois de ver o bilhete guardado (KAM-556), e deixa o SHA-256 da metade "
        "do codigo que lhe da. A segunda fecha as sessoes do painel. So o kamba_breakglass a executa, e so no tenant do contexto.'"
    )
    _so_para(CONFIRMAR, "kamba_breakglass")


def _parar() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.dono_recuperacao_parar(p_pedido uuid, p_motivo text, p_operador text)
        RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_operador text := lower(btrim(p_operador));
          v_pedido   {PEDIDOS};
        BEGIN
          {_quem_e_motivo("quem para", "p_motivo", 100)}
          SELECT * INTO v_pedido FROM {PEDIDOS} p WHERE p.recovery_id = p_pedido;
          IF NOT FOUND THEN
            RETURN 'recuperacao_desconhecida';
          END IF;
          -- A mesma tranca com que a troca se conclui (KAM-545), e pela mesma ordem: ou se para, ou ja esta feita.
          PERFORM pg_advisory_xact_lock(hashtextextended('platform.owner_phone_changes:' || v_pedido.tenant_id::text, 0));
          UPDATE {PEDIDOS} SET estado = 'parada', parada_por = v_operador, parada_nota = btrim(p_motivo), decidido_at = now()
           WHERE recovery_id = v_pedido.recovery_id AND estado IN ({VIVOS})
             AND NOT EXISTS (SELECT 1 FROM {TROCAS} c WHERE c.pedido = {PEDIDO_DA_TROCA} AND c.estado = 'feita');
          IF NOT FOUND THEN
            RETURN 'recuperacao_fechada';
          END IF;
          UPDATE {TROCAS} c SET estado = 'cancelada', decidido_at = now(), telefone_enc = NULL
           WHERE c.pedido = {PEDIDO_DA_TROCA} AND c.estado IN ('pedida', 'pendente');
          {_rasto("v_pedido.tenant_id", "v_pedido.recovery_id", "'parada'", "p_motivo")}
          RETURN 'recuperacao_parada';
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {PARAR} IS "
        "'Uma pessoa da KAMBA para um pedido para devolver a loja ao dono, e cancela a troca que ele tiver a espera (KAM-556). Uma "
        "troca feita ja nao se para aqui. So o kamba_breakglass a executa, e so no tenant do contexto.'"
    )
    _so_para(PARAR, "kamba_breakglass")


def _procurar() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.dono_recuperacao_procurar(p_uma bytea, p_outra bytea)
          RETURNS TABLE (recovery_id uuid, tenant_id uuid)
          LANGUAGE plpgsql SECURITY DEFINER
          SET search_path = pg_catalog, platform AS $func$
        BEGIN
          PERFORM set_config('app.leitura_recuperacoes', 'on', true);
          -- O dono pode trocar a ordem das metades. Um pedido feito tambem se acha: a pagina diz-lhe que ja pode entrar.
          RETURN QUERY SELECT p.recovery_id, p.tenant_id FROM {PEDIDOS} p
            WHERE ((p.primeira_sha256 = p_uma AND p.segunda_sha256 = p_outra)
                OR (p.primeira_sha256 = p_outra AND p.segunda_sha256 = p_uma))
              AND p.estado IN ('confirmada', 'feita') AND p.expira_em > now();
          PERFORM set_config('app.leitura_recuperacoes', 'off', true);
          RETURN;
        END
        $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {PROCURAR} IS "
        "'Do SHA-256 das duas metades do codigo para o pedido e a loja (KAM-556), se ele ainda serve. SECURITY DEFINER porque quem "
        "chega ainda nao tem loja no contexto; so o kamba_identity a executa.'"
    )
    _so_para(PROCURAR, "kamba_identity")


def _quem_e_motivo(quem: str, motivo: str, maximo: int) -> str:
    return f"""IF v_operador IS NULL OR v_operador !~ {OPERADOR} THEN
            RAISE EXCEPTION '{quem} tem de ter identidade' USING ERRCODE = 'check_violation';
          ELSIF {motivo} IS NULL OR length(btrim({motivo})) NOT BETWEEN 5 AND {maximo} THEN
            RAISE EXCEPTION 'a razao leva 5 a {maximo} letras' USING ERRCODE = 'check_violation';
          END IF;"""


def _rasto(loja: str, pedido: str, passo: str, conteudo: str) -> str:
    return f"""PERFORM platform.audit_append(
            {loja}, 'staff', v_operador, 'review.acesso', 'owner_recovery', {pedido}::text || ':' || {passo}, NULL,
            sha256(convert_to({pedido}::text || chr(31) || {passo} || chr(31) || {conteudo}, 'UTF8')));"""


def _so_para(funcao: str, papel: str) -> None:
    op.execute(f"REVOKE ALL ON FUNCTION {funcao} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {funcao} TO {papel}")


def _bilhete(quando: str) -> None:
    """A `revisao_documentos_abrir` da `0172`, letra a letra, menos a condicao em que se abre um documento."""
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION platform.revisao_documentos_abrir(p_verificacao uuid, p_token_sha256 bytea, p_operador text)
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
           WHERE k.id = p_verificacao AND k.extraido_enc IS NOT NULL{quando};
          IF NOT FOUND THEN
            RETURN 'documento_desconhecido';
          END IF;
          PERFORM platform.audit_append(
            v_documento.tenant_id, 'staff', v_operador, 'review.acesso', 'kyc_check',
            v_documento.id::text || ':' || 'documento', NULL, sha256(convert_to(v_documento.id::text, 'UTF8')));
          INSERT INTO platform.kyc_acesso (token_sha256, verificacao_id, tenant_id, operador, expira_at)
          VALUES (p_token_sha256, v_documento.id, v_documento.tenant_id, v_operador, now() + interval '5 minutes');
          RETURN 'documento_aberto';
        END $func$
        """
    )


def downgrade() -> None:
    _bilhete(f"""
             AND EXISTS (SELECT 1 FROM {CASOS} r
                          WHERE r.onboarding_id = k.onboarding_id AND r.tipo IN ('kyc', 'categoria', 'duplicado')
                            AND r.estado IN ('aberto', 'em_analise', 'recurso_aberto'))""")
    for funcao in (PROCURAR, PARAR, CONFIRMAR, ABRIR, LER):
        op.execute(f"DROP FUNCTION {funcao}")
    rls.disable_tenant_rls("owner_recovery")
    op.execute(f"DROP TABLE {PEDIDOS}")
