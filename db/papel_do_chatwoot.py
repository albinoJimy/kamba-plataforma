"""O papel e a base do Chatwoot em `staging` (KAM-273) e em `prod` (KAM-293). Corre como admin.

    python db/papel_do_chatwoot.py

Os dois compose (`staging` e `prod`) dao ao Chatwoot um `CHATWOOT_DB_USER` proprio, e
nada o criava: o `initdb` cria a base `kamba_chatwoot` vazia e mais nada, e o
`db:chatwoot_prepare` nao entrava. O que este passo garante:

    o papel     LOGIN e mais nada: sem atributos, pertencas, configuracao, prazo
                nem privilegio em outra base, e com a palavra-passe do ambiente
    a base      dele, e so ele la tem privilegios
    extensoes   as quatro que o esquema do Chatwoot pede. `vector` e
                `pg_stat_statements` nao sao *trusted*, e o papel nao as cria;
                com elas ja criadas, o `enable_extension` dele nao pede privilegio

**Quem o chama:** em `staging`, o `db/preparar_staging.py`; em `prod`, o
`db/preparar_prod.py`, que o *deploy* corre antes do `up` (decisao do fundador de
2026-12-03, D1-A do KAM-293).

**Recusa o que nao e do Chatwoot**, antes de escrever: os dois nomes tem de o dizer
(`chatwoot`), e uma base que ja exista tem de ser do admin ou do papel, sem
objectos de mais ninguem — um `ALTER DATABASE OWNER` nao passa as tabelas, e o
`db:chatwoot_prepare` falhava a meio.

Idempotente, e a segunda vez nao escreve nada: a palavra-passe so se redefine se o
verificador guardado nao for o dela. Em claro nunca sai deste processo
(`bootstrap.verificador_scram`).
"""

from __future__ import annotations

import base64
import os
import re
import sys

import bootstrap
import ligacao

#: As tres do compose, pela ordem em que o `_ler` as devolve.
VAR_PAPEL, VAR_ENTRADA, VAR_BASE = ("CHATWOOT_DB_USER", "CHATWOOT_DB_PASSWORD", "CHATWOOT_DB")
BASE_POR_OMISSAO = "kamba_chatwoot"

ATRIBUTOS = "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS CONNECTION LIMIT -1"

#: As do `db/schema.rb` do Chatwoot v4.18.0, menos a `plpgsql`, que ja la esta.
EXTENSOES = ("pg_stat_statements", "pg_trgm", "pgcrypto", "vector")

_NOME = re.compile(r"(?=.*chatwoot)[a-z][a-z0-9_]{0,62}")
_VERIFICADOR = re.compile(r"SCRAM-SHA-256\$(?P<voltas>\d+):(?P<sal>[A-Za-z0-9+/=]+)\$.*")


class Recusa(RuntimeError):
    """O ambiente pede uma coisa que este passo nao faz. Nunca leva um valor."""


def _ler(ambiente) -> tuple[str, str, str]:
    papel = ambiente.get(VAR_PAPEL, "")
    senha = ambiente.get(VAR_ENTRADA, "")
    base = ambiente.get(VAR_BASE, "") or BASE_POR_OMISSAO
    for nome, valor in ((VAR_PAPEL, papel), (VAR_ENTRADA, senha)):
        if not valor:
            raise Recusa(f"a variavel de ambiente {nome} nao esta definida (ou esta vazia)")
    for nome, valor in ((VAR_PAPEL, papel), (VAR_BASE, base)):
        # Este passo tira atributos ao papel e da-lhe uma base. Feito ao admin,
        # tirava-lhe o superutilizador; feito a outra base, dava-a ao painel.
        if not _NOME.fullmatch(valor):
            raise Recusa(f"{nome} nao diz que e do Chatwoot (letras, algarismos e `_`, com `chatwoot`)")
    if papel in {ambiente.get("POSTGRES_USER", ""), *ligacao.PAPEIS.values()}:
        raise Recusa(f"{VAR_PAPEL} e um papel que nao e do Chatwoot")
    if base in {ligacao.alvo(ambiente).base, ambiente.get("POSTGRES_DB", "")}:
        raise Recusa(f"{VAR_BASE} e uma base que nao e do Chatwoot")
    return papel, senha, base


