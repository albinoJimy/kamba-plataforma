"""Cada decisao da pagina dos gestores entra por uma porta, e fica com a assinatura da pessoa (KAM-654).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que muda

    gestao_assinaturas             o que cada pessoa assinou, a assinatura e o que deu. So cresce
    gestao_decidir(...)            a unica porta do `kamba_gestao_porteiro`: chama a funcao da consola e guarda a assinatura
    gestao_com_vista(lista)        as linhas de uma lista, cada uma com o resumo do que se leu nela
    gestao_leitura_linhas(...)     passa a devolver esse resumo, em `vista`
    gestao_assinaturas_ler(desde)  para as conferir mais tarde; corre-a o papel de auditoria
    gestao_assinou                 politica da audit_log: a porta de cima ve as linhas `gestao/assinou/`, e so essas
    gestao_entradas                ganha o facto `assinou`, que o lote passa para a cadeia de auditoria

**Uma porta, e nao uma por decisao.** As funcoes da consola levam a decisao num argumento: quem execute a `retido_decidir`
para recusar tambem liberta, e a `revisao_saga_decidir` tambem desfaz uma loja. Aqui a lista e fechada, e o que nao esta
nela nao se alcanca. As regras continuam nas funcoes de sempre, que nao mudam.

**Os argumentos saem do texto assinado.** O `p_pedido` e o texto, tal e qual, e a porta recusa-o se o resumo dele nao for
o desafio que a chave assinou. Conferir a assinatura cabe a quem chama, porque a base nao sabe faze-lo.

**A `vista` e o que a pessoa leu.** Se a linha mudou entretanto, recusa-se. Ficam de fora as idades, que mudam sozinhas, e
nas mudancas da conta os totais das vendas: conta o que a consola compara (KAM-650), em todos os casos da mesma loja.
Parar as confirmacoes nao a olha: para-se a loja, e nao o caso que a mostrou.

**Um numero serve uma vez, mesmo quando a resposta e uma recusa.** Uma assinatura guardada para tentar outra vez decidia
mais tarde sem a pessoa saber.

## O `downgrade`

Recusa-se com assinaturas guardadas: sao a prova de quem decidiu.
"""

from __future__ import annotations

from alembic import op

revision = "0228"
down_revision = "0227"
branch_labels = None
depends_on = None
# So acrescenta. A pagina anterior ignora a `vista`. O papel cria-o o `db/bootstrap.py`, que corre antes em cada instalacao.
fase = "expand"

TABELA = "platform.gestao_assinaturas"
DECIDIR = "platform.gestao_decidir(text, text, bytea, bytea, bytea, bytea)"
COM_VISTA = "platform.gestao_com_vista(text)"
LER = "platform.gestao_assinaturas_ler(timestamptz)"
POLITICA = "gestao_assinou"
IMUTAVEL = "platform.gestao_assinaturas_imutavel()"

LINHAS = """
        CREATE OR REPLACE FUNCTION platform.gestao_leitura_linhas(p_lista text, p_chave uuid) RETURNS jsonb
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        BEGIN
          -- `aberta_at < now()`: a abertura e de outra transaccao, e se a vemos esta confirmada. O prazo mede-se pelo
          -- relogio: o `now()` nao anda dentro de uma transaccao, e uma aberta servia leituras sem fim.
          IF NOT EXISTS (SELECT 1 FROM platform.gestao_leituras g
                          WHERE g.chave_hash = sha256(convert_to(p_chave::text, 'UTF8')) AND g.lista = p_lista
                            AND g.aberta_at < now() AND g.aberta_at > clock_timestamp() - interval '1 minute') THEN
            RAISE EXCEPTION 'gestao_leitura_linhas: a leitura nao foi aberta, nao foi confirmada ou ja passou (KAM-651)'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
"""
COM_A_VISTA = "          RETURN platform.gestao_com_vista(p_lista);\n        END $func$\n"
SEM_A_VISTA = "          RETURN platform.breakglass_ler(p_lista, '');\n        END $func$\n"

REGISTAR = """
        CREATE OR REPLACE FUNCTION platform.gestao_entrada_registar(p_facto text, p_pessoa text, p_sessao text) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        BEGIN
"""
SO_O_PORTEIRO = """
          IF p_facto = 'assinou' THEN
            RAISE EXCEPTION 'gestao_entrada_registar: uma assinatura so se escreve com a decisao dela (KAM-654)'
              USING ERRCODE = 'check_violation';
          END IF;
"""
RESTO_DO_REGISTAR = """
          IF p_facto = 'falhou' AND p_pessoa IS NULL AND (SELECT count(*) FROM platform.gestao_entradas e
                                      WHERE e.pessoa IS NULL AND e.feita_at > now() - interval '1 minute') >= 20 THEN
            RETURN false;
          END IF;
          INSERT INTO platform.gestao_entradas (facto, pessoa, sessao) VALUES (p_facto, p_pessoa, p_sessao);
          RETURN true;
        END $func$
"""


