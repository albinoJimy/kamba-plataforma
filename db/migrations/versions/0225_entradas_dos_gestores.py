"""Quem entra, falha e sai da pagina dos gestores fica escrito (KAM-652).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que muda

    gestao_entradas                                  cada entrada, falha e saida, que so a funcao escreve
    gestao_entrada_registar(facto, pessoa, sessao)   escreve uma; corre-a a pagina
    gestao_leituras_encadear()                       passa tambem estas para a cadeia de auditoria

A pagina nao escreve na cadeia, pela razao da `0224`: podia prende-la, e a consola precisa dela.

**Uma falha escreve-se antes de haver pessoa.** Quem chega a pagina pode falhar sem fim, e por isso so se guardam vinte
falhas sem pessoa por minuto (proposta), e o lote passa-as para a cadeia numa linha por volta, com a contagem. Uma falha com
pessoa traz a assinatura dela, e escreve-se sempre.

## O `downgrade`

Leva as entradas que o lote ainda nao encadeou. As outras ficam na cadeia.
"""

from __future__ import annotations

from alembic import op

revision = "0225"
down_revision = "0224"
branch_labels = None
depends_on = None
# So acrescenta. A funcao que muda continua a servir o lote anterior.
fase = "expand"

TABELA = "platform.gestao_entradas"
REGISTAR = "platform.gestao_entrada_registar(text, text, text)"
ENCADEAR = "platform.gestao_leituras_encadear()"

