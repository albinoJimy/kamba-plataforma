"""O papel e a base do Chatwoot em `staging` (KAM-273). Corre como admin.

    python db/papel_do_chatwoot.py

O `docker-compose.staging.yml` da ao Chatwoot um `CHATWOOT_DB_USER` proprio, e
nada o criava: o `initdb` cria a base `kamba_chatwoot` vazia e mais nada, e o
`db:chatwoot_prepare` nao entrava. O que este passo garante:

    o papel     LOGIN e mais nada, com a palavra-passe do ambiente
    a base      dele, e so ele liga (o PUBLIC perde CONNECT e TEMPORARY)
    extensoes   as quatro que o esquema do Chatwoot pede. `vector` e
                `pg_stat_statements` nao sao *trusted*, e o papel nao as cria;
                com elas ja criadas, o `enable_extension` dele nao pede privilegio

**So em `staging`.** Quem o chama e o `db/preparar_staging.py`; em `prod` o papel
do Chatwoot continua por decidir (`docs/evidencia/KAM-076.md` §12.2, achado 8).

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

ATRIBUTOS = "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"

#: As do `db/schema.rb` do Chatwoot v4.18.0, menos a `plpgsql`, que ja la esta.
EXTENSOES = ("pg_stat_statements", "pg_trgm", "pgcrypto", "vector")

_NOME = re.compile(r"[a-z][a-z0-9_]{0,62}")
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
        if not _NOME.fullmatch(valor):
            raise Recusa(f"{nome} nao tem forma de nome")
    # Este passo tira atributos ao papel e da-lhe uma base. Feito ao admin, tirava-lhe
    # o superutilizador; feito a um papel da plataforma, dava-lhe dados do painel.
    proibidos = {
        ambiente.get("POSTGRES_USER", ""),
        *ligacao.PAPEIS.values(),
        bootstrap.PAPEL_DO_LITELLM,
    }
    if papel in proibidos or papel.startswith("pg_") or papel == "postgres":
        raise Recusa(f"{VAR_PAPEL} e um papel que nao e do Chatwoot")
    if base in {
        ligacao.alvo(ambiente).base, bootstrap.BASE_DO_LITELLM, "postgres", "template0", "template1",
    }:
        raise Recusa(f"{VAR_BASE} e uma base que nao e do Chatwoot")
    return papel, senha, base


def _e_a_mesma(guardado: str | None, senha: str) -> bool:
    achado = _VERIFICADOR.fullmatch(guardado or "")
    if achado is None or int(achado["voltas"]) != bootstrap.ITERACOES_SCRAM:
        return False
    return bootstrap.verificador_scram(senha, base64.b64decode(achado["sal"])) == guardado


def _papel(cursor, papel: str, senha: str, feito: list[str]) -> None:
    cursor.execute(
        "SELECT rolpassword, rolcanlogin AND NOT (rolsuper OR rolcreatedb OR rolcreaterole "
        "OR rolreplication OR rolbypassrls) FROM pg_authid WHERE rolname = %s",
        (papel,),
    )
    linha = cursor.fetchone()
    if linha is None:
        bootstrap._executar_formatado(cursor, f"CREATE ROLE %I {ATRIBUTOS}", papel)
        feito.append("papel criado")
        linha = (None, True)
    if not linha[1]:
        bootstrap._executar_formatado(cursor, f"ALTER ROLE %I {ATRIBUTOS}", papel)
        feito.append("atributos do papel repostos")
    if not _e_a_mesma(linha[0], senha):
        bootstrap._executar_formatado(
            cursor, "ALTER ROLE %I PASSWORD %L", papel, bootstrap.verificador_scram(senha)
        )
        feito.append("palavra-passe do papel posta a do ambiente")


def _base(cursor, papel: str, base: str, feito: list[str]) -> None:
    cursor.execute(
        "SELECT pg_get_userbyid(datdba) = %s, EXISTS ("
        "SELECT 1 FROM aclexplode(coalesce(datacl, acldefault('d', datdba))) WHERE grantee = 0"
        ") FROM pg_database WHERE datname = %s",
        (papel, base),
    )
    linha = cursor.fetchone()
    if linha is None:
        bootstrap._executar_formatado(cursor, "CREATE DATABASE %I OWNER %I", base, papel)
        feito.append("base criada")
        linha = (True, True)
    if not linha[0]:
        bootstrap._executar_formatado(cursor, "ALTER DATABASE %I OWNER TO %I", base, papel)
        feito.append("base passada ao papel")
    if linha[1]:
        bootstrap._executar_formatado(
            cursor, "REVOKE CONNECT, TEMPORARY ON DATABASE %I FROM PUBLIC", base
        )
        feito.append("base fechada ao PUBLIC")


def _extensoes(cursor, feito: list[str]) -> None:
    cursor.execute("SELECT extname FROM pg_extension")
    ja = {nome for (nome,) in cursor.fetchall()}
    for nome in EXTENSOES:
        if nome not in ja:
            cursor.execute(f"CREATE EXTENSION {nome}")
            feito.append(f"extensao {nome} criada")


def aplicar(ambiente=None) -> list[str]:
    """Garante o papel, a base e as extensoes. Devolve o que escreveu: vazio se nada."""
    ambiente = dict(os.environ if ambiente is None else ambiente)
    papel, senha, base = _ler(ambiente)
    feito: list[str] = []
    for onde, accoes in (
        (ligacao.alvo(ambiente).base, (
            lambda cursor: _papel(cursor, papel, senha, feito),
            lambda cursor: _base(cursor, papel, base, feito),
        )),
        (base, (lambda cursor: _extensoes(cursor, feito),)),
    ):
        conexao = ligacao.ligar("admin", {**ambiente, "KAMBA_DB_NAME": onde})
        # `CREATE DATABASE` nao corre numa transaccao.
        conexao.autocommit = True
        try:
            for accao in accoes:
                accao(conexao.cursor())
        finally:
            conexao.close()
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
