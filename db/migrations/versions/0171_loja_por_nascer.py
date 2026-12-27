"""Uma pessoa da KAMBA repete ou desfaz a criacao de uma loja que parou (KAM-530).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que faltava

Um passo da criacao de uma loja que falha tres vezes fica `escalado` e abre um caso `saga` na fila de revisao. Ninguem
tinha como lhe responder, e um caso em `provisionando` nao se podia cancelar: a loja ficava parada para sempre.

## O que muda

```text
onboarding_transicoes   um caso em `provisionando` passa a poder ser cancelado
v_lojas_por_nascer      os casos que esperam, com o passo e a causa
revisao_saga_decidir    uma pessoa manda repetir ou desfazer, pelo acesso de excepcao (0142)
breakglass_ler          ganha a leitura `por-nascer`
```

**A decisao nao fala com o mundo.** Repetir da ao passo outras tres tentativas, sem apagar as que falharam, e o lote corre-o. Desfazer cancela o
caso, e o lote apaga a chave, a conta e os segredos; se falhar, repete.

## O `downgrade`

Tira o que acrescentou. Um caso cancelado entretanto fica cancelado.
"""

from __future__ import annotations

from alembic import op

revision = "0171"
down_revision = "0167"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao le a vista, nem chama a funcao.
fase = "expand"

VISTA = "platform.v_lojas_por_nascer"
DECIDIR = "platform.revisao_saga_decidir(uuid, text, text, text)"
TRANSICOES = "platform.onboarding_transicoes()"
LER = "platform.breakglass_ler(text, text)"
#: Os casos que o ciclo da criacao abre. Os do teste (`smoke:`) tambem sao `saga` e nao sao destes.
DESTES = "r.tipo = 'saga' AND starts_with(r.motivo_codigo, 'saga:')"

LINHA = "('aprovado', 'cancelar', 'cancelado'),"
LINHA_NOVA = """('aprovado', 'cancelar', 'cancelado'),
                 ('provisionando', 'cancelar', 'cancelado'),"""
LISTA = "'mortos', 'nomes', 'limitacoes', 'lojas', 'loja')"
LISTA_NOVA = "'mortos', 'nomes', 'limitacoes', 'por-nascer', 'lojas', 'loja')"
RAMO_SEGUINTE = "\n            WHEN 'mortos' THEN"
RAMO_NOVO = """
            WHEN 'por-nascer' THEN
              SELECT jsonb_agg(jsonb_build_object(
                       'id', r.caso_id, 'segundos', extract(epoch FROM now() - r.desde)::bigint,
                       'passo', r.passo, 'causa', r.causa))
                INTO v_linhas FROM platform.v_lojas_por_nascer r;"""


def upgrade() -> None:
    _trocar(TRANSICOES, LINHA, LINHA_NOVA)
    op.execute(
        f"""
        CREATE VIEW {VISTA} WITH (security_invoker = true) AS
        SELECT r.tenant_id, r.id AS caso_id, r.criado_at AS desde, p.step AS passo, p.error_code AS causa
          FROM platform.review_case r
          JOIN platform.onboarding_case c ON c.id = r.onboarding_id AND c.tenant_id = r.tenant_id
          JOIN platform.provisioning_step p
            ON p.onboarding_id = c.id AND p.tenant_id = c.tenant_id AND p.status = 'escalado'
         WHERE {DESTES} AND r.estado IN ('em_triagem_automatica', 'aberto', 'em_analise', 'escalado')
           AND c.fase IN ('aprovado', 'provisionando')
        """
    )
    op.execute(
        f"COMMENT ON VIEW {VISTA} IS "
        "'As lojas aprovadas cuja criacao parou num passo, a espera de uma pessoa (KAM-530): o passo e a classe do erro. "
        "Sob a RLS de quem le: o kamba_batch ve todas.'"
    )
    op.execute(f"REVOKE ALL ON {VISTA} FROM PUBLIC")
    op.execute(f"GRANT SELECT ON {VISTA} TO kamba_batch")
    _decidir()
    _trocar(LER, LISTA, LISTA_NOVA)
    _trocar(LER, RAMO_SEGUINTE, RAMO_NOVO + RAMO_SEGUINTE)


