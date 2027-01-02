"""As decisoes de duas pessoas entram na pagina dos gestores, e a segunda nao recebe a prova da primeira (KAM-655).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que muda

    gestao_decidir          aceita libertar, retomar e levantar-suspensao, e chama as funcoes da consola
    breakglass_ler          diz tambem quando a primeira pessoa aprovou (`aprovou_em`), e se o pedido ja tem uma parte
                            paga (`parte_paga`). A consola nao os le
    gestao_com_vista        de quem aprovou da so o nome: o motivo e a prova nao chegam ao processo da pagina
    gestao_decididos(lista) os retidos e as paragens decididos nos ultimos sete dias, e por quem
    gestao_leitura_linhas   junta-os a lista, na mesma leitura registada

**As duas pessoas impoe-nas a base, como antes.** As funcoes da consola contam as aprovacoes, e por isso uma dada na consola
e outra na pagina somam-se, e a mesma pessoa nos dois lados nao.

**Libertar pede o valor que a pessoa viu no extracto.** Compara-se com o que a loja disse ter recebido, que a pagina nao sabe:
com uma parte ja paga, nao e o valor do pedido. Um valor diferente nao decide nada, e a assinatura fica guardada na mesma.

**A `vista` leva a primeira aprovacao inteira.** Se ela entra enquanto outra pessoa le, a resposta dessa recusa-se: quem
assinou a pensar que era a primeira nao passa a ser a segunda sem saber. Para valer tambem quando as duas entregam ao mesmo
tempo, tranca-se a cobranca ou a paragem **antes** de ler a lista, pela ordem das funcoes da consola.
"""

from __future__ import annotations

from alembic import op

revision = "0231"
down_revision = "0229"
branch_labels = None
depends_on = None
# Acrescenta. A pagina anterior mostra os ja decididos como se estivessem por decidir, enquanto nao se troca: responder-lhes
# nao muda nada (`caso_fora_da_lista`), e a base com o que era de antes nao fica a espera de nada.
fase = "expand"

DECIDIR = "platform.gestao_decidir(text, text, bytea, bytea, bytea, bytea)"
COM_VISTA = "platform.gestao_com_vista(text)"
LINHAS = "platform.gestao_leitura_linhas(text, uuid)"
LER = "platform.breakglass_ler(text, text)"
DECIDIDOS = "platform.gestao_decididos(text)"

LISTA = "('repetir-loja', 'por-nascer'), ('parar', 'casos')"
LISTA_NOVO = "('repetir-loja', 'por-nascer'), ('libertar', 'retidos'), ('retomar', 'paradas'), ('levantar-suspensao', 'casos'), ('parar', 'casos')"
LER_LISTA = "            v_linhas := platform.gestao_com_vista(v_lista);"
LER_LISTA_NOVO = """            -- Duas pessoas ao mesmo tempo: a que chega depois espera aqui, e le a aprovacao da outra.
            IF v_lista IN ('retidos', 'paradas') THEN
              PERFORM set_config('app.tenant_id', (v_p ->> 'loja')::uuid::text, true);
              PERFORM 1 FROM platform.payment_charges c WHERE v_lista = 'retidos'
                 AND c.id = (SELECT m.charge_id FROM platform.manual_confirmations m WHERE m.id = v_caso) FOR UPDATE;
              PERFORM 1 FROM platform.payment_confirmation_suspensions s WHERE v_lista = 'paradas' AND s.id = v_caso FOR UPDATE;
            END IF;
            v_linhas := platform.gestao_com_vista(v_lista);"""
