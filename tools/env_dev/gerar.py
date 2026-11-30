"""Escreve o `.env` da pilha de desenvolvimento (KAM-264).

    python tools/env_dev/gerar.py            escreve o que falta e confere tudo
    python tools/env_dev/gerar.py --conferir so confere, nao escreve

Parte do `.env.example`. Cada `mude-me-localmente` de la sai com um valor desta
execucao, com a forma que o servico que o le espera; o resto copia-se como esta.

Um `.env` que ja exista nao se altera: um valor que la esteja fica, octeto a
octeto, mesmo mal formado. So se escreve o que **falta** — uma variavel ausente,
que se acrescenta no fim, ou um segredo vazio, que conta como ausente pela regra
do `.env.example`. Depois confere-se tudo, e **nomeia-se** cada variavel que nao
tem forma. E quem o faz: os servicos saem com a classe do erro e sem o nome do
segredo.

Nao imprime valores, nem os que gera nem os que le.

Codigo de saida: 0 conforme, 1 ha variaveis mal formadas, 2 erro de configuracao.
So biblioteca padrao: corre numa maquina so com Docker e Python.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import os
import re
import secrets
import sys
from collections.abc import Callable
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]

#: O valor que nao serve, de proposito (ver o `SEGREDO_INTENTS` no `.env.example`).
PLACEHOLDER = "mude-me-localmente"
PREFIXO_DE_ENSAIO = "ensaio-"

_KID = re.compile(r"[a-z0-9][a-z0-9_.-]{0,62}")
_BASE64 = re.compile(r"[A-Za-z0-9+/]+={0,2}")
_SENHA = re.compile(r"[A-Za-z0-9._~-]+")
_OPACO = re.compile(r"[!-~]+")
_LINHA = re.compile(r"^\s*(?:export\s+)?(?P<nome>[A-Za-z_][A-Za-z0-9_]*)\s*=(?P<valor>.*)$")


class ConfiguracaoInvalida(RuntimeError):
    """O `.env.example` pede um segredo sem forma declarada, ou nao se le."""


# ------------------------------------------------------------------ as formas
#
# Cada forma e um par: gerar um valor, e dizer porque e que um valor nao serve.
# As recusas sao as dos servicos (`identity/chaves.ts`, `inscricao/segredos.ts`,
# `sms/segredos.ts`, `secrets/kid.ts`, `orders/intents.ts`, `offboarding/servico.py`,
# `social/painel.py`), e o `db/ensaio_pilha_dev.py` passa os valores gerados por
# esses validadores, dentro das imagens.


def _octetos_de_base64(texto: str) -> int:
    if not _BASE64.fullmatch(texto) or len(texto) % 4 != 0:
        return -1
    try:
        return len(base64.b64decode(texto, validate=True))
    except (binascii.Error, ValueError):
        return -1


def _base64_32(valor: str) -> str | None:
    octetos = _octetos_de_base64(valor)
    if octetos < 0:
        return "nao e base64"
    return None if octetos == 32 else f"tem {octetos} octetos depois de base64, e sao 32"


def _versionada(valor: str) -> str | None:
    kid, corte, resto = valor.partition(":")
    if not corte:
        return "falta a versao: a forma e <kid>:<base64 de 32 octetos>"
    if not _KID.fullmatch(kid) or kid in ("actual", "anterior"):
        return "o kid nao tem forma de identificador"
    return _base64_32(resto)


def _senha(valor: str) -> str | None:
    if _SENHA.fullmatch(valor):
        return None
    return "vai dentro de um URL: so letras, algarismos e `-._~`"


def _opaco(valor: str) -> str | None:
    return None if _OPACO.fullmatch(valor) else "so caracteres ASCII visiveis, sem espacos"


def _ensaio(valor: str) -> str | None:
    if not valor.startswith(PREFIXO_DE_ENSAIO) or valor == PREFIXO_DE_ENSAIO:
        return f"tem de comecar por `{PREFIXO_DE_ENSAIO}` (o `tools/meta-sim` so assina com ele)"
    return _opaco(valor)


def _longa(valor: str) -> str | None:
    if len(valor.encode("utf-8")) < 32:
        return "tem menos de 32 octetos"
    return _opaco(valor)


def _b64() -> str:
    return base64.b64encode(secrets.token_bytes(32)).decode("ascii")


Forma = tuple[Callable[[], str], Callable[[str], "str | None"]]

VERSIONADA: Forma = (lambda: f"dev1:{_b64()}", _versionada)
BASE64_32: Forma = (_b64, _base64_32)
SENHA: Forma = (lambda: secrets.token_urlsafe(24), _senha)
OPACO: Forma = (lambda: secrets.token_urlsafe(32), _opaco)
ENSAIO: Forma = (lambda: PREFIXO_DE_ENSAIO + secrets.token_hex(16), _ensaio)
LONGA: Forma = (lambda: secrets.token_urlsafe(48), _longa)

#: As formas que nao sao a da senha de um papel (`_SENHA_DE_PAPEL`).
FORMAS: dict[str, Forma] = {
    "POSTGRES_PASSWORD": OPACO,
    "KAMBA_SECRET_META_APP_SECRET": ENSAIO,
    "KAMBA_SECRET_META_VERIFY_TOKEN": OPACO,
    "KAMBA_SECRET_PEPPER_CONTACT_HMAC": VERSIONADA,
    "KAMBA_SECRET_KEK_CONTACT_DEK": VERSIONADA,
    "KAMBA_SECRET_KEK_TOKEN_CLIENTE": VERSIONADA,
    "KAMBA_SECRET_AGR_INTERNAL_TOKEN": OPACO,
    "KAMBA_SECRET_COM_INTERNAL_TOKEN": OPACO,
    "KAMBA_SECRET_IDX_INTERNAL_TOKEN": OPACO,
    "KAMBA_SECRET_AGR_SCREENING_TOKEN": OPACO,
    "KAMBA_SECRET_AGR_PAINEL_TOKEN": OPACO,
    "KAMBA_SECRET_SEGREDO_INTENTS": VERSIONADA,
    "KAMBA_SECRET_PEPPER_ONBOARDING_IDENT": BASE64_32,
    "KAMBA_SECRET_SEGREDO_ONBOARDING_ASSINATURA": BASE64_32,
    "KAMBA_SECRET_PEPPER_SMS_DESTINO": BASE64_32,
    "KAMBA_SECRET_KEK_TELEFONE_DO_CASO": VERSIONADA,
    "KAMBA_SECRET_KEK_DADOS_DO_CASO": VERSIONADA,
    "KAMBA_SECRET_STORAGE_ACCESS_KEY_ID": OPACO,
    "KAMBA_SECRET_STORAGE_SECRET_ACCESS_KEY": OPACO,
    "KAMBA_SECRET_OFFBOARDING_CERTIFICATE_KEY": VERSIONADA,
    "KAMBA_SECRET_CHAVE_DA_LIGACAO_DE_DESCARGA": LONGA,
}

#: O `db/ligacao.py` da uma destas a cada papel. Montada em duas metades: o
#: `secrets_inventory` le um nome inteiro como um pedido de segredo.
_SENHA_DE_PAPEL = re.compile("KAMBA_SECRET_" + r"DB_[A-Z_]+_PASSWORD")


def forma(nome: str) -> Forma | None:
    if _SENHA_DE_PAPEL.fullmatch(nome):
        return SENHA
    return FORMAS.get(nome)


# --------------------------------------------------------------- o ficheiro


def _limpar(bruto: str) -> str:
    """O valor de uma linha, como o compose o le no `--env-file`."""
    valor = bruto.strip()
    if valor[:1] in ("'", '"'):
        fim = valor.find(valor[0], 1)
        return valor[1:fim] if fim > 0 else valor[1:]
    return re.split(r"\s+#", valor, maxsplit=1)[0].strip()


def ler(texto: str) -> dict[str, str]:
    """`nome -> valor` das linhas activas. Uma variavel repetida: vale a ultima."""
    valores: dict[str, str] = {}
    for linha in texto.splitlines():
        achado = _LINHA.match(linha)
        if achado:
            valores[achado["nome"]] = _limpar(achado["valor"])
    return valores


def completar(exemplo: str, actual: str | None) -> tuple[str, list[str]]:
    """O texto do `.env` e o nome do que se lhe escreveu."""
    modelo = ler(exemplo)
    geravel = {n for n, v in modelo.items() if v == PLACEHOLDER}
    sem_forma = sorted(n for n in geravel if forma(n) is None)
    if sem_forma:
        raise ConfiguracaoInvalida(
            "o .env.example pede um segredo sem forma declarada em tools/env_dev/gerar.py: "
            + ", ".join(sem_forma)
        )

    def novo(nome: str) -> str:
        par = forma(nome)
        assert par is not None
        return par[0]()

    base = exemplo if actual is None else actual
    presentes = ler(base)
    #: Vazio conta como ausente, mas so nos segredos que se geram: uma opcional
    #: vazia (`KAMBA_COM_IDENTITY_DB_URL=`) e uma escolha, e fica.
    vazias = {n for n in geravel if presentes.get(n) == ""}
    escrever = vazias if actual is not None else vazias | geravel

    escritas: list[str] = []
    saida: list[str] = []
    for linha in base.splitlines(keepends=True):
        achado = _LINHA.match(linha)
        if achado and achado["nome"] in escrever:
            nome = achado["nome"]
            fim = linha[len(linha.rstrip("\r\n")):]
            saida.append(f"{nome}={novo(nome)}{fim}")
            if nome not in escritas:
                escritas.append(nome)
        else:
            saida.append(linha)

    faltam = [n for n in modelo if n not in presentes]
    if faltam:
        fim = "\r\n" if "\r\n" in base else "\n"
        if saida and not saida[-1].endswith("\n"):
            saida.append(fim)
        saida.append(f"{fim}# Acrescentado pelo tools/env_dev/gerar.py: faltava.{fim}")
        for nome in faltam:
            valor = novo(nome) if nome in geravel else modelo[nome]
            saida.append(f"{nome}={valor}{fim}")
            escritas.append(nome)
    return "".join(saida), escritas


def conferir(valores: dict[str, str]) -> list[str]:
    """O que nao serve, por nome. Nunca um valor."""
    achados: list[str] = []
    for nome in sorted(valores):
        valor = valores[nome]
        anterior = nome.endswith("_ANTERIOR")
        par = forma(nome.removesuffix("_ANTERIOR") if anterior else nome)
        if par is None or valor == "":
            continue
        razao = "ainda e o valor do .env.example" if valor == PLACEHOLDER else par[1](valor)
        if razao is None and anterior and par is VERSIONADA:
            actual = valores.get(nome.removesuffix("_ANTERIOR"), "")
            if actual.partition(":")[0] == valor.partition(":")[0]:
                razao = "tem o mesmo kid da versao actual"
        if razao is not None:
            achados.append(f"{nome}: {razao}")
    return achados


def _escrever(caminho: Path, texto: str) -> None:
    """Ficheiro novo com 0600; e troca atomica, para um erro a meio nao o truncar."""
    provisorio = caminho.with_name(caminho.name + ".tmp")
    descritor = os.open(provisorio, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descritor, "w", encoding="utf-8", newline="") as ficheiro:
        ficheiro.write(texto)
    if caminho.exists():
        os.chmod(provisorio, caminho.stat().st_mode & 0o777)
    os.replace(provisorio, caminho)


def _ler_ficheiro(caminho: Path) -> str:
    # Com `newline=""`: um `.env` em CRLF fica em CRLF.
    with open(caminho, encoding="utf-8", newline="") as ficheiro:
        return ficheiro.read()


def correr(raiz: Path, saida: Path, escrever: bool) -> int:
    exemplo = _ler_ficheiro(raiz / ".env.example")
    existia = saida.exists()
    actual = _ler_ficheiro(saida) if existia else None
    if not escrever:
        if actual is None:
            raise ConfiguracaoInvalida(f"{saida.name} nao existe")
        texto = actual
    else:
        texto, escritas = completar(exemplo, actual)
        if escritas:
            _escrever(saida, texto)
        if not existia:
            print(f"env_dev: {saida.name} criado; {len(escritas)} segredos gerados nesta execucao")
            print(
                "env_dev: se ja havia um volume do Postgres desta pilha, a senha dele e a do .env "
                "anterior: apague o volume (`make nuke`) antes do `up`"
            )
        elif escritas:
            print(f"env_dev: {saida.name} ja existia; acrescentado: {', '.join(escritas)}")
        else:
            print(f"env_dev: {saida.name} ja existia; nada a acrescentar")

    valores = ler(texto)
    achados = conferir(valores)
    achados += [f"{n}: em falta" for n in sorted(set(ler(exemplo)) - set(valores))]
    if achados:
        for achado in achados:
            print(f"env_dev: {achado}", file=sys.stderr)
        print(
            f"env_dev: {len(achados)} variaveis nao servem, e o gerador nao altera um valor que "
            "ja la esteja. Apague a linha de cada uma e volte a correr",
            file=sys.stderr,
        )
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    analisador = argparse.ArgumentParser(prog="env_dev", description="O .env de dev (KAM-264)")
    analisador.add_argument("--root", type=Path, default=RAIZ, help="raiz do repositorio")
    analisador.add_argument("--saida", type=Path, default=None, help="o ficheiro (omissao: <root>/.env)")
    analisador.add_argument("--conferir", action="store_true", help="so confere, nao escreve")
    argumentos = analisador.parse_args(argv)
    raiz = argumentos.root.resolve()
    try:
        return correr(raiz, argumentos.saida or raiz / ".env", not argumentos.conferir)
    except (ConfiguracaoInvalida, OSError, UnicodeDecodeError) as erro:
        # Um `UnicodeDecodeError` leva os octetos que nao leu: so a classe.
        texto = type(erro).__name__ if isinstance(erro, UnicodeDecodeError) else str(erro)
        print(f"env_dev: {texto}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