INICIO = f"""
        CREATE OR REPLACE FUNCTION {ENCADEAR} RETURNS integer
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_linha record;
          v_n     integer := 0;
        BEGIN
"""
FIM = """
          -- A prova esta na cadeia. Aqui fica a hora exacta, por uns tempos (proposta).
          DELETE FROM platform.gestao_leituras WHERE encadeada_at < now() - interval '90 days';
          RETURN v_n;
        END $func$
"""
#: O corpo que a `0224` lhe deu, para o `downgrade`.
SO_AS_LEITURAS = """
          FOR v_linha IN
            SELECT g.chave_hash, g.pessoa, g.lista, g.sessao FROM platform.gestao_leituras g
             WHERE g.encadeada_at IS NULL ORDER BY g.aberta_at LIMIT 200 FOR UPDATE SKIP LOCKED
          LOOP
            PERFORM platform.breakglass_registar(
              'breakglass.action', v_linha.pessoa, 'gestao/' || v_linha.lista || '/' || v_linha.sessao, v_linha.chave_hash);
            UPDATE platform.gestao_leituras SET encadeada_at = now() WHERE chave_hash = v_linha.chave_hash;
            v_n := v_n + 1;
          END LOOP;
"""
AS_DUAS = """
          -- Juntas e por hora: quem le a cadeia ve a pessoa a entrar antes de a ver a ler.
          -- Poucas de cada vez: a cabeca da cadeia fica trancada ate a volta confirmar.
          FOR v_linha IN
            WITH leituras AS (
              UPDATE platform.gestao_leituras SET encadeada_at = now() WHERE chave_hash IN (
                SELECT g.chave_hash FROM platform.gestao_leituras g
                 WHERE g.encadeada_at IS NULL ORDER BY g.aberta_at LIMIT 200 FOR UPDATE SKIP LOCKED)
              RETURNING aberta_at AS quando, pessoa, lista || '/' || sessao AS que, chave_hash AS resumo
            ), todas AS (
              UPDATE platform.gestao_entradas SET encadeada_at = now() WHERE id IN (
                SELECT e.id FROM platform.gestao_entradas e
                 WHERE e.encadeada_at IS NULL ORDER BY e.id LIMIT 200 FOR UPDATE SKIP LOCKED)
              RETURNING id, feita_at, pessoa, facto, sessao,
                concat_ws('|', id, facto, pessoa, sessao, extract(epoch FROM feita_at)) AS texto
            ), entradas AS (
              SELECT feita_at AS quando, pessoa, concat_ws('/', facto, sessao) AS que, sha256(convert_to(texto, 'UTF8')) AS resumo
                FROM todas WHERE pessoa IS NOT NULL
              UNION ALL
              -- Os parenteses nao cabem no codigo de uma pessoa: ninguem se confunde com isto.
              SELECT max(feita_at), '(desconhecida)', 'falhou/' || count(*), sha256(convert_to(string_agg(texto, E'\\n' ORDER BY id), 'UTF8'))
                FROM todas WHERE pessoa IS NULL HAVING count(*) > 0
            )
            SELECT * FROM leituras UNION ALL SELECT * FROM entradas ORDER BY quando
          LOOP
            PERFORM platform.breakglass_registar('breakglass.action', v_linha.pessoa, 'gestao/' || v_linha.que, v_linha.resumo);
            v_n := v_n + 1;
          END LOOP;
          DELETE FROM platform.gestao_entradas WHERE encadeada_at < now() - interval '90 days';
"""


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE {TABELA} (
          id           bigint GENERATED ALWAYS AS IDENTITY CONSTRAINT gestao_entradas_pkey PRIMARY KEY,
          facto        text NOT NULL CONSTRAINT gestao_entradas_facto_ck CHECK (facto IN ('entrou', 'falhou', 'saiu')),
          pessoa       text CONSTRAINT gestao_entradas_pessoa_ck CHECK (pessoa ~ '^[a-z][a-z0-9-]{{1,31}}$'),
          sessao       text CONSTRAINT gestao_entradas_sessao_ck CHECK (sessao ~ '^[0-9a-f]{{32}}$'),
          feita_at     timestamptz NOT NULL DEFAULT now(),
          encadeada_at timestamptz,
          CONSTRAINT gestao_entradas_quem_ck CHECK (facto = 'falhou' OR (pessoa IS NOT NULL AND sessao IS NOT NULL))
        )
        """
    )
    op.execute(
        f"COMMENT ON TABLE {TABELA} IS "
        "'Cada entrada, falha e saida da pagina dos gestores (KAM-652). Nenhum papel a alcanca: escreve-a a funcao, e o lote "
        "passa cada linha para a cadeia de auditoria.'"
    )
    op.execute(f"REVOKE ALL ON {TABELA} FROM PUBLIC")
    op.execute(f"CREATE INDEX gestao_entradas_por_encadear_idx ON {TABELA} (id) WHERE encadeada_at IS NULL")
    op.execute(f"CREATE INDEX gestao_entradas_falhas_idx ON {TABELA} (feita_at) WHERE pessoa IS NULL")
    op.execute(
        """
        CREATE FUNCTION platform.gestao_entrada_registar(p_facto text, p_pessoa text, p_sessao text) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        BEGIN
          IF p_facto = 'falhou' AND p_pessoa IS NULL AND (SELECT count(*) FROM platform.gestao_entradas e
                                      WHERE e.pessoa IS NULL AND e.feita_at > now() - interval '1 minute') >= 20 THEN
            RETURN false;
          END IF;
          INSERT INTO platform.gestao_entradas (facto, pessoa, sessao) VALUES (p_facto, p_pessoa, p_sessao);
          RETURN true;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {REGISTAR} IS "
        "'Escreve que alguem entrou, falhou ou saiu da pagina dos gestores, e diz se escreveu: das falhas sem pessoa, so "
        "vinte por minuto (KAM-652). SECURITY DEFINER porque o kamba_gestao nao escreve em tabela nenhuma; so ele a executa.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {REGISTAR} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {REGISTAR} TO kamba_gestao")
    op.execute(INICIO + AS_DUAS + FIM)


def downgrade() -> None:
    op.execute(INICIO + SO_AS_LEITURAS + FIM)
    op.execute(f"DROP FUNCTION {REGISTAR}")
    op.execute(f"DROP TABLE {TABELA}")
