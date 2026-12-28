"""Uma pessoa publica os textos dos contratos, com a chave dela (KAM-546).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que faltava

Os quatro textos vivem no repositorio, com a versao e o resumo no manifesto (`gov/contratos/versoes.json`), e nada os levava a
base. So la chegavam a mao, ou como uma frase de ensaio da semente.

## O que muda

```text
contract_proposal           o texto que a versao instalada traz: uma linha por tipo, escrita pelo lote
contratos_por_publicar      o que esta por publicar, e quantas lojas tem de aceitar outra vez
contrato_publicar           uma pessoa publica o que viu, pelo acesso de excepcao (0142)
contract_document           ganha `publicado_por` e `fundamento`
contratos_por_publicar      a politica com que a funcao do mesmo nome conta os aceites
contract_document_do_lote   o lote so publica texto de ensaio, e so enquanto nao vale outro
```

**Propor nao e publicar.** O lote le o texto da imagem, confere-o com o manifesto e deixa-o aqui. Quem o poe em vigor e uma
pessoa, e o que ela publica e a linha que viu: o resumo vai no pedido, e a funcao recusa se mudou.

**O lote deixa de poder publicar um texto a serio.** Tinha `INSERT` desde a `0040`; fica com ele so para a frase de ensaio das
sementes, que em producao nao conta.

**A base nao sabe em que ambiente esta.** Quem lho diz e o portao, que o le de um ficheiro do servidor so de root.

## O `downgrade`

Tira o que acrescentou, e com as duas colunas perde-se quem publicou cada versao. As versoes ficam.
"""

from __future__ import annotations

from alembic import op

revision = "0187"
down_revision = "0191"
branch_labels = None
depends_on = None
# So acrescenta. A versao anterior da aplicacao nao publica: so as sementes, e com texto de ensaio.
fase = "expand"

PROPOSTAS = "platform.contract_proposal"
DOCUMENTOS = "platform.contract_document"
ACEITES = "platform.contract_acceptance"
LISTA = "platform.contratos_por_publicar()"
PUBLICAR = "platform.contrato_publicar(text, text, timestamptz, text, text, text)"

#: A regra do `SQL_PUBLICADOS` (KAM-444): em producao, um texto destes e como se nao existisse. O mesmo, em cada funcao.
ENSAIO_NA_LISTA = "(p.versao LIKE '0.%' OR p.conteudo ILIKE '%a confirmar por parecer%')"
ENSAIO_A_PUBLICAR = "(v_proposta.versao LIKE '0.%' OR v_proposta.conteudo ILIKE '%a confirmar por parecer%')"
#: Ate quando se marca uma versao (*proposta*): uma data errada nao se desfaz, e so depois dela se publica outra.
PRAZO = "interval '90 days'"


def upgrade() -> None:
    _propostas()
    _quem_publicou()
    _o_lote()
    _lista()
    _publicar()


def _propostas() -> None:
    op.execute(
        f"""
        CREATE TABLE {PROPOSTAS} (
          tipo        text CONSTRAINT contract_proposal_pkey PRIMARY KEY
                      CONSTRAINT contract_proposal_tipo_ck CHECK (tipo IN ('dpa', 'privacidade', 'subprocessadores', 'tos')),
          versao      text NOT NULL
                      CONSTRAINT contract_proposal_versao_ck
                      CHECK (versao ~ '^(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)$'),
          sha256      bytea NOT NULL,
          conteudo    text NOT NULL,
          proposto_em timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT contract_proposal_sha256_ck CHECK (sha256 = pg_catalog.sha256(convert_to(conteudo, 'UTF8')))
        )
        """
    )
    op.execute(
        f"COMMENT ON TABLE {PROPOSTAS} IS "
        "'O texto de cada contrato que a versao instalada traz (KAM-546), conferido com o manifesto pelo lote. Propor nao e "
        "publicar: so a contrato_publicar o leva a contract_document.'"
    )
    op.execute(f"REVOKE ALL ON {PROPOSTAS} FROM PUBLIC")
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON {PROPOSTAS} TO kamba_batch")


def _quem_publicou() -> None:
    op.execute(f"ALTER TABLE {DOCUMENTOS} ADD COLUMN publicado_por text, ADD COLUMN fundamento text")
    op.execute(
        f"COMMENT ON COLUMN {DOCUMENTOS}.publicado_por IS "
        "'O codigo da pessoa que publicou esta versao (KAM-546). Nulo nas frases de ensaio das sementes.'"
    )
    op.execute(
        f"COMMENT ON COLUMN {DOCUMENTOS}.fundamento IS "
        "'A referencia do parecer com que se publicou, ou a razao num ambiente de ensaio (KAM-546).'"
    )


