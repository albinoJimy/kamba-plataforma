"""Os casos que o sistema abre e nenhuma consola mostrava, e a resposta de uma pessoa a cada um (KAM-540).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que faltava

O codigo abre casos na `review_case` que nenhuma lista da consola por chave mostrava: o dono preso por ligar outro numero,
o teste da loja que falhou tres vezes, e a mudanca da conta que recebe o dinheiro. Ninguem os via, e nada o dizia.

## O que muda

```text
v_casos_por_ver         tudo o que espera e nao esta noutra lista, mais o que uma resposta daqui deixou em vigor
revisao_caso_responder  a resposta de uma pessoa, pelo acesso de excepcao (0142)
breakglass_ler          ganha a leitura `casos`
onboarding_aviso        dois avisos novos: `loja_suspensa` e `loja_reposta`
```

**A vista diz o que exclui, e nao o que inclui.** Um tipo de caso novo aparece como `outro`, sem comando, em vez de ficar
escondido. Os casos `saga:` da criacao de uma loja sao do KAM-530 e do KAM-537, e ficam de fora.

**Suspender e levantar aplica-os o lote** (`reaplicarEfeitos`, KAM-198). Soltar o numero e so da base, e faz-se aqui, na mesma
transaccao: ninguem mais escreve o guia de um dono preso. **Desliga tambem o canal do numero errado**: com ele vivo, o caso
avancava sem o numero certo, ou ficava com dois canais e nao avancava.

**So se responde ao que se viu.** Uma mudanca de conta junta-se ao caso que ja esta aberto, e quem respondesse a lista de ha
minutos aceitava a que nao viu: a `versao` muda com ela, e a funcao recusa.

## O `downgrade`

Tira o que acrescentou, com os avisos dos dois tipos novos. Os casos, as decisoes e as sancoes ficam.
"""

from __future__ import annotations

from alembic import op

revision = "0181"
down_revision = "0178"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao le a vista, nem chama a funcao, nem escreve os avisos.
fase = "expand"

VISTA = "platform.v_casos_por_ver"
RESPONDER = "platform.revisao_caso_responder(uuid, text, text, text, text)"
LER = "platform.breakglass_ler(text, text)"
AVISOS = "platform.onboarding_aviso"

#: O que as outras listas mostram, cada uma com a condicao dela: `documentos` (0172), `nomes` (0151), `limitacoes` (0163)
#: e `por-nascer` (0171). O que uma delas deixa de mostrar, como um caso `escalado`, cai aqui. Os nomes e as vendas por marcar
#: perguntam a vista delas: um nome que ja mudou, ou uma loja que ja esta limitada, saem de la com o caso aberto.
NOUTRA_LISTA = """(
              (r.onboarding_id IS NOT NULL AND r.tipo IN ('kyc', 'categoria', 'duplicado')
                 AND r.estado IN ('em_triagem_automatica', 'aberto', 'em_analise', 'recurso_aberto'))
              OR (r.estado IN ('em_triagem_automatica', 'aberto', 'em_analise') AND (
                    (r.tipo = 'catalogo' AND EXISTS (SELECT 1 FROM platform.v_nomes_por_rever n WHERE n.caso_id = r.id))
                 OR (r.tipo = 'saga' AND starts_with(r.motivo_codigo, 'saga:'))
                 OR (r.tipo = 'trust' AND EXISTS (SELECT 1 FROM platform.v_limitacoes_por_decidir l WHERE l.caso_id = r.id))
                 OR (r.tipo = 'recurso' AND EXISTS (
                      SELECT 1 FROM platform.ts_sanction s WHERE s.tenant_id = r.tenant_id AND s.passo = 'limitacao'
                        AND r.motivo_codigo = 'sancao:' || s.id::text)))))"""

#: Uma suspensao de uma pessoa que ninguem levantou.
EM_VIGOR = """(s.passo = 'suspensao' AND s.recurso_de IS NULL AND NOT EXISTS (
                            SELECT 1 FROM platform.ts_sanction d WHERE d.tenant_id = s.tenant_id AND d.recurso_de = s.id
                               AND d.recurso_estado = 'provido'))"""

