"""O nome que fica para revisao abre um caso, e alguem da KAMBA decide-o pela chave (KAM-503).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que faltava

O WhatsApp dizia ao dono que a equipa ia rever o nome e que o avisava. O COM grava a decisao
`condicional`, mas corre como `kamba_app`, que nao toca na `review_case`: nenhum caso se abria, ninguem
o podia decidir, e ninguem avisava o dono.

## O que muda

```text
v_nomes_por_rever      os nomes de agora que esperam por uma pessoa, cada um com o caso dele, se o ha
revisao_nome_decidir   uma pessoa aprova ou recusa um caso, pelo acesso de excepcao (0142)
breakglass_ler         ganha a leitura `nomes`
agr_vendedor           subscreve o catalog.name_reviewed, que avisa o dono
```

**A vista e a unica pergunta**: o lote abre os casos por ela, a consola mostra-os por ela e o alerta
conta-os por ela. Um caso de um nome que o dono entretanto mudou deixa de la estar, e nao se fecha: se o
nome voltar, o caso volta com ele.

**Quem aplica a decisao e o lote** (`reaplicarEfeitos`, KAM-198), que grava a linha `humano` e emite o
evento: a base so aceita essa linha do `kamba_batch` (`0073`). Aqui so se marca que ha um efeito por
aplicar.

## O `downgrade`

Tira o que acrescentou, com os avisos deste tipo, que so ela tem. Os casos e as decisoes ficam.
"""

from __future__ import annotations

from alembic import op

revision = "0151"
down_revision = "0150"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao le a vista, nem chama a funcao.
fase = "expand"

VISTA = "platform.v_nomes_por_rever"
DECIDIR = "platform.revisao_nome_decidir(uuid, text, text, text)"
LER = "platform.breakglass_ler(text, text)"
TIPO = "catalog.name_reviewed"
#: O que o AGR passa a receber, na forma da `0052`.
LINHAS = (("agr_vendedor", "catalog.name_reviewed", "1", "atendimento", "false"),)

LISTA = "'mortos', 'lojas', 'loja')"
LISTA_COM_NOMES = "'mortos', 'nomes', 'lojas', 'loja')"
RAMO_SEGUINTE = "\n            WHEN 'mortos' THEN"
#: So os que se podem decidir: os que passam a quota do dia entram pelo lote (`drenarTriagem`).
RAMO_DOS_NOMES = """
            WHEN 'nomes' THEN
              SELECT jsonb_agg(jsonb_build_object(
                       'id', n.caso_id, 'segundos', extract(epoch FROM now() - n.desde)::bigint,
                       'produto', n.nome, 'categoria', n.categoria, 'regras', n.regras))
                INTO v_linhas FROM platform.v_nomes_por_rever n WHERE n.caso_estado IN ('aberto', 'em_analise');"""


def upgrade() -> None:
    _vista()
    _decidir()
    _trocar(LER, LISTA, LISTA_COM_NOMES)
    _trocar(LER, RAMO_SEGUINTE, RAMO_DOS_NOMES + RAMO_SEGUINTE)
    for consumer, tipo, versao_max, finalidade, exige_ordem in LINHAS:
        op.execute(
            "INSERT INTO platform.evt_subscricoes (consumer, tipo, versao_max, finalidade, exige_ordem, activo) "
            f"VALUES ('{consumer}', '{tipo}', {versao_max}, '{finalidade}', {exige_ordem}, true)"
        )


def _vista() -> None:
    # A versao e a da ultima linha do motor, como na `oferta_publicavel`: a decisao humana copia-a. A
    # chave leva o `sku` porque dois produtos com o mesmo nome sao dois casos, e a versao porque uma
    # politica nova volta a perguntar.
    op.execute(
        f"""
        CREATE VIEW {VISTA} WITH (security_invoker = true) AS
        SELECT p.tenant_id, p.sku, p.nome, p.categoria, p.sha, d.versao_politica, d.regras, d.desde,
               d.chave, r.id AS caso_id, r.estado AS caso_estado,
               -- Parado: ninguem o abriu, ninguem o decidiu no prazo, ou ninguem aplicou a decisao.
               -- Uma loja com casos na triagem do dia tem os outros em fila, e o prazo da triagem e que conta.
               CASE WHEN r.id IS NULL THEN d.desde < now() - interval '1 hour'
                      AND NOT EXISTS (SELECT 1 FROM platform.review_case t
                                       WHERE t.tenant_id = p.tenant_id AND t.tipo = 'catalogo'
                                         AND t.estado = 'em_triagem_automatica' AND t.motivo_codigo LIKE 'nome:%')
                    WHEN r.estado = 'em_triagem_automatica' THEN r.criado_at < now() - interval '3 days'
                    WHEN r.estado IN ('decidido', 'decidido_final') THEN
                      (SELECT max(l.em) FROM platform.review_decision_log l WHERE l.case_id = r.id)
                        < now() - interval '1 hour'
                    ELSE r.sla_alerta_at < now() END AS parado
          FROM (SELECT o.tenant_id, o.sku, o.nome, c.categoria,
                       platform.conteudo_sha256_do_produto(c.categoria, o.nome) AS sha
                  FROM platform.offer_terms o
                 CROSS JOIN LATERAL (
                       SELECT coalesce((SELECT s.sujeito_ref FROM platform.screening_decision s
                                         WHERE s.tenant_id = o.tenant_id AND s.sujeito_tipo = 'categoria'
                                         ORDER BY s.criado_at DESC, s.id DESC LIMIT 1), '') AS categoria) c
                 WHERE o.estado IN ('rascunho', 'pausado') AND o.deleted_at IS NULL
                   AND EXISTS (SELECT 1 FROM platform.screening_decision s
                                WHERE s.tenant_id = o.tenant_id AND s.sujeito_tipo = 'produto'
                                  AND s.sujeito_ref = o.sku AND s.decisao = 'condicional')
                   AND platform.oferta_publicavel(o.tenant_id, o.sku, o.nome) = 'por_rever') p
         CROSS JOIN LATERAL (
               SELECT s.versao_politica, s.regras, s.criado_at AS desde,
                      'nome:' || encode(sha256(convert_to(
                        p.sku || chr(31) || s.versao_politica || chr(31) || encode(p.sha, 'hex'), 'UTF8')),
                        'hex') AS chave
                 FROM platform.screening_decision s
                WHERE s.tenant_id = p.tenant_id AND s.sujeito_tipo = 'produto' AND s.sujeito_ref = p.sku
                  AND s.conteudo_sha256 = p.sha AND s.origem <> 'humano'
                  AND NOT 'classificador_indisponivel' = ANY (s.regras)
                ORDER BY s.criado_at DESC, s.id DESC LIMIT 1) d
          LEFT JOIN platform.review_case r
            ON r.tipo = 'catalogo' AND r.tenant_id = p.tenant_id AND r.onboarding_id IS NULL
           AND r.motivo_codigo = d.chave
        """
    )
    op.execute(
        f"COMMENT ON VIEW {VISTA} IS "
        "'Os nomes de produtos fora da venda que esperam por uma pessoa da KAMBA, com o caso de revisao de "
        "cada um, se o ha, e se esta parado (KAM-503). Sob a RLS de quem le: o kamba_batch ve todas as lojas.'"
    )
    op.execute(f"REVOKE ALL ON {VISTA} FROM PUBLIC")
    op.execute(f"GRANT SELECT ON {VISTA} TO kamba_batch")


