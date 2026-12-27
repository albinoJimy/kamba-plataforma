"""Uma pessoa da KAMBA decide a limitacao de uma loja: a que o dono recorre, e a das vendas por marcar (KAM-529).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que faltava

A escada do KAM-097 limita uma loja sozinha, e a limitacao nao acaba: so um recurso aceite a tira. O recurso
estava escrito (`pedirRecurso`) e nenhum processo o chamava, porque o painel corre como `kamba_app`, que nao toca na
`review_case`. O dono tambem nao sabia que estava limitado.

As vendas pagas que a loja nao deu por entregues, sozinhas, deixaram de a limitar (decisao do fundador de 2026-12-27): a
escada para no aviso, e o lote abre um caso para uma pessoa ver. Decide-se pela mesma porta.

## O que muda

```text
loja_limitacao              o que o dono pode saber da limitacao em vigor: desde quando, se foi automatica, e o recurso
loja_recorrer_da_limitacao  o dono pede que uma pessoa a reveja, uma vez por limitacao
v_limitacoes_por_decidir    os recursos e as vendas por marcar que esperam, para quem decide e para o alerta
revisao_limitacao_decidir   uma pessoa solta ou limita a loja, pelo acesso de excepcao (0142)
breakglass_ler              ganha a leitura `limitacoes`
tenant.limitation_changed   sai a cada aviso ou limitacao, e a cada resposta a um recurso; o AGR di-lo ao dono
```

**O dono nunca ve a heuristica** (KAM-097, criterio 9): a `loja_limitacao` nao devolve sinais, pesos, risco nem o motivo
interno.

**Quem aplica a decisao e o lote** (`reaplicarEfeitos`, KAM-198), que grava a linha do desfecho na `ts_sanction`. Aqui so
se marca que ha um efeito por aplicar. O evento sai da propria linha, por *trigger*: quem quer que a grave, na mesma
transaccao.

## O `downgrade`

Tira o que acrescentou, com os avisos deste tipo, que so ela tem. Os casos, as decisoes e as sancoes ficam.
"""

from __future__ import annotations

from alembic import op

revision = "0163"
down_revision = "0160"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao le a vista, nem chama as funcoes.
fase = "expand"

ESTADO = "platform.loja_limitacao()"
RECORRER = "platform.loja_recorrer_da_limitacao()"
VISTA = "platform.v_limitacoes_por_decidir"
DECIDIR = "platform.revisao_limitacao_decidir(uuid, text, text, text)"
LER = "platform.breakglass_ler(text, text)"
EMITIR = "platform.ts_limitacao_mudou()"
TRIGGER = "ts_sanction_limitacao_mudou"
TIPO = "tenant.limitation_changed"
#: Os casos que o lote abre pelas vendas que a loja nao deu por entregues (`CHAVE_DAS_VENDAS` no `trust/lote.ts`).
DAS_VENDAS = "starts_with(r.motivo_codigo, 'sancao_limitacao:entregas.')"
#: A loja ja esta limitada: as vendas por marcar deixam de ser pergunta, e quem decide e o recurso.
JA_LIMITADA = """EXISTS (SELECT 1 FROM platform.ts_sanction v
                         WHERE v.tenant_id = r.tenant_id AND v.recurso_de IS NULL AND v.passo <> 'aviso'
                           AND NOT EXISTS (SELECT 1 FROM platform.ts_sanction d
                                            WHERE d.tenant_id = v.tenant_id AND d.recurso_de = v.id
                                              AND d.recurso_estado = 'provido'))"""
#: O que o AGR passa a receber, na forma da `0052`.
LINHAS = (("agr_vendedor", "tenant.limitation_changed", "1", "atendimento", "false"),)

LISTA = "'mortos', 'nomes', 'lojas', 'loja')"
LISTA_NOVA = "'mortos', 'nomes', 'limitacoes', 'lojas', 'loja')"
RAMO_SEGUINTE = "\n            WHEN 'mortos' THEN"
RAMO_NOVO = """
            WHEN 'limitacoes' THEN
              SELECT jsonb_agg(jsonb_build_object(
                       'id', r.caso_id, 'origem', r.origem, 'segundos', extract(epoch FROM now() - r.pedido_at)::bigint,
                       'limitada_ha', extract(epoch FROM now() - r.limitada_at)::bigint, 'sinais', r.sinais))
                INTO v_linhas FROM platform.v_limitacoes_por_decidir r WHERE r.caso_estado IN ('aberto', 'em_analise');"""