def _o_lote() -> None:
    # So a partir de agora: uma frase marcada para 2099 impedia que se publicasse um texto a serio antes disso.
    op.execute(
        f"""
        CREATE FUNCTION platform.contract_document_do_lote() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog, platform AS $func$
        BEGIN
          IF current_user = 'kamba_batch' AND (NEW.versao NOT LIKE '0.%' OR NEW.vigente_desde > now() OR EXISTS (
               SELECT 1 FROM {DOCUMENTOS} d
                WHERE d.tipo = NEW.tipo AND d.versao NOT LIKE '0.%' AND d.vigente_desde <= now())) THEN
            RAISE EXCEPTION 'o lote so publica texto de ensaio: um texto a serio publica-o uma pessoa' USING ERRCODE = '42501';
          END IF;
          RETURN NEW;
        END $func$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION platform.contract_document_do_lote() FROM PUBLIC")
    op.execute(
        f"CREATE TRIGGER contract_document_do_lote BEFORE INSERT ON {DOCUMENTOS} "
        "FOR EACH ROW EXECUTE FUNCTION platform.contract_document_do_lote()"
    )


def _lista() -> None:
    # O dono das funcoes e NOBYPASSRLS. A politica deixa-o contar os aceites de todos, e so com a variavel que esta funcao
    # liga e desliga, como a `documentos_por_decidir` (`0172`). A aplicacao pode ligar a variavel, e nao ganha nada.
    op.execute(
        f"CREATE POLICY contratos_por_publicar ON {ACEITES} FOR SELECT TO kamba_migrator "
        "USING (current_setting('app.leitura_contratos', true) = 'on')"
    )
    op.execute(
        f"""
        CREATE FUNCTION {LISTA} RETURNS jsonb
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_tudo jsonb;
        BEGIN
          PERFORM set_config('app.leitura_breakglass', 'on', true), set_config('app.leitura_contratos', 'on', true);
          WITH aceites AS (
            -- O aceite grava-se antes de haver loja: quem so tem registo nao esta na `tenants`, e tambem volta a aceitar.
            SELECT d.tipo, count(DISTINCT a.tenant_id) FILTER (WHERE t.estado <> 'encerrado') AS lojas,
                   count(DISTINCT a.tenant_id) FILTER (WHERE t.id IS NULL) AS registos
              FROM platform.contract_acceptance a
              JOIN {DOCUMENTOS} d ON d.document_id = a.document_id
              LEFT JOIN platform.tenants t ON t.id = a.tenant_id
             GROUP BY d.tipo)
          SELECT jsonb_agg(jsonb_build_object(
                   'tipo', q.tipo, 'versao', p.versao, 'sha256', encode(p.sha256, 'hex'), 'texto', p.conteudo,
                   'ensaio', coalesce({ENSAIO_NA_LISTA}, false), 'ultima', u.versao, 'ultima_desde', u.vigente_desde,
                   'lojas', coalesce(c.lojas, 0), 'registos', coalesce(c.registos, 0),
                   'problema', CASE WHEN p.tipo IS NULL THEN 'contrato_por_propor'
                                    WHEN m.versao IS NOT NULL THEN 'contrato_outro_texto'
                                    WHEN string_to_array(p.versao, '.')::numeric[] < string_to_array(u.versao, '.')::numeric[] THEN 'contrato_recua' END
                 ) ORDER BY q.tipo)
            INTO v_tudo
            FROM (VALUES ('dpa'), ('privacidade'), ('subprocessadores'), ('tos')) AS q (tipo)
            LEFT JOIN {PROPOSTAS} p ON p.tipo = q.tipo
            LEFT JOIN {DOCUMENTOS} m ON m.tipo = p.tipo AND m.versao = p.versao
            LEFT JOIN aceites c ON c.tipo = q.tipo
            LEFT JOIN LATERAL (SELECT d.versao, d.vigente_desde FROM {DOCUMENTOS} d WHERE d.tipo = q.tipo
                                ORDER BY string_to_array(d.versao, '.')::numeric[] DESC LIMIT 1) u ON true
           WHERE p.tipo IS NULL OR m.sha256 IS DISTINCT FROM p.sha256;
          PERFORM set_config('app.leitura_breakglass', 'off', true), set_config('app.leitura_contratos', 'off', true);
          RETURN coalesce(v_tudo, '[]'::jsonb);
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {LISTA} IS "
        "'O que a versao instalada traz e ainda nao se publicou (KAM-546), com o texto, a ultima publicada, e quantas lojas e "
        "registos ja aceitaram uma versao desse tipo. SECURITY DEFINER porque o kamba_breakglass nao le tabelas.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {LISTA} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {LISTA} TO kamba_breakglass")


