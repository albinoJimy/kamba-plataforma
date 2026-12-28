"""Escreve o `.env` da pilha de desenvolvimento (KAM-264).

    python tools/env_dev/gerar.py            escreve o que falta e confere tudo
    python tools/env_dev/gerar.py --conferir so confere, nao escreve

Parte do `.env.example`. Cada `mude-me-localmente` de la sai com um valor desta
execucao, com a forma que o servico que o le espera; o resto copia-se como esta.

**Um `.env` que ja exista so cresce no fim**: o que la esta fica, octeto a octeto,
mesmo mal formado. Acrescenta-se o que falta — uma variavel ausente, ou um segredo
que so tem linhas vazias, que conta como ausente pela regra do `.env.example`. Um
ficheiro com uma linha que este leitor nao segue nao se toca (saida 2): acrescentar
depois de uma linha mal lida mudava o valor que o compose ve.

Depois confere-se tudo, e **nomeia-se** cada variavel que nao tem forma. E aqui que
se nomeia: os servicos saem com a classe do erro e sem o nome do segredo. A forma
exigida e a mais estreita dos validadores que leem o segredo, e nao a mais larga:
um `kid` que so um dos servicos aceita nao serve a pilha.

Nao imprime valores, nem os que gera nem os que le.

Codigo de saida: 0 conforme, 1 ha variaveis que nao servem, 2 erro de configuracao.
So biblioteca padrao: corre numa maquina so com Docker e Python.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import dataclasses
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
#: A gramatica do `--env-file` do compose: `NOME=valor` ou `NOME: valor`.
_LINHA = re.compile(r"\s*(?:export\s+)?(?P<nome>[A-Za-z_][A-Za-z0-9_.]*)\s*[=:](?P<valor>.*)")
_ASPAS = re.compile(r"""(?P<q>['"])(?P<valor>(?:(?!(?P=q))[^\\]|\\.)*)(?P=q)\s*(?:#.*)?""")


class ConfiguracaoInvalida(RuntimeError):
    """Um ficheiro que nao se segue ate ao fim, ou um segredo sem forma declarada."""


# ------------------------------------------------------------------ as formas
#
# Cada forma e um par: gerar um valor, e dizer porque e que um valor nao serve.
# As recusas sao as dos servicos (`identity/chaves.ts`, `inscricao/segredos.ts`,
# `sms/segredos.ts`, `secrets/kid.ts`, `orders/intents.ts`, `offboarding/servico.py`,
# `social/painel.py`), e o `db/ensaio_pilha_dev.py` passa os valores gerados por
# esses validadores, dentro das imagens.


def _octetos_de_base64(texto: str) -> int:
    if not _BASE64.fullmatch(texto):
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


#: KAM-257: o certificado do mTLS do gRPC do `seaweedfs`, auto-assinado: servidor, cliente e
#: autoridade ao mesmo tempo, porque os componentes do `weed server` correm num processo so e
#: nenhum outro servico fala gRPC com ele. Sem chave de autoridade a guardar. Os argumentos do
#: `openssl req`: o `tools/k3s_staging` passa estes mesmos ao guiao que gera o de `staging` no no.
OPENSSL_DO_GRPC = (
    "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-days", "3650",
    "-subj", "/CN=seaweedfs", "-addext", "subjectAltName=DNS:seaweedfs,DNS:localhost,IP:127.0.0.1",
    "-addext", "extendedKeyUsage=serverAuth,clientAuth",
)


def _tls_gerado() -> str:
    """O certificado e a chave em PEM, em base64 numa linha. Precisa do `openssl` no PATH."""
    import shutil
    import subprocess
    import tempfile

    openssl = shutil.which("openssl")
    if openssl is None:
        raise ConfiguracaoInvalida("o certificado do gRPC do armazenamento gera-se com o `openssl`, e nao ha")
    with tempfile.TemporaryDirectory() as pasta:
        chave, certificado = Path(pasta, "chave.pem"), Path(pasta, "certificado.pem")
        subprocess.run(
            [openssl, *OPENSSL_DO_GRPC, "-keyout", str(chave), "-out", str(certificado)],
            check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        pem = certificado.read_bytes() + chave.read_bytes()
    return base64.b64encode(pem).decode("ascii")


def _tls(valor: str) -> str | None:
    # O que o `entrypoint` do `seaweedfs` confere antes de arrancar, e numa linha: o lancador
    # do k3s le cada valor com um `read` so.
    if _octetos_de_base64(valor) < 0:
        return "nao e base64 numa linha"
    texto = base64.b64decode(valor).decode("ascii", "replace")
    if "-----BEGIN CERTIFICATE-----" not in texto or "PRIVATE KEY-----" not in texto:
        return "nao e um certificado e uma chave em PEM"
    return None


def _hex_32(valor: str) -> str | None:
    # KAM-566: a forma que o `weed` 4.48 exige a `WEED_S3_SSE_KEK`.
    return None if re.fullmatch(r"[0-9a-fA-F]{64}", valor) else "nao sao 64 caracteres hexadecimais"


Forma = tuple[Callable[[], str], Callable[[str], "str | None"]]

VERSIONADA: Forma = (lambda: f"dev1:{_b64()}", _versionada)
BASE64_32: Forma = (_b64, _base64_32)
SENHA: Forma = (lambda: secrets.token_urlsafe(24), _senha)
OPACO: Forma = (lambda: secrets.token_urlsafe(32), _opaco)
ENSAIO: Forma = (lambda: PREFIXO_DE_ENSAIO + secrets.token_hex(16), _ensaio)
LONGA: Forma = (lambda: secrets.token_urlsafe(48), _longa)
TLS: Forma = (_tls_gerado, _tls)
HEX_32: Forma = (lambda: secrets.token_hex(32), _hex_32)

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
    "KAMBA_SECRET_GWY_CANAIS_TOKEN": OPACO,
    "KAMBA_SECRET_IDX_INTERNAL_TOKEN": OPACO,
    "KAMBA_SECRET_AGR_SCREENING_TOKEN": OPACO,
    "KAMBA_SECRET_AGR_PAINEL_TOKEN": OPACO,
    "KAMBA_SECRET_SEGREDO_INTENTS": VERSIONADA,
    "KAMBA_SECRET_PEPPER_ONBOARDING_IDENT": BASE64_32,
    "KAMBA_SECRET_SEGREDO_ONBOARDING_ASSINATURA": BASE64_32,
    "KAMBA_SECRET_PEPPER_SMS_DESTINO": BASE64_32,
    "KAMBA_SECRET_KEK_TELEFONE_DO_CASO": VERSIONADA,
    "KAMBA_SECRET_KEK_CONTACTO_DONO": VERSIONADA,
    "KAMBA_SECRET_KEK_DADOS_DO_CASO": VERSIONADA,
    "KAMBA_SECRET_KEK_DOCUMENTOS_DA_LOJA": VERSIONADA,
    "KAMBA_SECRET_STORAGE_ACCESS_KEY_ID": OPACO,
    "KAMBA_SECRET_STORAGE_SECRET_ACCESS_KEY": OPACO,
    "KAMBA_SECRET_STORAGE_PAINEL_ACCESS_KEY_ID": OPACO,
    "KAMBA_SECRET_STORAGE_PAINEL_SECRET_ACCESS_KEY": OPACO,
    "KAMBA_SECRET_STORAGE_GRPC_TLS": TLS,
    "KAMBA_SECRET_STORAGE_SSE_KEK": HEX_32,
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


@dataclasses.dataclass(frozen=True)
class Linha:
    nome: str
    valor: str
    #: O compose muda este valor antes de o passar: interpola `$`, ou processa `\\`.
    mudado: bool


def linhas(texto: str) -> list[Linha]:
    """As linhas activas, como o `--env-file` do compose as le. Ou levanta."""
    saida: list[Linha] = []
    # So `\n` e fim de linha para o compose; um BOM a cabeca nao e do nome.
    for numero, bruta in enumerate(texto.removeprefix("\ufeff").split("\n"), start=1):
        bruta = bruta.rstrip("\r")
        if not bruta.strip() or bruta.lstrip().startswith("#"):
            continue
        achado = _LINHA.fullmatch(bruta)
        if achado is None:
            raise ConfiguracaoInvalida(f"linha {numero}: nao se le como NOME=valor")
        resto = achado["valor"].lstrip()
        if resto[:1] in ("'", '"'):
            aspas = _ASPAS.fullmatch(resto)
            if aspas is None:
                # Aspas por fechar (um valor em varias linhas), ou texto depois delas.
                raise ConfiguracaoInvalida(f"linha {numero}: {achado['nome']} tem aspas que nao se seguem")
            valor = aspas["valor"]
            mudado = "\\" in valor or (aspas["q"] == '"' and "$" in valor)
        else:
            valor = re.split(r"\s#", achado["valor"], maxsplit=1)[0].strip()
            mudado = "$" in valor
        saida.append(Linha(achado["nome"], valor, mudado))
    return saida


def ler(texto: str) -> dict[str, str]:
    """`nome -> valor` das linhas activas. Uma variavel repetida: vale a ultima."""
    return {linha.nome: linha.valor for linha in linhas(texto)}


def completar(exemplo: str, actual: str | None) -> tuple[str, list[str]]:
    """O texto a acrescentar ao `.env` (ou o `.env` inteiro), e o nome do que la vai."""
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

    if actual is None:
        texto = re.sub(
            rf"(?m)^([A-Z0-9_]+)={PLACEHOLDER}$", lambda m: f"{m[1]}={novo(m[1])}", exemplo
        )
        return texto, [n for n in modelo if n in geravel]

    presentes: dict[str, list[str]] = {}
    for linha in linhas(actual):
        presentes.setdefault(linha.nome, []).append(linha.valor)
    #: Vazio conta como ausente, mas so nos segredos que se geram: uma opcional
    #: vazia (`KAMBA_COM_IDENTITY_DB_URL=`) e uma escolha, e fica. E so se todas as
    #: linhas dele estao vazias: com uma cheia, acrescentar outra mudava-a.
    escritas = [
        n for n in modelo
        if n not in presentes or (n in geravel and not any(presentes[n]))
    ]
    if not escritas:
        return "", []
    fim = "\r\n" if "\r\n" in actual else "\n"
    saida = [] if actual == "" or actual.endswith("\n") else [""]
    saida.append("# Acrescentado pelo tools/env_dev/gerar.py: faltava.")
    for nome in escritas:
        if nome in geravel:
            valor = novo(nome)
        elif nome == "KAMBA_DB_NAME":
            # A base que o `POSTGRES_DB` deste `.env` criou, e nao a do exemplo.
            valor = presentes.get("POSTGRES_DB", [""])[-1] or modelo[nome]
        else:
            valor = modelo[nome]
        saida.append(f"{nome}={valor}")
    return fim.join(saida) + fim, escritas


def conferir(lidas: list[Linha]) -> list[str]:
    """O que nao serve, por nome. Nunca um valor."""
    valores = {linha.nome: linha for linha in lidas}
    achados: list[str] = []
    for nome in sorted(valores):
        linha = valores[nome]
        anterior = nome.endswith("_ANTERIOR")
        par = forma(nome.removesuffix("_ANTERIOR") if anterior else nome)
        if par is None:
            continue
        todos = [x.valor for x in lidas if x.nome == nome]
        if len({v for v in todos if v}) > 1 or (linha.valor == "" and any(todos)):
            achados.append(f"{nome}: esta mais do que uma vez, com valores diferentes")
            continue
        if linha.valor == "":
            if not anterior:
                achados.append(f"{nome}: esta vazia")
            continue
        if linha.valor == PLACEHOLDER:
            razao = "ainda e o valor do .env.example"
        elif linha.mudado:
            razao = "tem `$` ou `\\`, que o compose muda: ponha o valor entre plicas, sem `\\`"
        else:
            razao = par[1](linha.valor)
        if razao is None and anterior and par is VERSIONADA:
            actual = valores.get(nome.removesuffix("_ANTERIOR"))
            if actual is not None and actual.valor.partition(":")[0] == linha.valor.partition(":")[0]:
                razao = "tem o mesmo kid da versao actual"
        if razao is not None:
            achados.append(f"{nome}: {razao}")
    bases = [valores[n].valor for n in ("KAMBA_DB_NAME", "POSTGRES_DB") if n in valores]
    if len(set(bases)) > 1:
        achados.append("KAMBA_DB_NAME: nao e a base do POSTGRES_DB")
    return achados


def _ler_ficheiro(caminho: Path) -> str:
    # Com `newline=""`: um `.env` em CRLF fica em CRLF.
    with open(caminho, encoding="utf-8", newline="") as ficheiro:
        return ficheiro.read()


def _criar(caminho: Path, texto: str) -> None:
    descritor = os.open(caminho, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descritor, "w", encoding="utf-8", newline="") as ficheiro:
        ficheiro.write(texto)


def _acrescentar(caminho: Path, texto: str) -> None:
    # `ab`: nao ha forma de truncar nem de reescrever o que la esta, e um ficheiro
    # so de leitura falha antes de se escrever um segredo em lado nenhum.
    with open(caminho, "ab") as ficheiro:
        ficheiro.write(texto.encode("utf-8"))


_AVISO_DO_VOLUME = (
    "env_dev: a POSTGRES_PASSWORD e nova. Um volume do Postgres que ja exista tem a "
    "anterior, e o passo `migracoes` nao entra: apague o volume (`make nuke`) antes do `up`"
)


def correr(raiz: Path, saida: Path, escrever: bool) -> int:
    exemplo = _ler_ficheiro(raiz / ".env.example")
    existia = saida.exists()
    actual = _ler_ficheiro(saida) if existia else None
    if not escrever:
        if actual is None:
            raise ConfiguracaoInvalida(f"{saida.name} nao existe")
        texto = actual
    else:
        novo, escritas = completar(exemplo, actual)
        texto = (actual or "") + novo
        if not existia:
            _criar(saida, novo)
            print(f"env_dev: {saida.name} criado; {len(escritas)} segredos gerados nesta execucao")
        elif escritas:
            _acrescentar(saida, novo)
            print(f"env_dev: {saida.name} ja existia; acrescentado: {', '.join(escritas)}")
        else:
            print(f"env_dev: {saida.name} ja existia; nada a acrescentar")
        if "POSTGRES_PASSWORD" in escritas:
            print(_AVISO_DO_VOLUME)

    lidas = linhas(texto)
    achados = conferir(lidas)
    achados += [f"{n}: em falta" for n in sorted(set(ler(exemplo)) - {x.nome for x in lidas})]
    if achados:
        for achado in achados:
            print(f"env_dev: {achado}", file=sys.stderr)
        print(
            f"env_dev: {len(achados)} variaveis nao servem, e o gerador nao altera o que ja la "
            "esta. Apague a linha de cada uma e volte a correr. A POSTGRES_PASSWORD e a excepcao: "
            "com um volume ja criado, fique com ela ou apague tambem o volume (`make nuke`)",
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