def _e_a_mesma(guardado: str | None, senha: str) -> bool:
    achado = _VERIFICADOR.fullmatch(guardado or "")
    if achado is None or int(achado["voltas"]) != bootstrap.ITERACOES_SCRAM:
        return False
    return bootstrap.verificador_scram(senha, base64.b64decode(achado["sal"])) == guardado


def _linhas(cursor, sql: str, *parametros) -> list:
    cursor.execute(sql, parametros)
    return list(cursor.fetchall())


def _fazer(cursor, feito: list[str], frase: str, modelo: str, *argumentos: str) -> None:
    bootstrap._executar_formatado(cursor, modelo, *argumentos)
    feito.append(frase)


def _base_e_de(cursor, base: str) -> str | None:
    dono = _linhas(cursor, "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = %s", base)
    return dono[0][0] if dono else None


def _recusar_base_alheia(cursor, papel: str, base: str, admin: str) -> None:
    dono = _base_e_de(cursor, base)
    if dono not in (None, papel, admin):
        raise Recusa(f"{VAR_BASE} ja existe e e de outro papel")


def _recusar_objectos_alheios(cursor, papel: str) -> None:
    alheios = _linhas(
        cursor,
        "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname NOT LIKE 'pg\\_%%' AND n.nspname <> 'information_schema' "
        "AND pg_get_userbyid(c.relowner) <> %s "
        "AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = c.oid AND d.deptype = 'e')",
        papel,
    )[0][0]
    if alheios:
        raise Recusa(f"{VAR_BASE} ja tem objectos de outro dono: o Chatwoot nao os consegue migrar")


def _papel(cursor, papel: str, senha: str, base: str, feito: list[str]) -> None:
    linha = _linhas(
        cursor,
        "SELECT rolpassword, rolcanlogin AND rolconnlimit = -1 AND NOT (rolsuper OR rolcreatedb "
        "OR rolcreaterole OR rolreplication OR rolbypassrls), "
        "rolvaliduntil IS NOT NULL AND rolvaliduntil <> 'infinity' FROM pg_authid WHERE rolname = %s",
        papel,
    )
    if not linha:
        _fazer(cursor, feito, "papel criado", f"CREATE ROLE %I {ATRIBUTOS}", papel)
        linha = [(None, True, False)]
    verificador, como_deve, com_prazo = linha[0]
    if not como_deve:
        _fazer(cursor, feito, "atributos do papel repostos", f"ALTER ROLE %I {ATRIBUTOS}", papel)
    if com_prazo:
        _fazer(cursor, feito, "prazo do papel tirado", "ALTER ROLE %I VALID UNTIL 'infinity'", papel)
    if not _e_a_mesma(verificador, senha):
        _fazer(
            cursor, feito, "palavra-passe do papel posta a do ambiente",
            "ALTER ROLE %I PASSWORD %L", papel, bootstrap.verificador_scram(senha),
        )
    for onde, in _linhas(
        cursor,
        "SELECT coalesce(d.datname, '') FROM pg_db_role_setting s "
        "LEFT JOIN pg_database d ON d.oid = s.setdatabase "
        "WHERE s.setrole = (SELECT oid FROM pg_roles WHERE rolname = %s)",
        papel,
    ):
        if onde:
            _fazer(cursor, feito, "configuracao do papel apagada",
                   "ALTER ROLE %I IN DATABASE %I RESET ALL", papel, onde)
        else:
            _fazer(cursor, feito, "configuracao do papel apagada", "ALTER ROLE %I RESET ALL", papel)
    for grupo, membro in _linhas(
        cursor,
        "SELECT g.rolname, m.rolname FROM pg_auth_members a JOIN pg_roles g ON g.oid = a.roleid "
        "JOIN pg_roles m ON m.oid = a.member WHERE g.rolname = %s OR m.rolname = %s",
        papel, papel,
    ):
        _fazer(cursor, feito, "pertenca revogada", "REVOKE %I FROM %I", grupo, membro)
    # Nas outras bases, nada: um CONNECT dado a mao punha o painel na plataforma.
    for outra, in _linhas(
        cursor,
        "SELECT DISTINCT d.datname FROM pg_database d, aclexplode(d.datacl) a "
        "WHERE d.datname <> %s AND a.grantee = (SELECT oid FROM pg_roles WHERE rolname = %s)",
        base, papel,
    ):
        _fazer(cursor, feito, "privilegio noutra base revogado",
               "REVOKE ALL ON DATABASE %I FROM %I", outra, papel)