LISTA = "'limitacoes', "
LISTA_NOVA = "'limitacoes', 'casos', "
RAMO_SEGUINTE = "\n            WHEN 'mortos' THEN"
RAMO_NOVO = """
            WHEN 'casos' THEN
              SELECT jsonb_agg(jsonb_build_object(
                       'id', r.caso_id, 'especie', r.especie, 'segundos', extract(epoch FROM now() - r.desde)::bigint,
                       'tipo', r.tipo, 'causa', r.causa, 'versao', r.versao))
                INTO v_linhas FROM platform.v_casos_por_ver r
               WHERE r.caso_estado <> 'em_triagem_automatica' AND (r.especie <> 'por_aplicar' OR r.parado);"""

#: Os que nao levam motivo publico. Por extenso, porque o gate 3b nao le um CHECK sem os valores.
SEM_MOTIVO = "'aprovado', 'recurso_decidido', 'falta_aceitar', 'ligar_numero', 'cancelado', 'abandonado'"
COM_MOTIVO = (
    "(motivo_publico IS NOT NULL AND motivo_publico IN "
    "('nao_foi_possivel_validar', 'documento_expirado', 'categoria_nao_permitida', 'informacao_em_falta'))"
)
NOVOS = "'loja_suspensa', 'loja_reposta'"


def upgrade() -> None:
    op.execute(
        f"ALTER TABLE {AVISOS} DROP CONSTRAINT onboarding_aviso_aviso_ck, DROP CONSTRAINT onboarding_aviso_motivo_ck, "
        f"ADD CONSTRAINT onboarding_aviso_aviso_ck CHECK (aviso IN ('rejeitado', 'pedir_info', {SEM_MOTIVO}, {NOVOS})), "
        f"ADD CONSTRAINT onboarding_aviso_motivo_ck CHECK (aviso IN ({SEM_MOTIVO}, {NOVOS}) OR {COM_MOTIVO})"
    )
    _vista()
    _responder()
    _trocar(LER, LISTA, LISTA_NOVA)
    _trocar(LER, RAMO_SEGUINTE, RAMO_NOVO + RAMO_SEGUINTE)