def _decidir() -> None:
    # A forma da `revisao_limitacao_decidir` (`0163`). O caso de onboarding tranca-se primeiro, como no `advance_case`.
    op.execute(
        f"""
        CREATE FUNCTION platform.revisao_saga_decidir(p_caso uuid, p_decisao text, p_motivo text, p_operador text)
        RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_operador text := lower(btrim(p_operador));
          v_revisor  uuid := md5('pessoa:' || lower(btrim(p_operador)))::uuid;
          v_caso     platform.review_case;
        BEGIN
          IF p_decisao IS NULL OR p_decisao NOT IN ('repetir', 'desfazer') THEN
            RAISE EXCEPTION 'ou se repete a criacao da loja, ou se desfaz' USING ERRCODE = 'check_violation';
          ELSIF v_operador IS NULL OR v_operador !~ '^[a-z][a-z0-9-]{{1,31}}$' THEN
            RAISE EXCEPTION 'quem decide tem de ter identidade' USING ERRCODE = 'check_violation';
          ELSIF p_motivo IS NULL OR length(btrim(p_motivo)) NOT BETWEEN 5 AND 120 THEN
            RAISE EXCEPTION 'o motivo leva 5 a 120 letras' USING ERRCODE = 'check_violation';
          END IF;
          PERFORM 1 FROM platform.onboarding_case c JOIN platform.review_case r ON r.onboarding_id = c.id
            WHERE r.id = p_caso FOR UPDATE OF c;
          SELECT r.* INTO v_caso FROM platform.review_case r WHERE r.id = p_caso AND {DESTES} FOR UPDATE;
          IF NOT FOUND THEN
            RETURN 'loja_por_nascer_desconhecida';
          ELSIF NOT EXISTS (SELECT 1 FROM {VISTA} v WHERE v.caso_id = p_caso) THEN
            RETURN 'loja_por_nascer_ja_decidida';
          END IF;
          IF p_decisao = 'repetir' THEN
            UPDATE platform.provisioning_step SET status = 'falhado', atualizado_at = now()
             WHERE onboarding_id = v_caso.onboarding_id AND tenant_id = v_caso.tenant_id AND status = 'escalado';
          ELSE
            PERFORM platform.advance_case(v_caso.onboarding_id, 'cancelar', 'breakglass:' || v_operador);
          END IF;
          INSERT INTO platform.review_decision_log (case_id, tenant_id, revisor_id, decisao, regra)
          VALUES (v_caso.id, v_caso.tenant_id, v_revisor,
                  CASE p_decisao WHEN 'repetir' THEN 'aprovar' ELSE 'rejeitar' END, btrim(p_motivo));
          -- Um caso que a quota da origem reteve ainda nao estava na fila, e so se decide a partir dela.
          UPDATE platform.review_case SET estado = 'aberto' WHERE id = v_caso.id AND estado = 'em_triagem_automatica';
          UPDATE platform.review_case SET estado = 'decidido' WHERE id = v_caso.id;
          PERFORM platform.audit_append(
            v_caso.tenant_id, 'staff', v_operador, 'review.acesso', 'review_case',
            v_caso.id::text || ':' || p_decisao, NULL,
            sha256(convert_to(v_caso.id::text || chr(31) || p_decisao || chr(31) || btrim(p_motivo), 'UTF8')));
          RETURN CASE p_decisao WHEN 'repetir' THEN 'loja_a_repetir' ELSE 'loja_a_desfazer' END;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {DECIDIR} IS "
        "'Uma pessoa da KAMBA responde a uma loja cuja criacao parou, com o motivo (KAM-530): repetir da ao passo outras "
        "tres tentativas, desfazer cancela o caso e o lote apaga o que se criou. Devolve loja_a_repetir, "
        "loja_a_desfazer, loja_por_nascer_ja_decidida ou loja_por_nascer_desconhecida. SECURITY DEFINER porque o "
        "kamba_breakglass nao toca nas tabelas; so ele a executa, e so no tenant do contexto.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {DECIDIR} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {DECIDIR} TO kamba_breakglass")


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
    op.execute(f"DROP FUNCTION {DECIDIR}")
    op.execute(f"DROP VIEW {VISTA}")
    _trocar(TRANSICOES, LINHA_NOVA, LINHA)