def upgrade() -> None:
    _do_dono()
    _vista()
    _decidir()
    _evento()
    _trocar(LER, LISTA, LISTA_NOVA)
    _trocar(LER, RAMO_SEGUINTE, RAMO_NOVO + RAMO_SEGUINTE)
    for consumer, tipo, versao_max, finalidade, exige_ordem in LINHAS:
        op.execute(
            "INSERT INTO platform.evt_subscricoes (consumer, tipo, versao_max, finalidade, exige_ordem, activo) "
            f"VALUES ('{consumer}', '{tipo}', {versao_max}, '{finalidade}', {exige_ordem}, true)"
        )


def _do_dono() -> None:
    op.execute(
        f"""
        CREATE FUNCTION {ESTADO}
        RETURNS TABLE (sancao_id uuid, desde timestamptz, automatica boolean, recurso text)
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
          SELECT s.id, s.em, s.origem = 'automatica',
                 CASE WHEN EXISTS (SELECT 1 FROM platform.ts_sanction d
                                    WHERE d.tenant_id = s.tenant_id AND d.recurso_de = s.id) THEN 'mantido'
                      WHEN EXISTS (SELECT 1 FROM platform.review_case r
                                    WHERE r.tenant_id = s.tenant_id AND r.tipo = 'recurso'
                                      AND r.motivo_codigo = 'sancao:' || s.id::text) THEN 'pedido'
                      ELSE 'por_pedir' END
            FROM platform.ts_sanction s
           WHERE s.tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
             AND s.passo = 'limitacao' AND s.recurso_de IS NULL
             AND NOT EXISTS (SELECT 1 FROM platform.ts_sanction d
                              WHERE d.tenant_id = s.tenant_id AND d.recurso_de = s.id AND d.recurso_estado = 'provido')
           ORDER BY s.em DESC, s.id DESC LIMIT 1
        $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {ESTADO} IS "
        "'A limitacao em vigor da loja do contexto, como o dono a pode ver (KAM-529): desde quando, se foi "
        "automatica, e o recurso: por_pedir, pedido ou mantido. Sem linhas, nao esta limitada. Nunca devolve o "
        "motivo. SECURITY DEFINER porque o kamba_app nao le a review_case.'"
    )
    op.execute(
        f"""
        CREATE FUNCTION {RECORRER} RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_l record;
        BEGIN
          SELECT * INTO v_l FROM {ESTADO};
          IF NOT FOUND THEN
            RETURN 'sem_limitacao';
          ELSIF v_l.recurso <> 'por_pedir' THEN
            RETURN 'ja_pedido';
          END IF;
          -- Os prazos sao de quem o poe a frente das pessoas, na volta seguinte do lote (`drenarTriagem`).
          INSERT INTO platform.review_case (tipo, tenant_id, motivo_codigo, motivo_interno, motivo_publico,
                                            evidencias, estado, prioridade, sla_alerta_at, sla_due_at)
          VALUES ('recurso', NULLIF(current_setting('app.tenant_id', true), '')::uuid,
                  'sancao:' || v_l.sancao_id::text, 'recurso de uma limitacao, pedido no painel',
                  'nao_foi_possivel_validar',
                  jsonb_build_array(jsonb_build_object('tipo', 'ts_sanction', 'ref', v_l.sancao_id::text)),
                  'em_triagem_automatica', 5, now(), now())
          ON CONFLICT ON CONSTRAINT review_case_abertura_uq DO NOTHING;
          RETURN CASE WHEN FOUND THEN 'pedido' ELSE 'ja_pedido' END;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {RECORRER} IS "
        "'O dono pede que uma pessoa da KAMBA reveja a limitacao em vigor, uma vez por limitacao "
        "(KAM-529). Devolve pedido, ja_pedido ou sem_limitacao. SECURITY DEFINER porque o "
        "kamba_app nao escreve na review_case; so abre este caso, e so no tenant do contexto.'"
    )
    for funcao in (ESTADO, RECORRER):
        op.execute(f"REVOKE ALL ON FUNCTION {funcao} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {funcao} TO kamba_app")


