"""A pagina dos gestores le os casos por um papel que nao decide (KAM-651).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que faltava

O que a KAMBA decide a mao le-se pela `breakglass_ler`, e so o `kamba_breakglass` a executa. Esse papel tambem decide: dar
a credencial dele a uma pagina dava-lhe as decisoes (docs/gestao.md, secao 2).

## O que muda

    gestao_leituras                               o registo de cada abertura, que so as funcoes escrevem
    gestao_leitura_abrir(pessoa, lista, sessao)   regista quem vai ler o que, e devolve uma chave
    gestao_leitura_linhas(lista, chave)           devolve a lista, se a abertura ja foi confirmada
    gestao_leituras_encadear()                    passa as aberturas para a cadeia de auditoria; corre-a o lote

**Sao duas portas pela razao da `0207`**: numa so, um `ROLLBACK` apagava o registo e deixava a leitura feita. Uma pagina
com o codigo alterado continua a deixar rasto de cada lista que le. O que ela pode inventar e o nome da pessoa, porque o
papel e um so: quem prova a pessoa e a pagina (KAM-652).

**A pagina nao escreve na cadeia de auditoria.** Quem la escreve tranca a cabeca dela ate confirmar, e a consola escreve na
mesma: uma pagina tomada por alguem deixava uma transaccao aberta, e a consola ficava muda. A abertura fica na tabela, e o
lote encadeia-a em cerca de um minuto, como `breakglass.action`, com a pessoa em `actor_id`, `gestao/<lista>/<sessao>` em
`entity_id` e o resumo da chave em `payload_hash`. **Com uma abertura por encadear ha mais de quinze minutos nao ha leituras
novas** (proposta): sem auditoria a pagina fecha, em vez de ler sem ninguem saber.

Uma chave serve a lista dela, as vezes que forem, por um minuto (proposta): gasta-la pedia uma escrita, que um `ROLLBACK`
desfazia.

**A lista do que se le e fechada aqui.** `mortos`, `lojas` e `loja` ficam na consola.

## O `downgrade`

Leva as aberturas que o lote ainda nao encadeou. As outras ficam na cadeia.
"""

from __future__ import annotations

from alembic import op

revision = "0224"
down_revision = "0223"
branch_labels = None
depends_on = None
# So acrescenta. O papel cria-o o `db/bootstrap.py`, que corre antes em cada instalacao.
fase = "expand"

