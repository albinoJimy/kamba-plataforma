"""As mensalidades e os custos vem a pagina dos gestores, e um mes confirma-se la por duas pessoas (KAM-657).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que muda

    gestao_leituras       aceita as listas `mensalidades` e `custos`
    gestao_mensalidades   o que a consola le em `mensalidades`, uma linha por mes por pagar, por loja e por conta da KAMBA
    gestao_custos         o que a consola le em `custos`, deste mes e do anterior
    gestao_com_vista      le as duas
    gestao_decidir        aceita aprovar-mes, nao-encontrada e avisado

**As duas funcoes novas so arrumam o que as da consola devolvem**: os valores sao os dela, e nenhum papel as alcanca. Quem as
chama e a `gestao_leitura_linhas`, depois de a leitura ficar escrita.

**O `fim` de um mes e o ultimo dia dele**, como o dono o le no painel. A consola mostra o dia seguinte.

**O que envelhece vai em `idades`**, para quem le uma linha poder assinar sem que o tempo a mude.

A conta onde a KAMBA recebe le-se, e nenhuma resposta daqui a muda.
"""

from __future__ import annotations

from alembic import op

revision = "0233"
down_revision = "0232"
branch_labels = None
depends_on = None
# Acrescenta. A pagina anterior nao pede as listas novas.
fase = "expand"

DECIDIR = "platform.gestao_decidir(text, text, bytea, bytea, bytea, bytea)"
COM_VISTA = "platform.gestao_com_vista(text)"

LISTA = "('ver-documentos', 'documentos')"
LISTA_NOVO = "('aprovar-mes', 'mensalidades'), ('nao-encontrada', 'mensalidades'), ('avisado', 'mensalidades'), ('ver-documentos', 'documentos')"
VERIFICAR = "'parar', 'ver-documentos')"
VERIFICAR_NOVO = "'parar', 'ver-documentos', 'avisado')"
TRANCA = "IF v_lista IN ('retidos', 'paradas', 'documentos') THEN"
TRANCA_NOVO = "IF v_lista IN ('retidos', 'paradas', 'documentos', 'mensalidades') THEN"
TRANCAR = "              PERFORM 1 FROM platform.review_case r WHERE v_lista = 'documentos'"
TRANCAR_NOVO = """              PERFORM 1 FROM platform.billing_cycles c WHERE v_lista = 'mensalidades'
                 AND c.id = (SELECT p.billing_cycle_id FROM platform.payment_charges p WHERE p.id = v_caso) FOR UPDATE;
              PERFORM 1 FROM platform.review_case r WHERE v_lista = 'documentos'"""
LIBERTAR = "              WHEN 'libertar' THEN"
LIBERTAR_NOVO = """              WHEN 'aprovar-mes' THEN
                v_desfecho := platform.mensalidade_aprovar(
                  (v_linha ->> 'loja')::uuid, v_caso, (v_p ->> 'valor_visto_minor')::bigint, v_motivo, v_pessoa);
              WHEN 'nao-encontrada' THEN
                v_desfecho := platform.mensalidade_nao_encontrada((v_linha ->> 'loja')::uuid, v_caso, v_motivo, v_pessoa);
              WHEN 'avisado' THEN
                -- De um mes, todos os avisos dele que nao sairam: disseram-se na mesma conversa. De uma loja, o valor novo.
                v_desfecho := 'mensalidade_aviso_desconhecido';
                IF (v_linha -> 'por_avisar') = 'true'::jsonb THEN
                  v_desfecho := platform.mensalidade_avisado((v_linha ->> 'loja')::uuid, NULL, v_motivo, v_pessoa);
                END IF;
                FOR v_outra IN SELECT a FROM jsonb_array_elements(
                    CASE jsonb_typeof(v_linha -> 'avisos') WHEN 'array' THEN v_linha -> 'avisos' END) a
                LOOP
                  v_desfecho := platform.mensalidade_avisado((v_linha ->> 'loja')::uuid, (v_outra ->> 'id')::uuid, v_motivo, v_pessoa);
                END LOOP;
              WHEN 'libertar' THEN"""
LINHAS = "ELSE platform.breakglass_ler(p_lista, '') END)"
LINHAS_NOVO = ("WHEN 'mensalidades' THEN platform.gestao_mensalidades() WHEN 'custos' THEN platform.gestao_custos() "
               "ELSE platform.breakglass_ler(p_lista, '') END)")
IDADES = "ARRAY['segundos', 'ultima', 'limitada_ha']"
IDADES_NOVO = "ARRAY['segundos', 'ultima', 'limitada_ha', 'idades']"
AS_DE_ANTES = "'casos', 'retidos', 'paradas', 'anomalias', 'limitacoes', 'nomes', 'por-nascer', 'documentos'"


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


def _listas(lista: str) -> None:
    op.execute("ALTER TABLE platform.gestao_leituras DROP CONSTRAINT gestao_leituras_lista_ck")
    op.execute(f"ALTER TABLE platform.gestao_leituras ADD CONSTRAINT gestao_leituras_lista_ck CHECK (lista IN ({lista}))")