def _vista() -> None:
    # `numero_preso` e `loja_suspensa` ja tiveram resposta e continuam a vista: sao o unico sitio de onde se desfazem.
    # `por_aplicar` conta desde a resposta: o lote reescreve o `efeito_pendente_at` a cada tentativa que falha.
    op.execute(
        f"""
        CREATE VIEW {VISTA} WITH (security_invoker = true) AS
        SELECT x.tenant_id, x.caso_id, x.tipo, x.caso_estado, x.especie, x.causa, x.desde, x.versao,
               CASE WHEN x.especie IN ('por_aplicar', 'continua_parada') THEN x.desde < now() - interval '1 hour'
                    WHEN x.especie IN ('numero_preso', 'loja_suspensa', 'adormecido') THEN false
                    WHEN x.caso_estado = 'em_triagem_automatica' THEN x.desde < now() - interval '1 hour'
                    ELSE x.sla_alerta_at < now() END AS parado
          FROM (
            SELECT r.tenant_id, r.id AS caso_id, r.tipo, r.estado AS caso_estado, r.sla_alerta_at,
                   md5(coalesce(r.motivo_interno, '') || chr(31) || r.evidencias::text) AS versao,
                   CASE WHEN r.estado IN ('decidido', 'decidido_final') THEN
                          coalesce((SELECT max(l.em) FROM platform.review_decision_log l WHERE l.case_id = r.id), r.criado_at)
                        ELSE r.criado_at END AS desde,
                   CASE
                     WHEN r.estado IN ('decidido', 'decidido_final') AND r.tipo = 'trust' AND r.efeito_pendente_at IS NOT NULL
                       THEN 'por_aplicar'
                     WHEN r.estado IN ('decidido', 'decidido_final') THEN
                       CASE WHEN r.tipo <> 'trust' THEN 'numero_preso'
                            WHEN EXISTS (SELECT 1 FROM platform.ts_sanction s WHERE s.tenant_id = r.tenant_id AND {EM_VIGOR}
                                                                               AND s.case_id = r.id) THEN 'loja_suspensa'
                            ELSE 'continua_parada' END
                     WHEN r.estado NOT IN ('em_triagem_automatica', 'aberto', 'em_analise') THEN 'outro'
                     WHEN r.tipo = 'es_falhado' AND (r.motivo_codigo = 'es_falhado' OR starts_with(r.motivo_codigo, 'es_falhado:'))
                       THEN 'numero_divergente'
                     WHEN r.tipo IN ('es_falhado', 'saga') AND starts_with(r.motivo_codigo, 'smoke:') THEN 'teste_falhado'
                     WHEN r.tipo = 'trust' AND starts_with(r.motivo_codigo, 'sancao_suspensao:conta.') THEN 'conta_por_confirmar'
                     WHEN r.tipo = 'trust' AND starts_with(r.motivo_codigo, 'sancao_suspensao:conta_confirmada.')
                       THEN 'conta_confirmada'
                     WHEN (r.tipo = 'catalogo' AND starts_with(r.motivo_codigo, 'nome:'))
                       OR (r.tipo = 'trust' AND starts_with(r.motivo_codigo, 'sancao_limitacao:entregas.')) THEN 'adormecido'
                     ELSE 'outro' END AS especie,
                   CASE WHEN starts_with(r.motivo_codigo, 'smoke:') THEN split_part(split_part(r.motivo_codigo, ':', 2), '.', 1)
                        WHEN starts_with(r.motivo_codigo, 'sancao_suspensao:conta') THEN r.motivo_interno
                        ELSE split_part(r.motivo_codigo, ':', 1) END AS causa
              FROM platform.review_case r
             WHERE (r.estado NOT IN ('decidido', 'decidido_final') AND NOT {NOUTRA_LISTA})
                OR (r.tipo = 'trust' AND starts_with(r.motivo_codigo, 'sancao_suspensao:')
                    AND r.estado IN ('decidido', 'decidido_final')
                    AND (r.efeito_pendente_at IS NOT NULL OR EXISTS (
                         SELECT 1 FROM platform.ts_sanction s WHERE s.tenant_id = r.tenant_id AND s.case_id = r.id AND {EM_VIGOR})
                      -- Levantada, e a loja parada na mesma: ja estava restrita quando a suspenderam, e nada a devolve sozinha.
                      OR (r.estado = 'decidido_final'
                          AND EXISTS (SELECT 1 FROM platform.ts_sanction s WHERE s.tenant_id = r.tenant_id AND s.case_id = r.id)
                          AND EXISTS (SELECT 1 FROM platform.tenants t WHERE t.id = r.tenant_id AND t.estado = 'suspenso')
                          AND NOT EXISTS (SELECT 1 FROM platform.ts_sanction s WHERE s.tenant_id = r.tenant_id AND {EM_VIGOR})
                          AND r.id = (SELECT s.case_id FROM platform.ts_sanction s
                                       WHERE s.tenant_id = r.tenant_id AND s.passo = 'suspensao' AND s.recurso_de IS NULL
                                       ORDER BY s.em DESC, s.id DESC LIMIT 1)
                          AND (SELECT l.motivo = 'decisao_ts' AND l.de <> 'ativo' FROM platform.tenant_state_log l
                                WHERE l.tenant_id = r.tenant_id AND l.para = 'suspenso' ORDER BY l.em DESC LIMIT 1))))
                -- So o caso desta prisao: um mais antigo, ja decidido, e de outra tentativa.
                OR (r.tipo = 'es_falhado' AND r.estado = 'decidido'
                    AND (r.motivo_codigo = 'es_falhado' OR starts_with(r.motivo_codigo, 'es_falhado:'))
                    AND EXISTS (SELECT 1 FROM platform.onboarding_guia g
                                 WHERE g.onboarding_id = r.onboarding_id AND g.tenant_id = r.tenant_id
                                   AND g.estado = 'falhado' AND g.motivo = 'numero_divergente'
                                   AND r.criado_at >= coalesce(g.numero_ligado_at, '-infinity'::timestamptz))
                    AND NOT EXISTS (SELECT 1 FROM platform.review_case n
                                     WHERE n.onboarding_id = r.onboarding_id AND n.tipo = 'es_falhado'
                                       AND (n.motivo_codigo = 'es_falhado' OR starts_with(n.motivo_codigo, 'es_falhado:'))
                                       AND n.criado_at > r.criado_at))
          ) x
        """
    )
    op.execute(
        f"COMMENT ON VIEW {VISTA} IS "
        "'Os casos da review_case que nenhuma outra lista mostra, e as respostas daqui que continuam em vigor (KAM-540): a "
        "especie, a causa e se esta parado. Um caso de que nada se sabe sai como outro. Sob a RLS de quem le: o kamba_batch "
        "ve todas as lojas.'"
    )
    op.execute(f"REVOKE ALL ON {VISTA} FROM PUBLIC")
    op.execute(f"GRANT SELECT ON {VISTA} TO kamba_batch")