def _factos(lista: str) -> None:
    op.execute("ALTER TABLE platform.gestao_entradas DROP CONSTRAINT gestao_entradas_facto_ck")
    op.execute(f"ALTER TABLE platform.gestao_entradas ADD CONSTRAINT gestao_entradas_facto_ck CHECK (facto IN ({lista}))")


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE {TABELA} (
          resumo        text CONSTRAINT gestao_assinaturas_pkey PRIMARY KEY
                        CONSTRAINT gestao_assinaturas_resumo_ck CHECK (resumo ~ '^[0-9a-f]{{32}}$'),
          numero        text NOT NULL CONSTRAINT gestao_assinaturas_numero_uq UNIQUE
                        CONSTRAINT gestao_assinaturas_numero_ck CHECK (numero ~ '^[A-Za-z0-9_-]{{20,100}}$'),
          pessoa        text NOT NULL CONSTRAINT gestao_assinaturas_pessoa_ck CHECK (pessoa ~ '^[a-z][a-z0-9-]{{1,31}}$'),
          credencial    text NOT NULL,
          chave_publica bytea NOT NULL,
          pedido        text NOT NULL CONSTRAINT gestao_assinaturas_pedido_ck CHECK (length(pedido) <= 4000),
          cliente       bytea NOT NULL,
          autenticador  bytea NOT NULL,
          assinatura    bytea NOT NULL,
          desfecho      text NOT NULL,
          feita_at      timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        f"COMMENT ON TABLE {TABELA} IS "
        "'O que cada pessoa da KAMBA assinou na pagina dos gestores, com a assinatura e o que deu (KAM-654). So cresce. Nenhum "
        "papel a alcanca: escreve-a a gestao_decidir, e le-a a gestao_assinaturas_ler.'"
    )
    op.execute(f"REVOKE ALL ON {TABELA} FROM PUBLIC")
    op.execute(f"CREATE INDEX gestao_assinaturas_feita_idx ON {TABELA} (feita_at)")
    op.execute(
        """
        CREATE FUNCTION platform.gestao_assinaturas_imutavel() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog, platform AS $func$
        BEGIN
          RAISE EXCEPTION 'platform.gestao_assinaturas so cresce: % recusado (KAM-654)', TG_OP
            USING ERRCODE = 'integrity_constraint_violation';
        END $func$
        """
    )
    op.execute(f"COMMENT ON FUNCTION {IMUTAVEL} IS 'Recusa UPDATE, DELETE e TRUNCATE na gestao_assinaturas (KAM-654).'")
    op.execute(f"REVOKE ALL ON FUNCTION {IMUTAVEL} FROM PUBLIC")
    op.execute(
        f"CREATE TRIGGER gestao_assinaturas_sem_update_nem_delete BEFORE UPDATE OR DELETE ON {TABELA} "
        f"FOR EACH ROW EXECUTE FUNCTION {IMUTAVEL}"
    )
    op.execute(
        f"CREATE TRIGGER gestao_assinaturas_sem_truncate BEFORE TRUNCATE ON {TABELA} "
        f"FOR EACH STATEMENT EXECUTE FUNCTION {IMUTAVEL}"
    )
    op.execute(
        """
        CREATE FUNCTION platform.gestao_com_vista(p_lista text) RETURNS jsonb
        LANGUAGE sql SET search_path = pg_catalog, platform AS $func$
          WITH linhas AS (
            SELECT l.linha, l.n, l.linha ->> 'especie' IN ('conta_por_confirmar', 'conta_confirmada') IS TRUE AS da_conta
              FROM jsonb_array_elements(platform.breakglass_ler(p_lista, '')) WITH ORDINALITY l(linha, n)
          ), textos AS (
            SELECT linha, n,
                   CASE WHEN da_conta THEN
                     string_agg(jsonb_build_array(linha ->> 'id', linha ->> 'especie', linha ->> 'versao',
                                                  linha #> '{conta,agora}', linha #> '{conta,nif}')::text, chr(31))
                       FILTER (WHERE da_conta)
                       OVER (PARTITION BY linha ->> 'loja' ORDER BY linha ->> 'id' ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING)
                   ELSE (linha - ARRAY['segundos', 'ultima', 'limitada_ha'])::text END AS texto
              FROM linhas
          )
          SELECT coalesce(jsonb_agg(linha || jsonb_build_object('vista', encode(sha256(convert_to(texto, 'UTF8')), 'hex')) ORDER BY n),
                          '[]'::jsonb) FROM textos
        $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {COM_VISTA} IS "
        "'Uma lista da breakglass_ler, com a `vista` de cada linha: o resumo do que se leu nela, sem as idades (KAM-654). So as "
        "portas da pagina dos gestores a chamam.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {COM_VISTA} FROM PUBLIC")
    op.execute(f"{LINHAS}{COM_A_VISTA}")
    op.execute(
        """
        CREATE FUNCTION platform.gestao_decidir(
          p_pedido text, p_credencial text, p_chave_publica bytea, p_cliente bytea, p_autenticador bytea, p_assinatura bytea)
        RETURNS text LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_p        jsonb := p_pedido::jsonb;
          v_cliente  jsonb := convert_from(p_cliente, 'UTF8')::jsonb;
          v_resposta text := v_p ->> 'resposta';
          v_lista    text := v_p ->> 'lista';
          v_pessoa   text := v_p ->> 'pessoa';
          v_motivo   text := v_p ->> 'motivo';
          v_caso     uuid := (v_p ->> 'caso')::uuid;
          v_linhas   jsonb;
          v_linha    jsonb;
          v_outra    jsonb;
          v_desfecho text;
          v_resumo       text;
        BEGIN
          IF (v_cliente ->> 'type', v_cliente ->> 'challenge') IS DISTINCT FROM (
               'webauthn.get', translate(rtrim(encode(sha256(convert_to(p_pedido, 'UTF8')), 'base64'), '='), '+/', '-_')) THEN
            RAISE EXCEPTION 'gestao_decidir: o que a chave assinou nao e este pedido' USING ERRCODE = 'check_violation';
          ELSIF v_resposta IS NULL OR (v_resposta, v_lista) NOT IN (
               ('soltar-numero', 'casos'), ('manter-numero', 'casos'), ('visto', 'casos'), ('suspender-loja', 'casos'),
               ('nao-suspender', 'casos'), ('recusar', 'retidos'), ('anomalia-vista', 'anomalias'),
               ('nao-limitar', 'limitacoes'), ('limitar', 'limitacoes'), ('aprovar-nome', 'nomes'), ('recusar-nome', 'nomes'),
               ('repetir-loja', 'por-nascer'), ('parar', 'casos'), ('parar', 'retidos'), ('parar', 'anomalias')) THEN
            RAISE EXCEPTION 'gestao_decidir: isto decide-se na consola' USING ERRCODE = 'insufficient_privilege';
          ELSIF (v_p -> 'verificado') IS DISTINCT FROM 'true'::jsonb AND v_resposta NOT IN ('suspender-loja', 'parar') THEN
            RAISE EXCEPTION 'gestao_decidir: falta dizer que se verificou' USING ERRCODE = 'check_violation';
          ELSIF EXISTS (SELECT 1 FROM platform.gestao_assinaturas a WHERE a.numero = v_p ->> 'numero') THEN
            RETURN 'assinatura_repetida';
          END IF;

          IF v_resposta = 'parar' THEN
            PERFORM set_config('app.tenant_id', (v_p ->> 'loja')::uuid::text, true);
            v_desfecho := platform.confirmacoes_suspender(NULL, v_motivo, v_pessoa);
          ELSE
            v_linhas := platform.gestao_com_vista(v_lista);
            SELECT l INTO v_linha FROM jsonb_array_elements(v_linhas) l WHERE (l ->> 'id')::uuid = v_caso;
            IF v_linha IS NULL THEN
              v_desfecho := 'caso_fora_da_lista';
            ELSIF (v_linha ->> 'vista', v_linha ->> 'loja', v_linha ->> 'valor_minor', v_linha ->> 'moeda')
                  IS DISTINCT FROM (v_p ->> 'vista', v_p ->> 'loja', v_p ->> 'valor_minor', v_p ->> 'moeda') THEN
              v_desfecho := 'caso_mudou';
            ELSE
              PERFORM set_config('app.tenant_id', v_linha ->> 'loja', true);
              CASE v_resposta
              WHEN 'recusar' THEN v_desfecho := platform.retido_decidir(v_caso, 'recusa', v_motivo, v_pessoa);
              WHEN 'anomalia-vista' THEN v_desfecho := platform.anomalia_marcar_vista(v_caso, v_motivo, v_pessoa);
              WHEN 'nao-limitar' THEN v_desfecho := platform.revisao_limitacao_decidir(v_caso, 'aprovar', v_motivo, v_pessoa);
              WHEN 'limitar' THEN v_desfecho := platform.revisao_limitacao_decidir(v_caso, 'rejeitar', v_motivo, v_pessoa);
              WHEN 'aprovar-nome' THEN v_desfecho := platform.revisao_nome_decidir(v_caso, 'aprovar', v_motivo, v_pessoa);
              WHEN 'recusar-nome' THEN v_desfecho := platform.revisao_nome_decidir(v_caso, 'rejeitar', v_motivo, v_pessoa);
              WHEN 'repetir-loja' THEN v_desfecho := platform.revisao_saga_decidir(v_caso, 'repetir', v_motivo, v_pessoa);
              WHEN 'nao-suspender' THEN
                -- As mudancas da conta da mesma loja leram-se juntas, e respondem-se juntas: ou todas, ou nenhuma.
                -- Trancam-se antes, pela mesma ordem: a consola tranca um caso e depois a cadeia da loja, e a meio do ciclo cruzavam-se.
                PERFORM 1 FROM platform.review_case r
                  WHERE r.id IN (SELECT (l ->> 'id')::uuid FROM jsonb_array_elements(v_linhas) l WHERE l ->> 'vista' = v_linha ->> 'vista')
                  ORDER BY r.id FOR UPDATE;
                BEGIN
                  FOR v_outra IN SELECT l FROM jsonb_array_elements(v_linhas) WITH ORDINALITY x(l, n)
                                  WHERE l ->> 'vista' = v_linha ->> 'vista' ORDER BY n
                  LOOP
                    v_desfecho := platform.revisao_caso_responder(
                      (v_outra ->> 'id')::uuid, 'nao_suspender', v_motivo, v_pessoa, v_outra ->> 'versao');
                    IF v_desfecho <> 'conta_aceite' THEN
                      RAISE EXCEPTION 'uma das mudancas nao se aceitou' USING ERRCODE = 'KA654';
                    END IF;
                  END LOOP;
                EXCEPTION WHEN SQLSTATE 'KA654' THEN
                  NULL; -- O que se fez no bloco desfez-se, e o `v_desfecho` diz porque.
                END;
              ELSE
                v_desfecho := platform.revisao_caso_responder(
                  v_caso, CASE v_resposta WHEN 'soltar-numero' THEN 'soltar' WHEN 'manter-numero' THEN 'manter'
                                          WHEN 'suspender-loja' THEN 'suspender' ELSE 'visto' END,
                  v_motivo, v_pessoa, v_linha ->> 'versao');
              END CASE;
            END IF;
          END IF;

          -- O resumo do que se guarda vai para a cadeia de auditoria: uma linha trocada ou apagada aqui ve-se la.
          v_resumo := left(encode(sha256(
            sha256(convert_to(p_pedido, 'UTF8')) || sha256(convert_to(p_credencial, 'UTF8')) || sha256(p_chave_publica)
            || sha256(p_cliente) || sha256(p_autenticador) || sha256(p_assinatura) || convert_to(v_desfecho, 'UTF8')), 'hex'), 32);
          INSERT INTO platform.gestao_assinaturas
            (resumo, numero, pessoa, credencial, chave_publica, pedido, cliente, autenticador, assinatura, desfecho)
          VALUES (v_resumo, v_p ->> 'numero', v_pessoa, p_credencial, p_chave_publica, p_pedido, p_cliente, p_autenticador, p_assinatura, v_desfecho);
          INSERT INTO platform.gestao_entradas (facto, pessoa, sessao) VALUES ('assinou', v_pessoa, v_resumo);
          RETURN v_desfecho;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {DECIDIR} IS "
        "'Uma decisao assinada da pagina dos gestores (KAM-654): chama a funcao da consola com o que o texto assinado diz, e "
        "guarda a assinatura na mesma transaccao. A lista do que se decide e fechada, e a assinatura confere-a quem chama. "
        "SECURITY DEFINER porque o kamba_gestao_porteiro nao executa as funcoes da consola; so ele a executa.'"
    )
    # O dono da porta que se segue nao ve as linhas de plataforma da cadeia (RLS forcada). Ve so estas.
    op.execute(
        f"CREATE POLICY {POLITICA} ON platform.audit_log FOR SELECT TO kamba_migrator "
        "USING (tenant_id IS NULL AND entity_id LIKE 'gestao/assinou/%')"
    )
    op.execute(
        """
        CREATE FUNCTION platform.gestao_assinaturas_ler(p_desde timestamptz) RETURNS jsonb
        LANGUAGE sql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
          -- Uma so leitura da cadeia, e so das linhas que a politica `gestao_assinou` deixa ver.
          WITH cadeia AS MATERIALIZED (
            SELECT right(l.entity_id, 32) AS resumo, l.actor_id AS pessoa, l.criado_at AS em
              FROM platform.audit_log l WHERE l.tenant_id IS NULL AND l.criado_at >= p_desde AND l.entity_id LIKE 'gestao/assinou/%'
          )
          SELECT jsonb_build_object(
            'assinaturas', (SELECT coalesce(jsonb_agg(jsonb_build_object(
                'resumo', a.resumo, 'pessoa', a.pessoa, 'credencial', a.credencial, 'pedido', a.pedido, 'desfecho', a.desfecho, 'numero', a.numero,
                'chave_publica', encode(a.chave_publica, 'hex'), 'cliente', encode(a.cliente, 'hex'),
                'autenticador', encode(a.autenticador, 'hex'), 'assinatura', encode(a.assinatura, 'hex'), 'feita_at', a.feita_at,
                'na_auditoria', CASE
                  WHEN (a.resumo, a.pessoa) IN (SELECT c.resumo, c.pessoa FROM cadeia c) THEN 'sim'
                  WHEN EXISTS (SELECT 1 FROM platform.gestao_entradas e
                                WHERE e.facto = 'assinou' AND e.sessao = a.resumo AND e.encadeada_at IS NULL) THEN 'a_caminho'
                  ELSE 'nao' END) ORDER BY a.feita_at), '[]'::jsonb)
              FROM platform.gestao_assinaturas a WHERE a.feita_at >= p_desde),
            -- As que a cadeia diz que houve, e que ja nao estao na tabela.
            'em_falta', (SELECT coalesce(jsonb_agg(jsonb_build_object('pessoa', c.pessoa, 'resumo', c.resumo, 'em', c.em)), '[]'::jsonb)
              FROM cadeia c WHERE NOT EXISTS (SELECT 1 FROM platform.gestao_assinaturas a WHERE a.resumo = c.resumo)))
        $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {LER} IS "
        "'As assinaturas desde um instante, e as que a cadeia de auditoria diz que houve e ja nao estao (KAM-654). Confere-as o "
        "db/assinaturas.py. SECURITY DEFINER porque nenhum papel le a tabela; so o kamba_audit a executa.'"
    )
    for porta, papel in ((DECIDIR, "kamba_gestao_porteiro"), (LER, "kamba_audit")):
        op.execute(f"REVOKE ALL ON FUNCTION {porta} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {porta} TO {papel}")
    op.execute("GRANT USAGE ON SCHEMA platform TO kamba_gestao_porteiro")
    _factos("'entrou', 'falhou', 'saiu', 'assinou'")
    op.execute(f"{REGISTAR}{SO_O_PORTEIRO}{RESTO_DO_REGISTAR}")


def downgrade() -> None:
    op.execute(
        """
        DO $recusa$ BEGIN
          IF EXISTS (SELECT 1 FROM platform.gestao_assinaturas) THEN
            RAISE EXCEPTION 'ha decisoes assinadas: descer apagava a prova delas (KAM-654)'
              USING ERRCODE = 'object_not_in_prerequisite_state';
          END IF;
        END $recusa$
        """
    )
    op.execute(f"{REGISTAR}{RESTO_DO_REGISTAR}")
    op.execute("DELETE FROM platform.gestao_entradas WHERE facto = 'assinou'")
    _factos("'entrou', 'falhou', 'saiu'")
    op.execute("REVOKE USAGE ON SCHEMA platform FROM kamba_gestao_porteiro")
    op.execute(f"DROP FUNCTION {LER}")
    op.execute(f"DROP POLICY {POLITICA} ON platform.audit_log")
    op.execute(f"DROP FUNCTION {DECIDIR}")
    op.execute(f"{LINHAS}{SEM_A_VISTA}")
    op.execute(f"DROP FUNCTION {COM_VISTA}")
    op.execute(f"DROP TABLE {TABELA}")
    op.execute(f"DROP FUNCTION {IMUTAVEL}")
