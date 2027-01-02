"""Os documentos dos registos vem a pagina dos gestores, e abre-os a chave da pessoa (KAM-656).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que muda

    gestao_leituras          aceita a lista `documentos`
    revisao_documentos_ler   diz tambem quem ja aprovou (`aprovaram`) e quem deu a primeira decisao de um recurso
                             (`decidiram`), pelo resumo do codigo. A consola nao os le
    gestao_com_vista         le a lista `documentos`, com a `vista` sem as idades dos documentos
    gestao_decidir           aceita aprovar-caso, recusar-caso e pedir-documento, e abre os documentos de um caso

**Abrir pede uma assinatura, e por isso e uma decisao como as outras.** A pagina nao tem porta nenhuma para abrir documentos:
quem a tomasse lia os bilhetes de identidade de todos os registos. Assim le os dos casos que uma pessoa assinou para ver.
Uma assinatura abre os documentos de um caso, e a `revisao_documentos_abrir` deixa uma linha por cada um, antes da chave.

**A chave de cada documento sai da assinatura**: e o SHA-256 dela e do identificador do documento, em base64 de URL. Sabem-na
quem assinou, a pagina e o porteiro, sem a base ter de devolver um segredo. Serve uma vez e cinco minutos, como a da consola.

Quem le as assinaturas fazia a mesma conta. Por isso a `gestao_assinaturas_ler`, do papel de auditoria, so mostra uma que abriu
documentos depois de passarem os cinco minutos.
"""

from __future__ import annotations

from alembic import op

revision = "0232"
down_revision = "0231"
branch_labels = None
depends_on = None
# Acrescenta. A pagina anterior nao pede a lista nova.
fase = "expand"

DECIDIR = "platform.gestao_decidir(text, text, bytea, bytea, bytea, bytea)"
COM_VISTA = "platform.gestao_com_vista(text)"
LER = "platform.revisao_documentos_ler()"
ASSINATURAS = "platform.gestao_assinaturas_ler(timestamptz)"

DESDE = "FROM platform.gestao_assinaturas a WHERE a.feita_at >= p_desde),"
DESDE_NOVO = """FROM platform.gestao_assinaturas a WHERE a.feita_at >= p_desde
                AND (a.desfecho <> 'documento_aberto' OR a.feita_at < now() - interval '5 minutes')),"""

LISTA = "('parar', 'casos')"
LISTA_NOVO = ("('ver-documentos', 'documentos'), ('aprovar-caso', 'documentos'), ('recusar-caso', 'documentos'), "
              "('pedir-documento', 'documentos'), ('parar', 'casos')")
VERIFICAR = "v_resposta NOT IN ('suspender-loja', 'parar')"
VERIFICAR_NOVO = "v_resposta NOT IN ('suspender-loja', 'parar', 'ver-documentos')"
TRANCA = "IF v_lista IN ('retidos', 'paradas') THEN"
TRANCA_NOVO = "IF v_lista IN ('retidos', 'paradas', 'documentos') THEN"
TRANCAR = "              PERFORM 1 FROM platform.payment_confirmation_suspensions s WHERE"
TRANCAR_NOVO = """              PERFORM 1 FROM platform.review_case r WHERE v_lista = 'documentos' AND r.id = v_caso FOR UPDATE;
              PERFORM 1 FROM platform.payment_confirmation_suspensions s WHERE"""
