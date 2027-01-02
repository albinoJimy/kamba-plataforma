"""Cria os papeis de base de dados. E o unico passo que corre como admin.

    python db/bootstrap.py

Os papeis sao globais a instancia e tem de existir **antes** das migracoes: o
Alembic corre como `kamba_migrator`, e um papel nao se pode criar a si proprio.
Por isso isto nao e uma revisao do Alembic, e por isso o `downgrade base` nao os
remove — o criterio de aceitacao do KAM-003 mede objectos em `platform`, e um
papel nao vive em schema nenhum.

Idempotente: correr duas vezes deixa o mesmo estado. E **repoe**, a cada
execucao, o que alguem possa ter alterado a mao — dito por extenso, porque a
primeira versao deste ficheiro prometia isto e so fazia a primeira linha:

    atributos          `ALTER ROLE ... BYPASSRLS` num `kamba_app` e desfeito
    pertencas          `GRANT kamba_batch TO kamba_app` punha a aplicacao a um
                       `SET ROLE` de contornar a RLS; todas as pertencas dos
                       papeis, nos dois sentidos, sao revogadas, menos as do
                       `PERTENCAS`, que se repoem com as opcoes de la
    configuracao       `ALTER ROLE ... SET search_path` e apagado (`RESET ALL`)
    palavra-passe      e **sempre** redefinida para a do ambiente, e a saida
                       di-lo

**Os papeis sao globais a instancia.** Correr isto contra uma instancia que
outros servicos usam troca-lhes as palavras-passe. O trinco `*_gate8` protege
uma base, nao protege a instancia: o gate 8 so e seguro contra uma instancia
descartavel, e `gate_bd.py` recusa o modo `--bd-existente` sem as tres
palavras-passe dadas explicitamente.

A palavra-passe **nunca vai em claro para o servidor**: calcula-se o
verificador SCRAM-SHA-256 deste lado e envia-se esse. Com `log_statement=ddl`,
um `ALTER ROLE ... PASSWORD '<valor>'` ficava escrito no registo do servidor.

O que cada papel pode, e a razao:

    kamba_migrator  CREATE na base (para criar o schema `platform`) e CREATE no
                    schema `public` (so para a tabela `alembic_version`, que nao
                    pode viver em `platform`: o `downgrade base` apaga o schema,
                    e o Alembic precisa de escrever a versao **depois** disso).
    kamba_app       CONNECT nesta base, e mais nada aqui. O que pode ler e
                    escrever e concedido tabela a tabela pelas migracoes.
                    (O `PUBLIC` perde `TEMPORARY` e `CONNECT` nesta base; nas
                    bases `postgres` e `template1` este ficheiro nao toca.)
    kamba_batch     CONNECT e `BYPASSRLS`. Idem.
    kamba_resolver  CONNECT. Le so as colunas que a revisao 0002 lhe concede,
                    por uma politica propria; nao contorna a RLS.
    kamba_identity  CONNECT. O unico que le `contact_endpoints` e
                    `contact_deks` (revisao 0003); nao contorna a RLS — o
                    modulo de identidade trabalha um tenant de cada vez.
    kamba_pay_hooks CONNECT. O papel que atende os callbacks de pagamento
                    (revisao 0029): grava no `payment_callbacks_inbox`, que nao
                    tem `tenant_id`, e resolve o `webhook_token` por funcao.
                    Nao contorna a RLS e nao le cobrancas nem o ledger.
    kamba_pay       CONNECT. O consumidor do PAY (revisao 0051): consome o
                    `order.refund_requested` e abre a `refund_cases` pela
                    porta `abrir_caso_de_reembolso`, de que e o unico com
                    `EXECUTE`. Nao contorna a RLS.
    kamba_breakglass CONNECT. O portao do acesso de excepcao a um host
                    (revisao 0093, KAM-259): `USAGE` no `platform` e `EXECUTE`
                    na `breakglass_registar`, e nenhum privilegio de tabela.
                    Nao contorna a RLS. E o unico membro de
                    `pg_use_reserved_connections` (KAM-308): liga pelas
                    ligacoes que a base reserva, e que os servicos nao gastam.
    kamba_pay_encomendas CONNECT. O servico de pagamentos (revisao 0097,
                    KAM-288): cobra encomendas, le as colunas que cobrar pede,
                    escreve o ledger so pela `append_payment_event` e consome
                    o `order.created`. Nao escreve encomendas nem ve cobrancas
                    de assinatura. Nao contorna a RLS.

Nenhum e superutilizador, nenhum cria bases nem papeis.

E um decimo, **fora da plataforma** (KAM-247, decisao do fundador de
2026-11-23, opcao A1):

    kamba_litellm   o papel do proxy de LLM. Dono da base `kamba_litellm`, onde
                    o LiteLLM guarda as chaves virtuais e o gasto acumulado de
                    cada uma, e **sem CONNECT na base da plataforma**: nao esta
                    em `ligacao.PAPEIS`, nao recebe o `GRANT CONNECT` do ciclo
                    de baixo, e a base da plataforma ja revoga o CONNECT ao
                    PUBLIC. Na `kamba_litellm` o PUBLIC tambem o perde, e o
                    `kamba_litellm` e o unico que la entra. Dono porque as
                    migracoes do proprio LiteLLM correm no arranque dele e criam
                    as tabelas no `public` dessa base (medido no KAM-247).

So nasce quando o ambiente traz a `KAMBA_SECRET_DB_LITELLM_PASSWORD`: o proxy
corre em `staging` e `prod`, e o `dev` e os ensaios que nao o levantam nao
ganham uma base que ninguem usa. **A falta dela aqui nao e um erro, e por isso
diz-se na saida**: o compose recusa-se a arrancar o proxy sem a variavel
(`:?`), mas isso e o ambiente do contentor e nao o deste passo. Um `bootstrap`
corrido sem ela em `prod` sai com 0, e o proxy fica a falhar a autenticacao em
ciclo de reinicio. Em `staging` e `prod` corre-se com ela, antes do `litellm`
(`db/migrations/README.md`).

E o de quem copia a base (KAM-575), tambem so com a palavra-passe no ambiente:

    kamba_copia     comeca e acaba uma copia fisica, manda fechar um segmento
                    e le as definicoes do servidor. Nenhum privilegio de tabela.
                    Os dados saem pelos ficheiros, que ele nao alcanca por SQL.

E o da pagina dos gestores (KAM-651). **Existe sempre**, porque a revisao 0224 lhe da o
`EXECUTE`; so entra quando o ambiente traz a palavra-passe dele, e sem ela deixa de entrar:

    kamba_gestao    abre e le uma lista do que a KAMBA decide a mao, e nao decide
                    nada. Nenhum privilegio de tabela.

E o do processo que decide por ela (KAM-654, revisao 0229), nas mesmas condicoes:

    kamba_gestao_porteiro   executa a `gestao_decidir`, e mais nada.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import sys

import ligacao

#: Atributos de cada papel. Lista fechada: os nomes sao constantes deste
#: ficheiro, nunca entrada de fora, e e por isso que podem ser interpolados.
ATRIBUTOS = {
    "kamba_migrator": "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS",
    "kamba_app": "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS",
    "kamba_batch": "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION BYPASSRLS",
    "kamba_resolver": "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS",
    "kamba_identity": "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS",
    # O papel de auditoria (KAM-012). `NOBYPASSRLS` de proposito: quem audita
    # um tenant audita **esse** tenant, e a cadeia de plataforma le-se com o
    # `kamba_batch`. E o unico com `SELECT` em `audit_log` — o `kamba_app`
    # escreve e nao le.
    "kamba_audit": "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS",
    # O papel do checkpointer (KAM-026). `NOBYPASSRLS` como os outros, mas por
    # uma razao diferente: as tabelas do `lg` **nao tem** politica de RLS, pelo
    # que nao ha nada para contornar. O que o isola e nao ter `USAGE` no
    # `platform` — ver a nota da revisao `0020`.
    "kamba_agr": "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS",
    # O papel estreito dos *webhooks* de pagamento (KAM-053). Existe por uma
    # razao de ordem e nao de conveniencia: resolve `webhook_token -> account`
    # **antes de existir contexto de tenant**, porque no instante em que um
    # callback chega ainda nao se sabe de quem ele e (`docs/tecnica/04` §5.1).
    #
    # `NOBYPASSRLS`, e isso parece contradizer o paragrafo acima — nao
    # contradiz. Ele nao le dado de tenant nenhum: o que alcanca e o
    # `payment_callbacks_inbox`, que **nao tem** `tenant_id`, e a resolucao do
    # *token*, que passa pela `resolve_webhook_token` e nao pela tabela. Dar-lhe
    # `BYPASSRLS` era dar-lhe tudo o mais de que ele nao precisa.
    "kamba_pay_hooks": "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS",
    # O papel do consumidor do PAY (KAM-197, decisao (A) do fundador de
    # 2026-11-13). Existe para que a `refund_cases` tenha **um so dono**
    # imposto pela base: o COM corre como `kamba_app`, e um `EXECUTE` da porta
    # concedido ao `kamba_app` deixava o COM abrir casos. `NOBYPASSRLS`: o
    # consumo trabalha um tenant de cada vez, com o `app.tenant_id` do
    # envelope. O que pode e concedido pela revisao `0051`.
    "kamba_pay": "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS",
    # O papel do portao do acesso de excepcao a um host (KAM-259, decisao do
    # fundador de 2026-11-25, opcao A). Existe porque o `docs/tecnica/08` §3.3,
    # regra (5), tira o `kamba_batch` do acesso humano a producao: a credencial
    # que o portao le no host so pode escrever linhas de *break-glass*. O que
    # pode e concedido pela revisao `0093`.
    "kamba_breakglass": "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS",
    # O papel do servico de pagamentos (KAM-288, decisao 1A do fundador de
    # 2026-12-03). Existe para que o `services/pay` deixe de correr como
    # `kamba_app`, que escreve encomendas e cobrancas de assinatura; nao herda
    # do `kamba_pay` nem de ninguem. O que pode e concedido pela revisao `0097`.
    "kamba_pay_encomendas": "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS",
}


#: As unicas pertencas dos papeis: `(grupo, membro)`. O `kamba_breakglass` liga
#: pelas `reserved_connections` da base (KAM-308), para que o portao escreva as
#: suas linhas com as ligacoes dos servicos esgotadas. Vive aqui e nao numa
#: revisao: so quem tem o `ADMIN` do papel predefinido o concede, que e o
#: superutilizador, e as revisoes correm como `kamba_migrator` (medido no
#: PostgreSQL 18.6: «permission denied to grant role»); e o ciclo de cima
#: revogava, a cada execucao, uma pertenca que nao estivesse aqui. `INHERIT
#: TRUE` e o que a reserva confere; `SET FALSE` tira o `SET ROLE`, que o papel
#: nao precisa.
PERTENCAS = (("pg_use_reserved_connections", "kamba_breakglass"),)


#: O papel e a base do proxy de LLM (KAM-247). O mesmo nome nos dois, como a
#: `kamba_chatwoot` do `initdb`: a base e dele e de mais
#: ninguem.
PAPEL_DO_LITELLM = "kamba_litellm"
BASE_DO_LITELLM = "kamba_litellm"
#: `KAMBA_SECRET_` + o id do inventario (`db_litellm_password`), pela regra do
#: `ligacao.py`.
VARIAVEL_DO_PAPEL_DO_LITELLM = "KAMBA_SECRET_DB_LITELLM_PASSWORD"
ATRIBUTOS_DO_LITELLM = "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"

#: O papel de quem copia a base (KAM-575), e o que o pgBackRest chama. As funcoes sao as da base a que ele
#: se liga: noutra base do mesmo servidor o papel nao as tem.
PAPEL_DA_COPIA = "kamba_copia"
VARIAVEL_DO_PAPEL_DA_COPIA = "KAMBA_SECRET_DB_COPIA_PASSWORD"
ATRIBUTOS_DA_COPIA = "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"
GRUPO_DA_COPIA = "pg_read_all_settings"
FUNCOES_DA_COPIA = (
    "pg_backup_start(text, boolean)",
    "pg_backup_stop(boolean)",
    "pg_create_restore_point(text)",
    "pg_switch_wal()",
)

#: O papel da pagina dos gestores (KAM-651). Sem a palavra-passe fica `NOLOGIN`, com os privilegios na mesma.
PAPEL_DA_GESTAO = "kamba_gestao"
VARIAVEL_DO_PAPEL_DA_GESTAO = "KAMBA_SECRET_DB_GESTAO_PASSWORD"
#: O tecto de ligacoes (proposta) nao o muda o proprio papel: e o que limita quem tomar a pagina.
ATRIBUTOS_DA_GESTAO = "NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 4"
#: O do processo que confere a assinatura de cada decisao (KAM-654), com o mesmo tecto.
PAPEL_DO_PORTEIRO = "kamba_gestao_porteiro"
VARIAVEL_DO_PAPEL_DO_PORTEIRO = "KAMBA_SECRET_DB_GESTAO_PORTEIRO_PASSWORD"
#: Os dois, que o `_papeis_da_gestao` trata por igual.
PAPEIS_DA_GESTAO = {PAPEL_DA_GESTAO: VARIAVEL_DO_PAPEL_DA_GESTAO, PAPEL_DO_PORTEIRO: VARIAVEL_DO_PAPEL_DO_PORTEIRO}


def _executar_formatado(cursor, modelo: str, *argumentos: str) -> None:
    """Executa SQL de utilidade com identificadores e literais citados pelo servidor.

    `ALTER ROLE ... PASSWORD` e `GRANT ... ON DATABASE` nao aceitam parametros
    ligados. Em vez de citar a mao, pede-se ao servidor que construa a instrucao
    com `format()` (`%I` identificador, `%L` literal) e executa-se o resultado.
    A palavra-passe nunca passa por concatenacao de cadeias deste lado.
    """
    marcadores = ", ".join(["%s::text"] * len(argumentos))
    cursor.execute(f"SELECT format(%s, {marcadores})", (modelo, *argumentos))
    cursor.execute(cursor.fetchone()[0])


ITERACOES_SCRAM = 4096


def verificador_scram(senha: str, sal: bytes | None = None) -> str:
    """O verificador SCRAM-SHA-256 de uma palavra-passe (RFC 5802, formato do PostgreSQL).

    O servidor guarda isto e nao a palavra-passe; quando o `ALTER ROLE` recebe
    uma cadeia com esta forma, guarda-a tal como vem. Assim a palavra-passe em
    claro nunca sai deste processo.

    So ASCII: o SCRAM manda normalizar com SASLprep antes de derivar a chave, e
    implementa-lo a meias dava um verificador que nao bate com o que o cliente
    calcula no login. Uma palavra-passe nao-ASCII e recusada em vez de mal
    derivada.
    """
    if not senha.isascii():
        raise ligacao.ConfiguracaoEmFalta(
            "as palavras-passe dos papeis tem de ser ASCII (o verificador SCRAM "
            "exige SASLprep para o resto, que este ficheiro nao implementa)"
        )
    sal = os.urandom(16) if sal is None else sal
    chave = hashlib.pbkdf2_hmac("sha256", senha.encode("ascii"), sal, ITERACOES_SCRAM)
    chave_cliente = hmac.new(chave, b"Client Key", hashlib.sha256).digest()
    chave_guardada = hashlib.sha256(chave_cliente).digest()
    chave_servidor = hmac.new(chave, b"Server Key", hashlib.sha256).digest()
    b64 = lambda dados: base64.b64encode(dados).decode("ascii")  # noqa: E731
    return (
        f"SCRAM-SHA-256${ITERACOES_SCRAM}:{b64(sal)}"
        f"${b64(chave_guardada)}:{b64(chave_servidor)}"
    )


def _revogar_pertencas(cursor, feito: list[str]) -> None:
    """Nenhum dos papeis pertence a outro papel, nem tem membros, alem das
    `PERTENCAS` e a do papel da copia; e uma destas com outras opcoes (o `ADMIN`, o `SET`) sai
    tambem, para o `_repor_pertencas` a conceder de novo."""
    papeis = [*ATRIBUTOS, PAPEL_DO_LITELLM, PAPEL_DA_COPIA, *PAPEIS_DA_GESTAO]
    cursor.execute(
        "SELECT g.rolname, m.rolname, a.admin_option, a.inherit_option, a.set_option "
        "FROM pg_auth_members a "
        "JOIN pg_roles g ON g.oid = a.roleid JOIN pg_roles m ON m.oid = a.member "
        "WHERE g.rolname = ANY(%s) OR m.rolname = ANY(%s)",
        (papeis, papeis),
    )
    for grupo, membro, admin, herda, assume in cursor.fetchall():
        if (grupo, membro) in (*PERTENCAS, (GRUPO_DA_COPIA, PAPEL_DA_COPIA)) and (admin, herda, assume) == (False, True, False):
            continue
        _executar_formatado(cursor, "REVOKE %I FROM %I", grupo, membro)
        feito.append(f"pertenca revogada: {membro} deixou de pertencer a {grupo}")


def _repor_pertencas(cursor, feito: list[str]) -> None:
    for grupo, membro in PERTENCAS:
        _executar_formatado(
            cursor, "GRANT %I TO %I WITH INHERIT TRUE, SET FALSE", grupo, membro
        )
        feito.append(f"pertenca garantida: {membro} pertence a {grupo}")


def _papel_da_copia(cursor, base: str, senha: str, feito: list[str]) -> None:
    """O papel `kamba_copia` (KAM-575). O `_revogar_pertencas` deixa-lhe o grupo, se as opcoes forem estas."""
    papel = PAPEL_DA_COPIA
    cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (papel,))
    verbo = "CREATE" if cursor.fetchone() is None else "ALTER"
    cursor.execute(f"{verbo} ROLE {papel} {ATRIBUTOS_DA_COPIA}")
    cursor.execute(f"ALTER ROLE {papel} RESET ALL")
    _executar_formatado(cursor, "ALTER ROLE %I PASSWORD %L", papel, verificador_scram(senha))
    _executar_formatado(cursor, "GRANT CONNECT ON DATABASE %I TO %I", base, papel)
    for funcao in FUNCOES_DA_COPIA:
        cursor.execute(f"GRANT EXECUTE ON FUNCTION pg_catalog.{funcao} TO {papel}")
    _executar_formatado(cursor, "GRANT %I TO %I WITH INHERIT TRUE, SET FALSE", GRUPO_DA_COPIA, papel)
    feito.append(f"papel {papel}: garantido, com as funcoes da copia na base {base}")


def _papel_da_gestao(cursor, base: str, papel: str, senha: str, feito: list[str]) -> None:
    """Um dos `PAPEIS_DA_GESTAO` (KAM-651, KAM-654): existe sempre, e so entra com palavra-passe no ambiente."""
    cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (papel,))
    verbo = "CREATE" if cursor.fetchone() is None else "ALTER"
    cursor.execute(f"{verbo} ROLE {papel} {'LOGIN' if senha else 'NOLOGIN'} {ATRIBUTOS_DA_GESTAO}")
    cursor.execute(f"ALTER ROLE {papel} RESET ALL")
    if senha:
        _executar_formatado(cursor, "ALTER ROLE %I PASSWORD %L", papel, verificador_scram(senha))
        _executar_formatado(cursor, "GRANT CONNECT ON DATABASE %I TO %I", base, papel)
    else:
        cursor.execute(f"ALTER ROLE {papel} PASSWORD NULL")
        _executar_formatado(cursor, "REVOKE CONNECT ON DATABASE %I FROM %I", base, papel)
    feito.append(f"papel {papel}: garantido, " + (
        "e entra com a palavra-passe do ambiente" if senha
        else f"e nao entra ({PAPEIS_DA_GESTAO[papel]} nao definida: a pagina dos gestores fica desligada)"))


def _trincos_so_dos_servicos(cursor, feito: list[str]) -> None:
    """Os trincos de aplicacao (`pg_advisory_*`) deixam de ser de toda a gente (KAM-651).

    Parar as confirmacoes de uma loja espera por um, com uma chave que se adivinha. Com o `EXECUTE` no `PUBLIC`, a pagina
    dos gestores prendia-o e a consola ja nao parava a loja. Concede-se antes de revogar: os servicos estao a correr.
    """
    cursor.execute(
        "SELECT p.oid::regprocedure::text FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
        "WHERE n.nspname = 'pg_catalog' AND p.proname ~ '^pg_(try_)?advisory'")
    for (funcao,) in cursor.fetchall():
        cursor.execute(f"GRANT EXECUTE ON FUNCTION {funcao} TO {', '.join(ATRIBUTOS)}")
        cursor.execute(f"REVOKE EXECUTE ON FUNCTION {funcao} FROM PUBLIC")
    feito.append("trincos de aplicacao: so dos papeis dos servicos")


def _papel_e_base_do_litellm(cursor, senha: str, feito: list[str]) -> None:
    """O papel `kamba_litellm` e a base dele (KAM-247). Idempotente, como o resto.

    `CREATE DATABASE` nao corre numa transaccao: a ligacao do `aplicar` esta em
    `autocommit`. O dono e **reposto** a cada execucao, pela razao dos
    atributos: uma base passada a outro dono a mao deixava o proxy sem `CREATE`
    no `public` dela, e as migracoes dele falhavam no arranque seguinte.
    """
    papel, base = PAPEL_DO_LITELLM, BASE_DO_LITELLM
    cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (papel,))
    if cursor.fetchone() is None:
        cursor.execute(f"CREATE ROLE {papel} {ATRIBUTOS_DO_LITELLM}")
        feito.append(f"papel {papel} criado")
    else:
        cursor.execute(f"ALTER ROLE {papel} {ATRIBUTOS_DO_LITELLM}")
        feito.append(f"papel {papel} ja existia; atributos repostos")
    _executar_formatado(cursor, "ALTER ROLE %I RESET ALL", papel)
    _executar_formatado(
        cursor, "ALTER ROLE %I PASSWORD %L", papel, verificador_scram(senha)
    )
    feito.append(f"papel {papel}: palavra-passe redefinida para a do ambiente")

    cursor.execute("SELECT 1 FROM pg_database WHERE datname = %s", (base,))
    if cursor.fetchone() is None:
        _executar_formatado(cursor, "CREATE DATABASE %I OWNER %I", base, papel)
        feito.append(f"base {base} criada, com dono {papel}")
    else:
        _executar_formatado(cursor, "ALTER DATABASE %I OWNER TO %I", base, papel)
        feito.append(f"base {base} ja existia; dono reposto")
    # O PUBLIC tem CONNECT e TEMPORARY em cada base nova. Sem este REVOKE, os
    # papeis da plataforma entravam na base do proxy, e o dele nao precisa de
    # companhia. O dono conserva os seus privilegios: o REVOKE ao PUBLIC nao
    # lhos tira.
    #
    # **Escrito com outra ordem das palavras de proposito**: o `db/mutacoes.py`
    # muta o REVOKE da base da plataforma pelo texto, e exige que ele apareca
    # uma vez so neste ficheiro.
    _executar_formatado(
        cursor, "REVOKE CONNECT, TEMPORARY ON DATABASE %I FROM PUBLIC", base
    )
    _executar_formatado(cursor, "GRANT CONNECT ON DATABASE %I TO %I", base, papel)
    feito.append(f"privilegios da base {base}: CONNECT so ao {papel}")


def _litellm_fora_da_plataforma(cursor, base: str, feito: list[str]) -> None:
    """Tira ao `kamba_litellm` o que alguem lhe tenha dado na base da plataforma.

    O bootstrap nunca lho da, e a base da plataforma ja revoga o CONNECT ao
    PUBLIC; mas um `GRANT CONNECT ... TO kamba_litellm` feito a mao punha o
    proxy dentro da plataforma, e nenhuma execucao o desfazia. Repoe-se, como os
    atributos e as pertencas (achado da revisao adversarial do KAM-247).
    """
    _executar_formatado(
        cursor, "REVOKE ALL ON DATABASE %I FROM %I", base, PAPEL_DO_LITELLM
    )
    feito.append(f"papel {PAPEL_DO_LITELLM}: nada na base {base}")


def aplicar(ambiente=None) -> list[str]:
    """Cria ou repoe os papeis. Devolve o que fez, sem segredos."""
    feito: list[str] = []
    base = ligacao.alvo(ambiente).base
    senhas = {
        papel: ligacao.credenciais(identidade, ambiente)[1]
        for identidade, papel in ligacao.PAPEIS.items()
    }
    fonte = os.environ if ambiente is None else ambiente
    senha_do_litellm = fonte.get(VARIAVEL_DO_PAPEL_DO_LITELLM, "")
    senha_da_copia = fonte.get(VARIAVEL_DO_PAPEL_DA_COPIA, "")
    if base == BASE_DO_LITELLM:
        # A base da plataforma com o nome da do proxy dava ao papel do proxy o
        # dono da base da plataforma. Recusa-se antes de tocar em nada.
        raise ligacao.ConfiguracaoEmFalta(
            f"KAMBA_DB_NAME nao pode ser {BASE_DO_LITELLM}: e a base do proxy de LLM"
        )

    conexao = ligacao.ligar("admin", ambiente)
    conexao.autocommit = True
    try:
        cursor = conexao.cursor()
        for papel, atributos in ATRIBUTOS.items():
            cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (papel,))
            if cursor.fetchone() is None:
                cursor.execute(f"CREATE ROLE {papel} {atributos}")
                feito.append(f"papel {papel} criado")
            else:
                cursor.execute(f"ALTER ROLE {papel} {atributos}")
                feito.append(f"papel {papel} ja existia; atributos repostos")
            cursor.execute(f"ALTER ROLE {papel} RESET ALL")
            _executar_formatado(
                cursor,
                "ALTER ROLE %I PASSWORD %L",
                papel,
                verificador_scram(senhas[papel]),
            )
            feito.append(f"papel {papel}: palavra-passe redefinida para a do ambiente")
            _executar_formatado(cursor, "GRANT CONNECT ON DATABASE %I TO %I", base, papel)

        if senha_do_litellm:
            _papel_e_base_do_litellm(cursor, senha_do_litellm, feito)
        else:
            # Sem a variavel nao se cria nada, e nao se apaga nada: um papel e
            # uma base que ja existam ficam como estao, e a frase di-lo.
            feito.append(
                f"papel {PAPEL_DO_LITELLM}: {VARIAVEL_DO_PAPEL_DO_LITELLM} nao "
                "definida; o papel e a base do proxy de LLM nao foram criados nem "
                "repostos. Em staging e prod o proxy precisa dos dois: corra-se "
                "com ela antes de o arrancar"
            )
        cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (PAPEL_DO_LITELLM,))
        if cursor.fetchone() is not None:
            _litellm_fora_da_plataforma(cursor, base, feito)

        for papel, variavel in PAPEIS_DA_GESTAO.items():
            _papel_da_gestao(cursor, base, papel, fonte.get(variavel, ""), feito)
        _trincos_so_dos_servicos(cursor, feito)
        _revogar_pertencas(cursor, feito)
        _repor_pertencas(cursor, feito)
        if senha_da_copia:
            _papel_da_copia(cursor, base, senha_da_copia, feito)
        else:
            feito.append(
                f"papel {PAPEL_DA_COPIA}: {VARIAVEL_DO_PAPEL_DA_COPIA} nao definida; "
                "a base nao se copia. Em prod corra-se com ela"
            )

        # O `PUBLIC` tem, por omissao, `CONNECT` e `TEMPORARY` em cada base. Com
        # `TEMPORARY`, `CREATE TEMP TABLE` sob `kamba_app` sucede — e o criterio
        # de aceitacao diz que `CREATE TABLE` sob `kamba_app` falha, sem
        # excepcao para as temporarias.
        _executar_formatado(
            cursor, "REVOKE TEMPORARY, CONNECT ON DATABASE %I FROM PUBLIC", base
        )

        # Desde o PostgreSQL 15 o PUBLIC ja nao tem CREATE em `public`. Diz-se
        # na mesma: a propriedade «kamba_app nao cria tabelas» nao pode depender
        # de uma omissao da versao.
        cursor.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        _executar_formatado(
            cursor, "GRANT CREATE ON DATABASE %I TO %I", base, "kamba_migrator"
        )
        cursor.execute("GRANT USAGE, CREATE ON SCHEMA public TO kamba_migrator")
        feito.append(f"privilegios de base concedidos em {base}")

        # O `vector` (pgvector 0.8.7) **nao e *trusted***: medido no
        # `pg_available_extension_versions` da imagem do *gate*, `trusted = f`.
        # O `kamba_migrator` nao o consegue criar, e a revisao do indice (KAM-061)
        # precisa dele para o `halfvec`. Em desenvolvimento quem o cria e o
        # `infra/compose/postgres/initdb/01-bases-e-extensoes.sql`, como
        # administrador; aqui e este passo, pela mesma razao e com a mesma guarda.
        # A revisao repete o `CREATE EXTENSION IF NOT EXISTS`, que com a extensao
        # ja criada nao pede privilegio nenhum.
        cursor.execute("CREATE EXTENSION IF NOT EXISTS vector")
        feito.append(f"extensao vector garantida em {base}")
    finally:
        conexao.close()
    return feito


def main() -> int:
    try:
        for linha in aplicar():
            print(f"bootstrap: {linha}")
    except ligacao.ConfiguracaoEmFalta as erro:
        print(f"bootstrap: {erro}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
