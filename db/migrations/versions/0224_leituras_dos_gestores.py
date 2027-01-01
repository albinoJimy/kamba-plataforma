"""A pagina dos gestores le os casos por um papel que nao decide (KAM-651).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que faltava

O que a KAMBA decide a mao le-se pela `breakglass_ler`, e so o `kamba_breakglass` a executa. Esse papel tambem decide: dar
a credencial dele a uma pagina dava-lhe as decisoes (docs/gestao.md, secao 2).

## O que muda

    gestao_leitura_abrir(pessoa, lista, sessao)   escreve quem vai ler o que, e devolve uma chave
    gestao_leitura_linhas(lista, chave)           devolve a lista, se a abertura ja foi confirmada

**Sao duas portas pela razao da `0207`**: numa so, um `ROLLBACK` apagava o registo e deixava a leitura feita. Uma pagina
com o codigo alterado continua a deixar rasto de cada lista que le. O que ela pode inventar e o nome da pessoa, porque o
papel e um so: quem prova a pessoa e a pagina (KAM-652).

A linha e um `breakglass.action` da cadeia de plataforma, como as leituras da consola, com a pessoa em `actor_id` e
`gestao/<lista>/<sessao>` em `entity_id`. O `payload_hash` e o resumo da chave. Uma chave serve a lista dela, as
vezes que forem, por um minuto (proposta): gasta-la pedia uma escrita, que um `ROLLBACK` desfazia.

**A lista do que se le e fechada aqui.** `mortos`, `lojas` e `loja` ficam na consola.
"""

from __future__ import annotations

from alembic import op

revision = "0224"
down_revision = "0223"
branch_labels = None
depends_on = None
# So acrescenta. O papel cria-o o `db/bootstrap.py`, que corre antes em cada instalacao.
fase = "expand"

ABRIR = "platform.gestao_leitura_abrir(text, text, text)"
LINHAS = "platform.gestao_leitura_linhas(text, uuid)"
POLITICA = "gestao_abertura"


def upgrade() -> None:
    op.execute(
        f"CREATE POLICY {POLITICA} ON platform.audit_log FOR SELECT TO kamba_migrator "
        "USING (tenant_id IS NULL AND action = 'breakglass.action' AND entity_id LIKE 'gestao/%' "
        "AND current_setting('app.leitura_gestao', true) = 'on')"
    )
    # So as linhas desta pagina: a cadeia de plataforma cresce com tudo o resto, e cada leitura procura a sua.
    op.execute(
        "CREATE INDEX audit_log_gestao_idx ON platform.audit_log (payload_hash) WHERE entity_id LIKE 'gestao/%'"
    )
    op.execute(
        """
        CREATE FUNCTION platform.gestao_leitura_abrir(p_pessoa text, p_lista text, p_sessao text) RETURNS uuid
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_chave uuid := gen_random_uuid();
        BEGIN
          IF p_pessoa IS NULL OR p_pessoa !~ '^[a-z][a-z0-9-]{1,31}$'
             OR p_sessao IS NULL OR p_sessao !~ '^[0-9a-f]{32}$'
             OR p_lista IS NULL
             OR p_lista NOT IN ('casos', 'retidos', 'paradas', 'anomalias', 'limitacoes', 'nomes', 'por-nascer') THEN
            RAISE EXCEPTION 'gestao_leitura_abrir: faltam a pessoa, a lista ou a sessao, ou tem outra forma (KAM-651)'
              USING ERRCODE = 'check_violation';
          END IF;
          -- A abertura por confirmar segura a cadeia de plataforma.
          PERFORM set_config('idle_in_transaction_session_timeout', '10s', true);
          PERFORM platform.breakglass_registar(
            'breakglass.action', p_pessoa, 'gestao/' || p_lista || '/' || p_sessao,
            sha256(convert_to(v_chave::text, 'UTF8')));
          RETURN v_chave;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {ABRIR} IS "
        "'Regista que uma pessoa da KAMBA vai ler uma lista na pagina dos gestores, e devolve a chave que a "
        "gestao_leitura_linhas pede, de que so fica o resumo (KAM-651). SECURITY DEFINER porque o kamba_gestao nao escreve "
        "em tabela nenhuma; so ele a executa.'"
    )
    op.execute(
        """
        CREATE FUNCTION platform.gestao_leitura_linhas(p_lista text, p_chave uuid) RETURNS jsonb
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_aberta boolean;
        BEGIN
          PERFORM set_config('app.leitura_gestao', 'on', true);
          -- `criado_at < now()`: a abertura e de outra transaccao, e se a vemos esta confirmada. O prazo mede-se pelo
          -- relogio: o `now()` nao anda dentro de uma transaccao, e uma aberta servia leituras sem fim.
          SELECT EXISTS (SELECT 1 FROM platform.audit_log a
                          WHERE a.tenant_id IS NULL AND a.action = 'breakglass.action'
                            AND a.criado_at < now() AND a.criado_at > clock_timestamp() - interval '1 minute'
                            AND a.entity_id LIKE 'gestao/%' AND split_part(a.entity_id, '/', 2) = p_lista
                            AND a.payload_hash = sha256(convert_to(p_chave::text, 'UTF8')))
            INTO v_aberta;
          PERFORM set_config('app.leitura_gestao', 'off', true);
          IF NOT v_aberta THEN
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
    for porta in (ABRIR, LINHAS):
        op.execute(f"REVOKE ALL ON FUNCTION {porta} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {porta} TO kamba_gestao")
    op.execute("GRANT USAGE ON SCHEMA platform TO kamba_gestao")


def downgrade() -> None:
    op.execute("REVOKE USAGE ON SCHEMA platform FROM kamba_gestao")
    op.execute(f"DROP FUNCTION {LINHAS}")
    op.execute(f"DROP FUNCTION {ABRIR}")
    op.execute("DROP INDEX platform.audit_log_gestao_idx")
    op.execute(f"DROP POLICY {POLITICA} ON platform.audit_log")