TABELA = "platform.gestao_leituras"
ABRIR = "platform.gestao_leitura_abrir(text, text, text)"
LINHAS = "platform.gestao_leitura_linhas(text, uuid)"
ENCADEAR = "platform.gestao_leituras_encadear()"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE {TABELA} (
          chave_hash   bytea CONSTRAINT gestao_leituras_pkey PRIMARY KEY,
          pessoa       text NOT NULL CONSTRAINT gestao_leituras_pessoa_ck CHECK (pessoa ~ '^[a-z][a-z0-9-]{{1,31}}$'),
          lista        text NOT NULL CONSTRAINT gestao_leituras_lista_ck
                       CHECK (lista IN ('casos', 'retidos', 'paradas', 'anomalias', 'limitacoes', 'nomes', 'por-nascer')),
          sessao       text NOT NULL CONSTRAINT gestao_leituras_sessao_ck CHECK (sessao ~ '^[0-9a-f]{{32}}$'),
          aberta_at    timestamptz NOT NULL DEFAULT now(),
          encadeada_at timestamptz
        )
        """
    )
    op.execute(
        f"COMMENT ON TABLE {TABELA} IS "
        "'Cada lista que a pagina dos gestores abriu para ler (KAM-651). Nenhum papel a alcanca: escrevem-na as funcoes, e o "
        "lote passa cada linha para a cadeia de auditoria.'"
    )
    op.execute(f"REVOKE ALL ON {TABELA} FROM PUBLIC")
    op.execute(f"CREATE INDEX gestao_leituras_por_encadear_idx ON {TABELA} (aberta_at) WHERE encadeada_at IS NULL")
    op.execute(
        """
        CREATE FUNCTION platform.gestao_leitura_abrir(p_pessoa text, p_lista text, p_sessao text) RETURNS uuid
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_chave uuid := gen_random_uuid();
        BEGIN
          IF EXISTS (SELECT 1 FROM platform.gestao_leituras g
                      WHERE g.encadeada_at IS NULL AND g.aberta_at < now() - interval '15 minutes') THEN
            RAISE EXCEPTION 'gestao_leitura_abrir: ha leituras por passar para a auditoria, e sem ela nao se le (KAM-651)'
              USING ERRCODE = 'object_not_in_prerequisite_state';
          END IF;
          INSERT INTO platform.gestao_leituras (chave_hash, pessoa, lista, sessao)
          VALUES (sha256(convert_to(v_chave::text, 'UTF8')), p_pessoa, p_lista, p_sessao);
          RETURN v_chave;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {ABRIR} IS "
        "'Regista que uma pessoa da KAMBA vai ler uma lista na pagina dos gestores, e devolve a chave que a "
        "gestao_leitura_linhas pede, de que so fica o resumo (KAM-651). Nao toca na cadeia de auditoria, para nao a poder "
        "prender. SECURITY DEFINER porque o kamba_gestao nao escreve em tabela nenhuma; so ele a executa.'"
    )
    op.execute(
        """
        CREATE FUNCTION platform.gestao_leitura_linhas(p_lista text, p_chave uuid) RETURNS jsonb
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
          RETURN platform.breakglass_ler(p_lista, '');
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {LINHAS} IS "
        "'Uma das listas da breakglass_ler, para quem abriu a leitura ha menos de um minuto noutra transaccao ja confirmada "
        "(KAM-651). SECURITY DEFINER porque o kamba_gestao nao le tabela nenhuma; so ele a executa.'"
    )
    op.execute(
        """
        CREATE FUNCTION platform.gestao_leituras_encadear() RETURNS integer
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_linha record;
          v_n     integer := 0;
        BEGIN
          -- Poucas de cada vez: a cabeca da cadeia fica trancada ate a volta confirmar.
          FOR v_linha IN
            SELECT g.chave_hash, g.pessoa, g.lista, g.sessao FROM platform.gestao_leituras g
             WHERE g.encadeada_at IS NULL ORDER BY g.aberta_at LIMIT 200 FOR UPDATE SKIP LOCKED
          LOOP
            PERFORM platform.breakglass_registar(
              'breakglass.action', v_linha.pessoa, 'gestao/' || v_linha.lista || '/' || v_linha.sessao, v_linha.chave_hash);
            UPDATE platform.gestao_leituras SET encadeada_at = now() WHERE chave_hash = v_linha.chave_hash;
            v_n := v_n + 1;
          END LOOP;
          -- A prova esta na cadeia. Aqui fica a hora exacta, por uns tempos (proposta).
          DELETE FROM platform.gestao_leituras WHERE encadeada_at < now() - interval '90 days';
          RETURN v_n;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {ENCADEAR} IS "
        "'Passa as leituras da pagina dos gestores para a cadeia de auditoria da plataforma, e devolve quantas (KAM-651). "
        "SECURITY DEFINER porque o lote nao alcanca a tabela nem escreve linhas da consola; so ele a executa.'"
    )
    for porta, papel in ((ABRIR, "kamba_gestao"), (LINHAS, "kamba_gestao"), (ENCADEAR, "kamba_batch")):
        op.execute(f"REVOKE ALL ON FUNCTION {porta} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {porta} TO {papel}")
    op.execute("GRANT USAGE ON SCHEMA platform TO kamba_gestao")


def downgrade() -> None:
    op.execute("REVOKE USAGE ON SCHEMA platform FROM kamba_gestao")
    op.execute(f"DROP FUNCTION {ENCADEAR}")
    op.execute(f"DROP FUNCTION {LINHAS}")
    op.execute(f"DROP FUNCTION {ABRIR}")
    op.execute(f"DROP TABLE {TABELA}")