def _responder() -> None:
    # A forma da `revisao_limitacao_decidir` (`0163`).
    op.execute(
        f"""
        CREATE FUNCTION platform.revisao_caso_responder(p_caso uuid, p_resposta text, p_motivo text, p_operador text, p_versao text)
        RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_operador  text := lower(btrim(p_operador));
          v_revisor   uuid := md5('pessoa:' || lower(btrim(p_operador)))::uuid;
          v_caso      platform.review_case;
          v_especie   text;
          v_versao    text;
          v_numero    text;
          v_instancia text := 'primeira';
        BEGIN
          IF p_resposta IS NULL OR p_resposta NOT IN ('soltar', 'manter', 'visto', 'nao_suspender', 'suspender', 'levantar') THEN
            RAISE EXCEPTION 'esta resposta nao existe' USING ERRCODE = 'check_violation';
          ELSIF v_operador IS NULL OR v_operador !~ '^[a-z][a-z0-9-]{{1,31}}$' THEN
            RAISE EXCEPTION 'quem responde tem de ter identidade' USING ERRCODE = 'check_violation';
          ELSIF p_motivo IS NULL OR length(btrim(p_motivo)) NOT BETWEEN 5 AND 120 THEN
            RAISE EXCEPTION 'o motivo leva 5 a 120 letras' USING ERRCODE = 'check_violation';
          END IF;
          SELECT * INTO v_caso FROM platform.review_case r WHERE r.id = p_caso FOR UPDATE;
          SELECT v.especie, v.versao INTO v_especie, v_versao FROM {VISTA} v WHERE v.caso_id = v_caso.id AND v.caso_estado <> 'em_triagem_automatica';
          IF v_especie IS NULL OR v_especie = 'por_aplicar' THEN
            RETURN CASE WHEN v_caso.estado IN ('decidido', 'decidido_final') THEN 'caso_ja_respondido' ELSE 'caso_desconhecido' END;
          ELSIF (v_especie, p_resposta) NOT IN (
                  ('numero_divergente', 'soltar'), ('numero_divergente', 'manter'), ('numero_preso', 'soltar'),
                  ('teste_falhado', 'visto'), ('loja_suspensa', 'levantar'),
                  ('conta_por_confirmar', 'suspender'), ('conta_por_confirmar', 'nao_suspender'),
                  ('conta_confirmada', 'suspender'), ('conta_confirmada', 'nao_suspender')) THEN
            RETURN 'caso_de_outra_especie';
          ELSIF p_versao IS DISTINCT FROM v_versao THEN
            RETURN 'caso_mudou';
          ELSIF p_resposta = 'soltar' AND NOT EXISTS (
                  SELECT 1 FROM platform.onboarding_case c WHERE c.id = v_caso.onboarding_id AND c.fase IN ('aguarda_es', 'activo')) THEN
            -- Fora destas duas fases a pagina nao deixa ligar um numero: soltava-se um dono que ficava na mesma.
            RETURN 'numero_fora_do_passo';
          ELSIF p_resposta = 'levantar' AND EXISTS (
                  SELECT 1 FROM platform.review_decision_log l WHERE l.case_id = v_caso.id AND l.revisor_id = v_revisor) THEN
            RETURN 'caso_da_mesma_pessoa';
          END IF;
          IF p_resposta = 'soltar' THEN
            SELECT g.phone_number_id INTO v_numero FROM platform.onboarding_guia g
             WHERE g.onboarding_id = v_caso.onboarding_id AND g.tenant_id = v_caso.tenant_id
               AND g.estado = 'falhado' AND g.motivo = 'numero_divergente' FOR UPDATE;
            UPDATE platform.tenant_channels SET estado = 'desligado'
             WHERE tenant_id = v_caso.tenant_id AND phone_number_id = v_numero AND estado IN ('pendente', 'ativo', 'restrito');
            -- `falhado` reabre com um codigo novo, e este motivo e o que deixa a mesma conta da Meta trazer outro numero. Os
            -- recursos ficam na linha: a ligacao seguinte revoga por ela o token desta.
            UPDATE platform.channel_onboarding
               SET fase = 'falhado', motivo = 'numero_divergente', actualizado_at = clock_timestamp()
             WHERE tenant_id = v_caso.tenant_id AND phone_number_id = v_numero AND fase NOT IN ('falhado', 'abandonado');
            -- O numero errado esquece-se: com ele no guia, o aviso seguinte da Meta voltava a prender o dono.
            UPDATE platform.onboarding_guia
               SET motivo = 'ligacao_recusada', phone_number_id = NULL, waba_id = NULL, tentativa_id = NULL,
                   numero_confirmado = false, sincronizado = false, actualizado_at = now()
             WHERE onboarding_id = v_caso.onboarding_id AND tenant_id = v_caso.tenant_id
               AND estado = 'falhado' AND motivo = 'numero_divergente';
            INSERT INTO {AVISOS} (onboarding_id, tenant_id, aviso)
            SELECT c.id, c.tenant_id, 'ligar_numero' FROM platform.onboarding_case c
             WHERE c.id = v_caso.onboarding_id AND c.fase = 'aguarda_es';
          END IF;
          IF v_caso.estado = 'decidido' THEN
            v_instancia := 'recurso';
            UPDATE platform.review_case SET estado = 'recurso_aberto' WHERE id = v_caso.id;
          END IF;
          INSERT INTO platform.review_decision_log (case_id, tenant_id, revisor_id, decisao, instancia, regra)
          VALUES (v_caso.id, v_caso.tenant_id, v_revisor,
                  CASE WHEN p_resposta IN ('manter', 'suspender') THEN 'rejeitar' ELSE 'aprovar' END, v_instancia, btrim(p_motivo));
          UPDATE platform.review_case
             SET estado = CASE v_instancia WHEN 'recurso' THEN 'decidido_final' ELSE 'decidido' END,
                 efeito_pendente_at = CASE WHEN p_resposta IN ('suspender', 'levantar') THEN clock_timestamp() END
           WHERE id = v_caso.id;
          PERFORM platform.audit_append(
            v_caso.tenant_id, 'staff', v_operador, 'review.acesso', 'review_case',
            v_caso.id::text || ':' || p_resposta, NULL,
            sha256(convert_to(v_caso.id::text || chr(31) || p_resposta || chr(31) || btrim(p_motivo), 'UTF8')));
          RETURN CASE p_resposta WHEN 'soltar' THEN 'numero_solto' WHEN 'manter' THEN 'numero_mantido_preso'
                                 WHEN 'visto' THEN 'caso_visto' WHEN 'nao_suspender' THEN 'conta_aceite'
                                 WHEN 'suspender' THEN 'loja_a_suspender' ELSE 'suspensao_a_levantar' END;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {RESPONDER} IS "
        "'Uma pessoa da KAMBA responde a um caso da v_casos_por_ver, com o motivo (KAM-540): soltar ou manter um numero "
        "divergente, marcar um teste falhado como visto, suspender ou nao uma loja que mudou de conta, e levantar essa "
        "suspensao, que e de outra pessoa. SECURITY DEFINER porque o kamba_breakglass nao toca nas tabelas; so ele a "
        "executa, e so no tenant do contexto.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {RESPONDER} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {RESPONDER} TO kamba_breakglass")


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
    _trocar(LER, RAMO_NOVO + RAMO_SEGUINTE, RAMO_SEGUINTE)
    _trocar(LER, LISTA_NOVA, LISTA)
    op.execute(f"DROP FUNCTION {RESPONDER}")
    op.execute(f"DROP VIEW {VISTA}")
    # Com a RLS `FORCE` o dono da tabela tambem nao ve linhas: sem isto o `DELETE` apagava zero, e a regra nao entrava.
    op.execute(f"ALTER TABLE {AVISOS} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"DELETE FROM {AVISOS} WHERE aviso IN ({NOVOS})")
    op.execute(f"ALTER TABLE {AVISOS} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"ALTER TABLE {AVISOS} DROP CONSTRAINT onboarding_aviso_aviso_ck, DROP CONSTRAINT onboarding_aviso_motivo_ck, "
        f"ADD CONSTRAINT onboarding_aviso_aviso_ck CHECK (aviso IN ('rejeitado', 'pedir_info', {SEM_MOTIVO})), "
        f"ADD CONSTRAINT onboarding_aviso_motivo_ck CHECK (aviso IN ({SEM_MOTIVO}) OR {COM_MOTIVO})"
    )