def _decidir() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.revisao_nome_decidir(p_caso uuid, p_decisao text, p_motivo text, p_operador text)
        RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_operador text := lower(btrim(p_operador));
          v_caso     platform.review_case;
        BEGIN
          IF p_decisao IS NULL OR p_decisao NOT IN ('aprovar', 'rejeitar') THEN
            RAISE EXCEPTION 'um nome aprova-se ou rejeita-se' USING ERRCODE = 'check_violation';
          ELSIF v_operador IS NULL OR v_operador !~ '^[a-z][a-z0-9-]{{1,31}}$' THEN
            RAISE EXCEPTION 'quem decide tem de ter identidade' USING ERRCODE = 'check_violation';
          ELSIF p_motivo IS NULL OR length(btrim(p_motivo)) NOT BETWEEN 5 AND 120 THEN
            RAISE EXCEPTION 'o motivo leva 5 a 120 letras' USING ERRCODE = 'check_violation';
          END IF;
          SELECT * INTO v_caso FROM platform.review_case r
           WHERE r.id = p_caso AND r.tipo = 'catalogo' AND r.onboarding_id IS NULL FOR UPDATE;
          IF NOT FOUND THEN
            RETURN 'nome_desconhecido';
          ELSIF v_caso.estado NOT IN ('aberto', 'em_analise') THEN
            RETURN 'nome_ja_decidido';
          -- O dono mudou o nome, ou apagou o produto, depois de quem decide o ter lido.
          ELSIF NOT EXISTS (SELECT 1 FROM {VISTA} n WHERE n.caso_id = p_caso) THEN
            RETURN 'nome_mudou';
          END IF;
          -- O `revisor_id` e um uuid: o da pessoa tira-se do codigo dela, sempre o mesmo. O codigo fica no
          -- `audit_log`.
          INSERT INTO platform.review_decision_log (case_id, tenant_id, revisor_id, decisao, regra)
          VALUES (v_caso.id, v_caso.tenant_id, md5('pessoa:' || v_operador)::uuid, p_decisao, btrim(p_motivo));
          UPDATE platform.review_case SET estado = 'decidido', efeito_pendente_at = clock_timestamp()
           WHERE id = v_caso.id;
          PERFORM platform.audit_append(
            v_caso.tenant_id, 'staff', v_operador, 'review.acesso', 'review_case',
            v_caso.id::text || ':' || p_decisao, NULL,
            sha256(convert_to(v_caso.id::text || chr(31) || p_decisao || chr(31) || btrim(p_motivo), 'UTF8')));
          RETURN CASE p_decisao WHEN 'aprovar' THEN 'nome_aprovado' ELSE 'nome_recusado' END;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {DECIDIR} IS "
        "'Uma pessoa da KAMBA aprova ou rejeita o nome de um produto, com o motivo (KAM-503). Devolve "
        "nome_aprovado, nome_recusado, nome_ja_decidido, nome_mudou ou nome_desconhecido. O lote aplica a "
        "decisao na volta seguinte. SECURITY DEFINER porque o kamba_breakglass nao toca nas tabelas; so ele a "
        "executa, e so no tenant do contexto.'"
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
    op.execute("ALTER TABLE platform.held_notices NO FORCE ROW LEVEL SECURITY")
    op.execute(f"DELETE FROM platform.held_notices WHERE tipo = '{TIPO}'")
    op.execute("ALTER TABLE platform.held_notices FORCE ROW LEVEL SECURITY")
    op.execute(f"DELETE FROM platform.evt_subscricoes WHERE consumer = 'agr_vendedor' AND tipo = '{TIPO}'")
    _trocar(LER, RAMO_DOS_NOMES + RAMO_SEGUINTE, RAMO_SEGUINTE)
    _trocar(LER, LISTA_COM_NOMES, LISTA)
    op.execute(f"DROP FUNCTION {DECIDIR}")
    op.execute(f"DROP VIEW {VISTA}")