def _vista() -> None:
    # Sai daqui quando o lote aplica a decisao (`efeito_pendente_at`), e nao quando a pessoa decide.
    op.execute(
        f"""
        CREATE VIEW {VISTA} WITH (security_invoker = true) AS
        SELECT r.tenant_id, r.id AS caso_id, CASE r.tipo WHEN 'recurso' THEN 'recurso' ELSE 'vendas_por_marcar' END AS origem,
               r.estado AS caso_estado, r.criado_at AS pedido_at, s.em AS limitada_at,
               (SELECT coalesce(jsonb_object_agg(g.tipo, g.n), '{{}}'::jsonb)
                  FROM (SELECT x.tipo, count(*) AS n FROM platform.ts_signal x
                         WHERE x.tenant_id = r.tenant_id AND x.ocorrido_em > now() - interval '180 days'
                         GROUP BY x.tipo) g) AS sinais,
               CASE WHEN r.estado = 'em_triagem_automatica' THEN r.criado_at < now() - interval '1 hour'
                    WHEN r.estado IN ('aberto', 'em_analise', 'escalado') THEN r.sla_alerta_at < now()
                    ELSE r.efeito_pendente_at < now() - interval '1 hour' END AS parado
          FROM platform.review_case r
          LEFT JOIN platform.ts_sanction s
            ON s.tenant_id = r.tenant_id AND r.tipo = 'recurso' AND 'sancao:' || s.id::text = r.motivo_codigo
         WHERE (s.passo = 'limitacao' OR (r.tipo = 'trust' AND {DAS_VENDAS} AND NOT {JA_LIMITADA}))
           AND (r.estado IN ('em_triagem_automatica', 'aberto', 'em_analise', 'escalado') OR r.efeito_pendente_at IS NOT NULL)
        """
    )
    op.execute(
        f"COMMENT ON VIEW {VISTA} IS "
        "'As limitacoes que esperam por uma pessoa (KAM-529): os recursos dos donos, e as lojas com vendas por marcar, "
        "com quantos sinais de cada tipo e se esta parado. Sai daqui quando o lote aplica a decisao. Sob a RLS de quem "
        "le: o kamba_batch ve todas as lojas.'"
    )
    op.execute(f"REVOKE ALL ON {VISTA} FROM PUBLIC")
    op.execute(f"GRANT SELECT ON {VISTA} TO kamba_batch")