RECUSAR = "              WHEN 'recusar' THEN v_desfecho :="
RECUSAR_NOVO = """              WHEN 'libertar' THEN
                IF EXISTS (SELECT 1 FROM platform.manual_confirmations m
                            WHERE m.id = v_caso AND m.valor_declarado_minor::text = v_p ->> 'valor_visto_minor') THEN
                  v_desfecho := platform.retido_decidir(v_caso, 'liberta', v_motivo, v_pessoa);
                ELSE
                  v_desfecho := 'valor_diferente';
                END IF;
              WHEN 'retomar' THEN
                IF v_p ->> 'prova' IS NULL OR v_p ->> 'prova' NOT IN ('presencial', 'documento', 'chamada') THEN
                  RAISE EXCEPTION 'gestao_decidir: falta dizer como se provou o numero' USING ERRCODE = 'check_violation';
                END IF;
                v_desfecho := platform.confirmacoes_levantar(v_caso, v_motivo, v_p ->> 'prova', v_pessoa);
              WHEN 'recusar' THEN v_desfecho :="""
RESPOSTA = "WHEN 'suspender-loja' THEN 'suspender' ELSE 'visto' END"
RESPOSTA_NOVO = "WHEN 'suspender-loja' THEN 'suspender' WHEN 'levantar-suspensao' THEN 'levantar' ELSE 'visto' END"
RETIDO = "WHERE d.confirmacao_id = r.confirmacao_id AND d.decisao = 'liberta')))"
RETIDO_NOVO = """WHERE d.confirmacao_id = r.confirmacao_id AND d.decisao = 'liberta'),
                       'aprovou_em', (SELECT min(d.criado_at) FROM platform.retained_payment_reviews d
                                       WHERE d.confirmacao_id = r.confirmacao_id AND d.decisao = 'liberta'),
                       'parte_paga', EXISTS (SELECT 1 FROM platform.manual_confirmations m JOIN platform.manual_confirmations p ON p.charge_id = m.charge_id
                                              WHERE m.id = r.confirmacao_id AND p.decisao = 'parcial')))"""
PARADA = "s.aprovado_por || ' (' || s.aprovado_prova || ', ' || s.aprovado_motivo || ')'))"
PARADA_NOVO = "s.aprovado_por || ' (' || s.aprovado_prova || ', ' || s.aprovado_motivo || ')', 'aprovou_em', s.aprovado_at))"
VISTA = "'hex')) ORDER BY n)"
VISTA_NOVO = """'hex'))
                   || CASE WHEN p_lista IN ('retidos', 'paradas') AND linha ->> 'aprovou' IS NOT NULL THEN jsonb_build_object(
                        'aprovou', split_part(coalesce(linha #>> '{aprovou,0}', linha ->> 'aprovou'), ' (', 1)) ELSE '{}'::jsonb END ORDER BY n)"""
DEVOLVE = "RETURN platform.gestao_com_vista(p_lista);"
DEVOLVE_NOVO = "RETURN platform.gestao_com_vista(p_lista) || platform.gestao_decididos(p_lista);"