def _publicar() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.contrato_publicar(p_tipo text, p_sha256 text, p_vigente_desde timestamptz,
                                                   p_fundamento text, p_operador text, p_ambiente text)
        RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_operador text := lower(btrim(p_operador));
          v_desde    timestamptz := coalesce(p_vigente_desde, now());
          v_proposta {PROPOSTAS};
          v_sha      bytea;
        BEGIN
          IF v_operador IS NULL OR v_operador !~ '^[a-z][a-z0-9-]{{1,31}}$' THEN
            RAISE EXCEPTION 'quem publica tem de ter identidade' USING ERRCODE = 'check_violation';
          ELSIF p_fundamento IS NULL OR length(btrim(p_fundamento)) NOT BETWEEN 5 AND 120 THEN
            RAISE EXCEPTION 'o fundamento leva 5 a 120 letras' USING ERRCODE = 'check_violation';
          ELSIF p_ambiente IS NULL OR p_ambiente NOT IN ('staging', 'prod') THEN
            RAISE EXCEPTION 'sem ambiente nao se sabe se um texto de ensaio serve' USING ERRCODE = 'check_violation';
          END IF;
          -- A linha do tipo e a fila: duas pessoas ao mesmo tempo passam uma de cada vez.
          SELECT * INTO v_proposta FROM {PROPOSTAS} p WHERE p.tipo = p_tipo FOR UPDATE;
          IF NOT FOUND THEN
            RETURN 'contrato_desconhecido';
          ELSIF encode(v_proposta.sha256, 'hex') IS DISTINCT FROM p_sha256 THEN
            RETURN 'contrato_mudou';
          END IF;
          SELECT d.sha256 INTO v_sha FROM {DOCUMENTOS} d WHERE d.tipo = p_tipo AND d.versao = v_proposta.versao;
          IF FOUND THEN
            RETURN CASE WHEN v_sha = v_proposta.sha256 THEN 'contrato_ja_publicado' ELSE 'contrato_outro_texto' END;
          ELSIF EXISTS (SELECT 1 FROM {DOCUMENTOS} d WHERE d.tipo = p_tipo
                           AND string_to_array(d.versao, '.')::numeric[] > string_to_array(v_proposta.versao, '.')::numeric[]) THEN
            RETURN 'contrato_recua';
          ELSIF p_ambiente = 'prod' AND {ENSAIO_A_PUBLICAR} THEN
            RETURN 'contrato_de_ensaio';
          ELSIF v_desde < now() THEN
            RETURN 'contrato_no_passado';
          ELSIF v_desde > now() + {PRAZO} THEN
            RETURN 'contrato_longe_demais';
          ELSIF EXISTS (SELECT 1 FROM {DOCUMENTOS} d WHERE d.tipo = p_tipo AND d.vigente_desde >= v_desde) THEN
            -- Uma versao mais velha, marcada para depois, voltava a ser a que vale.
            RETURN 'contrato_antes_do_anterior';
          END IF;
          INSERT INTO {DOCUMENTOS} (tipo, versao, sha256, conteudo, vigente_desde, publicado_por, fundamento)
          VALUES (p_tipo, v_proposta.versao, v_proposta.sha256, v_proposta.conteudo, v_desde, v_operador, btrim(p_fundamento));
          RETURN CASE WHEN v_desde > now() THEN 'contrato_marcado' ELSE 'contrato_publicado' END;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {PUBLICAR} IS "
        "'Uma pessoa da KAMBA publica o texto que viu (KAM-546): recusa outro texto na mesma versao, uma versao que recua, um "
        "texto de ensaio em producao e uma data no passado, sem gravar nada. SECURITY DEFINER porque o kamba_breakglass nao toca "
        "nas tabelas; so ele a executa.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {PUBLICAR} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {PUBLICAR} TO kamba_breakglass")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {PUBLICAR}")
    op.execute(f"DROP FUNCTION {LISTA}")
    op.execute(f"DROP POLICY contratos_por_publicar ON {ACEITES}")
    op.execute(f"DROP TRIGGER contract_document_do_lote ON {DOCUMENTOS}")
    op.execute("DROP FUNCTION platform.contract_document_do_lote()")
    op.execute(f"ALTER TABLE {DOCUMENTOS} DROP COLUMN fundamento, DROP COLUMN publicado_por")
    op.execute(f"DROP TABLE {PROPOSTAS}")