LIBERTAR = "              WHEN 'libertar' THEN"
LIBERTAR_NOVO = """              WHEN 'ver-documentos' THEN
                v_desfecho := 'documento_desconhecido';
                FOR v_outra IN SELECT d FROM jsonb_array_elements(
                    CASE jsonb_typeof(v_linha -> 'documentos') WHEN 'array' THEN v_linha -> 'documentos' END) d
                LOOP
                  v_desfecho := platform.revisao_documentos_abrir((v_outra ->> 'id')::uuid, sha256(convert_to(translate(rtrim(
                    encode(sha256(p_assinatura || convert_to(v_outra ->> 'id', 'UTF8')), 'base64'), '='), '+/', '-_'), 'UTF8')), v_pessoa);
                  EXIT WHEN v_desfecho <> 'documento_aberto';
                END LOOP;
              WHEN 'aprovar-caso' THEN v_desfecho := platform.revisao_documentos_decidir(v_caso, 'aprovar', v_motivo, NULL, v_pessoa);
              WHEN 'recusar-caso' THEN v_desfecho := platform.revisao_documentos_decidir(v_caso, 'rejeitar', v_motivo, NULL, v_pessoa);
              WHEN 'pedir-documento' THEN
                v_desfecho := platform.revisao_documentos_decidir(v_caso, 'pedir_info', v_motivo, v_p ->> 'documento', v_pessoa);
              WHEN 'libertar' THEN"""
LINHAS = "FROM jsonb_array_elements(platform.breakglass_ler(p_lista, ''))"
LINHAS_NOVO = ("FROM jsonb_array_elements(CASE p_lista WHEN 'documentos' THEN platform.revisao_documentos_ler() "
               "ELSE platform.breakglass_ler(p_lista, '') END)")
TEXTO = "                   ELSE (linha - ARRAY"
TEXTO_NOVO = """                   WHEN p_lista = 'documentos' THEN (linha - 'segundos' || jsonb_build_object('documentos', (
                     SELECT jsonb_agg(d - 'segundos' ORDER BY d ->> 'id') FROM jsonb_array_elements(
                       CASE jsonb_typeof(linha -> 'documentos') WHEN 'array' THEN linha -> 'documentos' END) d)))::text
                   ELSE (linha - ARRAY"""
DOCUMENTOS = "                     'documentos', (SELECT jsonb_agg(jsonb_build_object("
DOCUMENTOS_NOVO = """                     -- Pelo resumo do codigo, o do `review_decision_log`: quem le sabe se e ele, e mais nada.
                     'aprovaram', (SELECT jsonb_agg(DISTINCT a.revisor_id) FROM platform.review_decision_log a
                                    WHERE a.case_id = v_caso.id AND a.decisao = 'aprovar'
                                      AND (a.instancia = 'recurso') = (v_caso.estado = 'recurso_aberto')
                                      AND NOT EXISTS (SELECT 1 FROM platform.kyc_check k
                                                       WHERE k.onboarding_id = c.id AND k.criado_at > a.em)
                                      AND NOT EXISTS (SELECT 1 FROM platform.review_decision_log d
                                                       WHERE d.case_id = a.case_id AND d.instancia = a.instancia
                                                         AND d.decisao <> 'aprovar' AND d.em > a.em)),
                     'decidiram', (SELECT jsonb_agg(DISTINCT p.revisor_id) FROM platform.review_decision_log p
                                    WHERE p.case_id = v_caso.id AND p.instancia = 'primeira' AND v_caso.estado = 'recurso_aberto'),
                     'documentos', (SELECT jsonb_agg(jsonb_build_object("""
AS_DE_ANTES = "'casos', 'retidos', 'paradas', 'anomalias', 'limitacoes', 'nomes', 'por-nascer'"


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
    _listas(f"{AS_DE_ANTES}, 'documentos'")
    _trocar(LER, DOCUMENTOS, DOCUMENTOS_NOVO)
    _trocar(COM_VISTA, LINHAS, LINHAS_NOVO)
    _trocar(COM_VISTA, TEXTO, TEXTO_NOVO)
    _trocar(ASSINATURAS, DESDE, DESDE_NOVO)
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
    _trocar(ASSINATURAS, DESDE_NOVO, DESDE)
    _trocar(COM_VISTA, TEXTO_NOVO, TEXTO)
    _trocar(COM_VISTA, LINHAS_NOVO, LINHAS)
    _trocar(LER, DOCUMENTOS_NOVO, DOCUMENTOS)
    # As que o lote ja passou ficam na cadeia de auditoria; as outras vao com a lista, como no `downgrade` da `0224`.
    op.execute("DELETE FROM platform.gestao_leituras WHERE lista = 'documentos'")
    _listas(AS_DE_ANTES)