def _trocar(funcao: str, antes: str, depois: str) -> None:
    """A da `0129`: troca um trecho no corpo que a base tem, e falha se nao o encontrar uma so vez."""
    op.execute(
        f"""
        DO $troca$
        DECLARE
          v_corpo text := pg_get_functiondef('{funcao}'::regprocedure);
          v_antes text := $a${antes}$a$;
        BEGIN
          IF (length(v_corpo) - length(replace(v_corpo, v_antes, ''))) <> length(v_antes) THEN
            RAISE EXCEPTION 'a {funcao} nao tem um, e um so, trecho para trocar';
          END IF;
          EXECUTE replace(v_corpo, v_antes, $d${depois}$d$);
        END $troca$
        """
    )


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION platform.gestao_decididos(p_lista text) RETURNS jsonb
        LANGUAGE plpgsql SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_loja   record;
          v_linhas jsonb;
          v_tudo   jsonb := '[]'::jsonb;
        BEGIN
          IF p_lista NOT IN ('retidos', 'paradas') THEN
            RETURN v_tudo;
          END IF;
          PERFORM set_config('app.leitura_breakglass', 'on', true);
          FOR v_loja IN SELECT t.id, t.nome FROM platform.tenants t ORDER BY t.nome, t.id LOOP
            PERFORM set_config('app.tenant_id', v_loja.id::text, true);
            IF p_lista = 'retidos' THEN
              SELECT jsonb_agg(jsonb_build_object(
                       'id', x.id, 'segundos', extract(epoch FROM now() - x.em)::bigint, 'como', x.como, 'quem', x.quem))
                INTO v_linhas
                FROM (SELECT d.confirmacao_id AS id, max(d.criado_at) AS em,
                             CASE WHEN bool_or(d.decisao = 'recusa') THEN 'recusado' ELSE 'libertado' END AS como,
                             jsonb_agg(d.operador ORDER BY d.criado_at)
                               FILTER (WHERE d.decisao = 'recusa' OR NOT EXISTS (SELECT 1 FROM platform.retained_payment_reviews o
                                                                                  WHERE o.confirmacao_id = d.confirmacao_id AND o.decisao = 'recusa')) AS quem
                        FROM platform.retained_payment_reviews d
                       WHERE d.tenant_id = v_loja.id
                       GROUP BY d.confirmacao_id
                      HAVING max(d.criado_at) > now() - interval '7 days'
                         AND (bool_or(d.decisao = 'recusa') OR count(*) >= 2)) x;
            ELSE
              SELECT jsonb_agg(jsonb_build_object(
                       'id', s.id, 'segundos', extract(epoch FROM now() - s.levantado_at)::bigint, 'pessoa', s.contact_id,
                       'como', 'retomada', 'quem', jsonb_build_array(s.aprovado_por, s.levantado_por)))
                INTO v_linhas FROM platform.payment_confirmation_suspensions s
               WHERE s.tenant_id = v_loja.id AND s.levantado_at > now() - interval '7 days';
            END IF;
            SELECT v_tudo || coalesce(jsonb_agg(l || jsonb_build_object('loja', v_loja.id, 'nome', v_loja.nome)), '[]'::jsonb)
              INTO v_tudo FROM jsonb_array_elements(v_linhas) l;
          END LOOP;
          PERFORM set_config('app.tenant_id', '', true);
          PERFORM set_config('app.leitura_breakglass', 'off', true);
          RETURN v_tudo;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {DECIDIDOS} IS "
        "'Os pagamentos retidos e as paragens que se decidiram nos ultimos sete dias, e quem os decidiu (KAM-655). Sem motivos nem "
        "provas. So a gestao_leitura_linhas a chama, depois de a leitura ficar registada.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {DECIDIDOS} FROM PUBLIC")
    _trocar(DECIDIR, LISTA, LISTA_NOVO)
    _trocar(DECIDIR, LER_LISTA, LER_LISTA_NOVO)
    _trocar(DECIDIR, RECUSAR, RECUSAR_NOVO)
    _trocar(DECIDIR, RESPOSTA, RESPOSTA_NOVO)
    _trocar(LER, RETIDO, RETIDO_NOVO)
    _trocar(LER, PARADA, PARADA_NOVO)
    _trocar(COM_VISTA, VISTA, VISTA_NOVO)
    _trocar(LINHAS, DEVOLVE, DEVOLVE_NOVO)


def downgrade() -> None:
    _trocar(LINHAS, DEVOLVE_NOVO, DEVOLVE)
    _trocar(COM_VISTA, VISTA_NOVO, VISTA)
    _trocar(LER, PARADA_NOVO, PARADA)
    _trocar(LER, RETIDO_NOVO, RETIDO)
    _trocar(DECIDIR, RESPOSTA_NOVO, RESPOSTA)
    _trocar(DECIDIR, RECUSAR_NOVO, RECUSAR)
    _trocar(DECIDIR, LER_LISTA_NOVO, LER_LISTA)
    _trocar(DECIDIR, LISTA_NOVO, LISTA)
    op.execute(f"DROP FUNCTION {DECIDIDOS}")