def _base(cursor, papel: str, base: str, feito: list[str]) -> None:
    dono = _base_e_de(cursor, base)
    if dono is None:
        _fazer(cursor, feito, "base criada", "CREATE DATABASE %I OWNER %I", base, papel)
    elif dono != papel:
        _fazer(cursor, feito, "base passada ao papel", "ALTER DATABASE %I OWNER TO %I", base, papel)
    for quem, in _linhas(
        cursor,
        "SELECT DISTINCT CASE WHEN a.grantee = 0 THEN '' ELSE pg_get_userbyid(a.grantee) END "
        "FROM pg_database d, aclexplode(coalesce(d.datacl, acldefault('d', d.datdba))) a "
        "WHERE d.datname = %s AND a.grantee <> d.datdba",
        base,
    ):
        if quem:
            _fazer(cursor, feito, "base fechada a outro papel", "REVOKE ALL ON DATABASE %I FROM %I", base, quem)
        else:
            _fazer(cursor, feito, "base fechada ao PUBLIC", "REVOKE ALL ON DATABASE %I FROM PUBLIC", base)


def _extensoes(cursor, feito: list[str]) -> None:
    ja = {nome for (nome,) in _linhas(cursor, "SELECT extname FROM pg_extension")}
    for nome in EXTENSOES:
        if nome not in ja:
            cursor.execute(f"CREATE EXTENSION {nome}")
            feito.append(f"extensao {nome} criada")


def aplicar(ambiente=None) -> list[str]:
    """Garante o papel, a base e as extensoes. Devolve o que escreveu: vazio se nada."""
    ambiente = dict(os.environ if ambiente is None else ambiente)
    papel, senha, base = _ler(ambiente)
    feito: list[str] = []

    def com(onde: str, *accoes) -> None:
        conexao = ligacao.ligar("admin", {**ambiente, "KAMBA_DB_NAME": onde})
        # `CREATE DATABASE` nao corre numa transaccao.
        conexao.autocommit = True
        try:
            for accao in accoes:
                accao(conexao.cursor())
        finally:
            conexao.close()

    plataforma = ligacao.alvo(ambiente).base
    existe: list[bool] = []
    # As recusas primeiro, e todas: nada fica escrito a meio de uma.
    com(
        plataforma,
        lambda c: _recusar_base_alheia(c, papel, base, ambiente["POSTGRES_USER"]),
        lambda c: existe.append(_base_e_de(c, base) is not None),
    )
    if existe[0]:
        com(base, lambda c: _recusar_objectos_alheios(c, papel))
    com(
        plataforma,
        lambda c: _papel(c, papel, senha, base, feito),
        lambda c: _base(c, papel, base, feito),
    )
    com(base, lambda c: _extensoes(c, feito))
    return feito


def main() -> int:
    try:
        feito = aplicar()
    except (Recusa, ligacao.ConfiguracaoEmFalta) as erro:
        print(f"papel_do_chatwoot: {erro}", file=sys.stderr)
        return 2
    for linha in feito or ["nada a mudar"]:
        print(f"papel_do_chatwoot: {linha}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