def upgrade() -> None:
    _listas(f"{AS_DE_ANTES}, 'mensalidades', 'custos'")
    op.execute(
        """
        CREATE FUNCTION platform.gestao_mensalidades() RETURNS jsonb
        LANGUAGE sql
        SET search_path = pg_catalog, platform AS $func$
          WITH tudo AS MATERIALIZED (
            SELECT platform.mensalidades_ler() AS m, platform.mensalidade_declaracoes_ler() AS d
          ), lojas AS (
            SELECT l, jsonb_build_object(
                     'loja', l -> 'loja', 'nome', l -> 'nome', 'estado', l -> 'estado', 'parada', l ->> 'parada' IS NOT NULL) AS dela
              FROM tudo, jsonb_array_elements(tudo.m -> 'lojas') l
          ), linhas AS (
            SELECT 1 AS parte, x.dela || jsonb_build_object(
                     'tipo', 'mes', 'id', c -> 'id', 'segundos', c -> 'segundos', 'valor_minor', c -> 'valor_minor', 'moeda', 'AOA',
                     'inicio', c -> 'inicio', 'fim', (c ->> 'fim')::date - 1, 'aprovou', c -> 'aprovou', 'declarou', d.dito - 'segundos' - 'cobranca',
                     'avisos', (SELECT jsonb_agg(a - 'segundos' ORDER BY a ->> 'id')
                                  FROM jsonb_array_elements(CASE jsonb_typeof(c -> 'avisos') WHEN 'array' THEN c -> 'avisos' END) a),
                     'idades', jsonb_build_object('parada', x.l -> 'parada', 'declarou', d.dito -> 'segundos')) AS linha
              FROM lojas x
              CROSS JOIN LATERAL jsonb_array_elements(CASE jsonb_typeof(x.l -> 'cobrancas') WHEN 'array' THEN x.l -> 'cobrancas' END) c
              LEFT JOIN LATERAL (SELECT e AS dito FROM tudo, jsonb_array_elements(tudo.d) e WHERE e ->> 'cobranca' = c ->> 'id' LIMIT 1) d ON true
            UNION ALL
            SELECT 2, x.dela || jsonb_build_object(
                     'tipo', 'loja', 'id', x.l -> 'loja', 'segundos', NULL, 'valor_minor', NULL, 'moeda', NULL, 'por_avisar', x.l -> 'por_avisar',
                     'proximo', x.l -> 'proximo', 'proximo_minor', x.l -> 'proximo_minor', 'itens', x.l -> 'itens',
                     'idades', jsonb_build_object('parada', x.l -> 'parada')) FROM lojas x
            UNION ALL
            SELECT 3, (c - 'segundos') || jsonb_build_object('tipo', 'conta', 'segundos', c -> 'segundos')
              FROM tudo, jsonb_array_elements(tudo.m -> 'conta') c
          )
          SELECT coalesce(jsonb_agg(linha ORDER BY parte, linha ->> 'nome', linha ->> 'id'), '[]'::jsonb) FROM linhas
        $func$
        """
    )
    op.execute(
        """
        CREATE FUNCTION platform.gestao_custos() RETURNS jsonb
        LANGUAGE sql
        SET search_path = pg_catalog, platform AS $func$
          SELECT jsonb_agg(platform.custo_das_lojas_ler(m.mes) || jsonb_build_object('mes', m.mes) ORDER BY m.mes DESC)
            FROM (SELECT (date_trunc('month', now() AT TIME ZONE 'Africa/Luanda') - make_interval(months => i))::date AS mes
                    FROM generate_series(0, 1) i) m
        $func$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION platform.gestao_mensalidades(), platform.gestao_custos() FROM PUBLIC")
    _trocar(COM_VISTA, LINHAS, LINHAS_NOVO)
    _trocar(COM_VISTA, IDADES, IDADES_NOVO)
    _trocar(DECIDIR, LISTA, LISTA_NOVO)
    _trocar(DECIDIR, VERIFICAR, VERIFICAR_NOVO)
    _trocar(DECIDIR, TRANCA, TRANCA_NOVO)
    _trocar(DECIDIR, TRANCAR, TRANCAR_NOVO)
    _trocar(DECIDIR, LIBERTAR, LIBERTAR_NOVO)


def downgrade() -> None:
    _trocar(DECIDIR, LIBERTAR_NOVO, LIBERTAR)
    _trocar(DECIDIR, TRANCAR_NOVO, TRANCAR)
    _trocar(DECIDIR, TRANCA_NOVO, TRANCA)
    _trocar(DECIDIR, VERIFICAR_NOVO, VERIFICAR)
    _trocar(DECIDIR, LISTA_NOVO, LISTA)
    _trocar(COM_VISTA, IDADES_NOVO, IDADES)
    _trocar(COM_VISTA, LINHAS_NOVO, LINHAS)
    op.execute("DROP FUNCTION platform.gestao_custos()")
    op.execute("DROP FUNCTION platform.gestao_mensalidades()")
    # As que o lote ja passou ficam na cadeia de auditoria; as outras vao com a lista, como no `downgrade` da `0224`.
    op.execute("DELETE FROM platform.gestao_leituras WHERE lista IN ('mensalidades', 'custos')")
    _listas(AS_DE_ANTES)