def _decidir() -> None:
    # A forma da `revisao_nome_decidir` (`0151`).
    op.execute(
        f"""
        CREATE FUNCTION platform.revisao_limitacao_decidir(p_caso uuid, p_decisao text, p_motivo text, p_operador text)
        RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_operador text := lower(btrim(p_operador));
          -- O `revisor_id` e um uuid: o da pessoa tira-se do codigo dela, sempre o mesmo. O codigo fica no
          -- `audit_log`.
          v_revisor  uuid := md5('pessoa:' || lower(btrim(p_operador)))::uuid;
          v_caso     platform.review_case;
        BEGIN
          IF p_decisao IS NULL OR p_decisao NOT IN ('aprovar', 'rejeitar') THEN
            RAISE EXCEPTION 'ou se limita a loja, ou nao' USING ERRCODE = 'check_violation';
          ELSIF v_operador IS NULL OR v_operador !~ '^[a-z][a-z0-9-]{{1,31}}$' THEN
            RAISE EXCEPTION 'quem decide tem de ter identidade' USING ERRCODE = 'check_violation';
          ELSIF p_motivo IS NULL OR length(btrim(p_motivo)) NOT BETWEEN 5 AND 120 THEN
            RAISE EXCEPTION 'o motivo leva 5 a 120 letras' USING ERRCODE = 'check_violation';
          END IF;
          SELECT * INTO v_caso FROM platform.review_case r
           WHERE r.id = p_caso AND ((r.tipo = 'recurso' AND starts_with(r.motivo_codigo, 'sancao:'))
                                    OR (r.tipo = 'trust' AND {DAS_VENDAS} AND NOT {JA_LIMITADA})) FOR UPDATE;
          IF NOT FOUND THEN
            RETURN 'limitacao_desconhecida';
          ELSIF v_caso.estado NOT IN ('aberto', 'em_analise') THEN
            RETURN 'limitacao_ja_decidida';
          ELSIF EXISTS (SELECT 1 FROM platform.ts_sanction s
                         WHERE s.tenant_id = v_caso.tenant_id AND v_caso.motivo_codigo = 'sancao:' || s.id::text
                           AND s.autor = v_revisor::text) THEN
            RETURN 'limitacao_da_mesma_pessoa';
          END IF;
          INSERT INTO platform.review_decision_log (case_id, tenant_id, revisor_id, decisao, regra)
          VALUES (v_caso.id, v_caso.tenant_id, v_revisor, p_decisao, btrim(p_motivo));
          UPDATE platform.review_case SET estado = 'decidido', efeito_pendente_at = clock_timestamp()
           WHERE id = v_caso.id;
          PERFORM platform.audit_append(
            v_caso.tenant_id, 'staff', v_operador, 'review.acesso', 'review_case',
            v_caso.id::text || ':' || p_decisao, NULL,
            sha256(convert_to(v_caso.id::text || chr(31) || p_decisao || chr(31) || btrim(p_motivo), 'UTF8')));
          RETURN CASE WHEN v_caso.tipo = 'recurso' AND p_decisao = 'aprovar' THEN 'limitacao_levantada'
                      WHEN v_caso.tipo = 'recurso' THEN 'limitacao_mantida'
                      WHEN p_decisao = 'aprovar' THEN 'limitacao_dispensada' ELSE 'limitacao_decidida' END;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {DECIDIR} IS "
        "'Uma pessoa da KAMBA decide se uma loja fica limitada, com o motivo (KAM-529): aprovar solta-a, rejeitar "
        "limita-a. Num recurso devolve limitacao_levantada ou limitacao_mantida, e num caso de vendas por marcar "
        "limitacao_dispensada ou limitacao_decidida; e limitacao_ja_decidida, limitacao_desconhecida ou "
        "limitacao_da_mesma_pessoa: quem limitou nao decide o recurso. O lote "
        "aplica a decisao na volta seguinte. SECURITY DEFINER porque o kamba_breakglass nao toca nas tabelas; so "
        "ele a executa, e so no tenant do contexto.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {DECIDIR} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {DECIDIR} TO kamba_breakglass")


def _evento() -> None:
    # Sem `SECURITY DEFINER`: quem grava uma sancao (`kamba_app` e `kamba_batch`) ja executa a `evt_emitir`.
    op.execute(
        f"""
        CREATE FUNCTION {EMITIR} RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = pg_catalog, platform AS $func$
        BEGIN
          PERFORM platform.evt_emitir(
            '{TIPO}', 1::smallint, NEW.tenant_id, 'tenant', NEW.tenant_id::text,
            jsonb_build_object('mudanca', CASE
              WHEN NEW.passo = 'aviso' THEN 'avisada'
              WHEN NEW.recurso_estado = 'provido' THEN 'levantada'
              WHEN NEW.recurso_estado = 'negado' THEN 'mantida'
              WHEN NEW.origem = 'humana' THEN 'decidida' ELSE 'aplicada' END),
            'P0', ARRAY['atendimento']);
          RETURN NULL;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {EMITIR} IS "
        "'Emite o tenant.limitation_changed de cada aviso automatico e de cada limitacao aplicada, levantada ou mantida "
        "(KAM-529), na transaccao que a grava.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {EMITIR} FROM PUBLIC")
    op.execute(
        f"CREATE TRIGGER {TRIGGER} AFTER INSERT ON platform.ts_sanction "
        "FOR EACH ROW WHEN (NEW.passo = 'limitacao' OR (NEW.passo = 'aviso' AND NEW.origem = 'automatica')) "
        f"EXECUTE FUNCTION {EMITIR}"
    )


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
    op.execute(f"DROP TRIGGER {TRIGGER} ON platform.ts_sanction")
    op.execute(f"DROP FUNCTION {EMITIR}")
    op.execute("ALTER TABLE platform.held_notices NO FORCE ROW LEVEL SECURITY")
    op.execute(f"DELETE FROM platform.held_notices WHERE tipo = '{TIPO}'")
    op.execute("ALTER TABLE platform.held_notices FORCE ROW LEVEL SECURITY")
    op.execute(f"DELETE FROM platform.evt_subscricoes WHERE consumer = 'agr_vendedor' AND tipo = '{TIPO}'")
    _trocar(LER, RAMO_NOVO + RAMO_SEGUINTE, RAMO_SEGUINTE)
    _trocar(LER, LISTA_NOVA, LISTA)
    op.execute(f"DROP FUNCTION {DECIDIR}")
    op.execute(f"DROP VIEW {VISTA}")
    op.execute(f"DROP FUNCTION {RECORRER}")
    op.execute(f"DROP FUNCTION {ESTADO}")
