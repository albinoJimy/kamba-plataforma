"""As imagens proprias: construir, enviar ao registo e escrever os digests (KAM-271).

    python -m k3s_instalacao imagens --ambiente staging --ligar <host:porta> --juncao <pasta>

Constroi cada `Dockerfile` do compose de `staging`, mais o `db/Dockerfile`, a partir
do **commit** e nao da pasta de trabalho, envia ao registo do cluster e escreve
`infra/k3s/imagens.local.json`, que nao se versiona:

    {"services/gwy/Dockerfile": "registo.kamba.internal:5000/kamba/gwy@sha256:..."}

A etiqueta e o resumo da arvore do git. Se o registo ja a tiver, le-se de la o digest
e nao se reconstroi: e o que faz a segunda corrida sobre a mesma arvore dar os mesmos.
O `KAMBA_COMMIT_SHA` da imagem e por isso o do commit que primeiro a construiu.

`--ligar` e por onde se chega ao registo (um tunel, ou a rede privada); o nome que o
certificado tem de provar e sempre o do registo. `--juncao` e a pasta que o
`instalar.sh` deixa em `/etc/kamba/juncao`. So biblioteca padrao, `git` e `docker`.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import io
import json
import os
import re
import ssl
import subprocess
import sys
import tarfile
import tempfile
import urllib.parse
from pathlib import Path

REGISTO = "registo.kamba.internal:5000"
NOME_TLS = "registo.kamba.internal"
COMPOSE = "infra/compose/docker-compose.staging.yml"
SAIDA = "infra/k3s/imagens.local.json"
MANIFESTO = "application/vnd.oci.image.manifest.v1+json"
INDICE = "application/vnd.oci.image.index.v1+json"
MANIFESTO_DOCKER = "application/vnd.docker.distribution.manifest.v2+json"


class RecusadoError(Exception):
    """O ambiente nao e `staging`."""


class RegistoError(Exception):
    """O registo, ou a imagem construida, nao e o que se esperava."""


def so_staging(ambiente: str | None, variavel: str | None) -> None:
    """A opcao e obrigatoria; a `KAMBA_ENV` do processo, se existir, tem de concordar."""
    if ambiente != "staging":
        raise RecusadoError(f"ambiente recusado: '{ambiente or 'vazio'}' (--ambiente); so staging")
    if variavel is not None and variavel != "staging":
        raise RecusadoError(f"ambiente recusado: '{variavel or 'vazio'}' (KAMBA_ENV); so staging")


def dockerfiles(raiz: Path) -> list[str]:
    texto = (raiz / COMPOSE).read_text(encoding="utf-8")
    lidos = set(re.findall(r"^\s+dockerfile:\s*(\S+)\s*$", texto, flags=re.M))
    if not lidos:
        raise RegistoError(f"{COMPOSE}: nenhum `dockerfile:`")
    return sorted(lidos | {"db/Dockerfile"})


def nome_da_imagem(dockerfile: str) -> str:
    return f"kamba/{Path(dockerfile).parent.name}"


def _git(raiz: Path, *argumentos: str) -> bytes:
    return subprocess.run(["git", "-C", str(raiz), *argumentos], check=True, capture_output=True).stdout


def arvore(raiz: Path) -> tuple[str, str]:
    """(resumo da arvore, sha do commit)."""
    ler = lambda o_que: _git(raiz, "rev-parse", o_que).decode().strip()  # noqa: E731
    return ler("HEAD^{tree}"), ler("HEAD")


def exportar(raiz: Path, destino: Path) -> None:
    """A arvore do commit, sem nada que esteja por versionar."""
    with tarfile.open(fileobj=io.BytesIO(_git(raiz, "archive", "--format=tar", "HEAD"))) as pacote:
        pacote.extractall(destino, filter="data")


def construir(contexto: Path, dockerfile: str, sha: str, destino: Path) -> None:
    subprocess.run(
        [
            "docker", "buildx", "build", "--platform", "linux/amd64",
            "--provenance=false", "--sbom=false",
            "--build-arg", f"KAMBA_COMMIT_SHA={sha}",
            "-f", str(contexto / dockerfile), "--output", f"type=oci,dest={destino}", str(contexto),
        ],
        check=True,
    )


class _Ligacao(http.client.HTTPSConnection):
    """Prova o nome do registo, e nao o do tunel por onde se chega."""

    def connect(self) -> None:
        http.client.HTTPConnection.connect(self)
        self.sock = self._context.wrap_socket(self.sock, server_hostname=NOME_TLS)


class Registo:
    """O minimo da API de distribuicao, com TLS mutuo."""

    def __init__(self, ligar: str, contexto: ssl.SSLContext) -> None:
        anfitriao, _, porta = ligar.rpartition(":")
        self._anfitriao, self._porta, self._contexto = anfitriao, int(porta), contexto

    def _pedir(self, metodo: str, caminho: str, corpo=None, **cabecalhos: str):
        ligacao = _Ligacao(self._anfitriao, self._porta, context=self._contexto, timeout=300)
        try:
            ligacao.request(
                metodo, caminho, body=corpo,
                headers={"Host": REGISTO, **{k.replace("_", "-"): v for k, v in cabecalhos.items()}},
            )
            resposta = ligacao.getresponse()
            resposta.read()
            return resposta.status, resposta.headers
        finally:
            ligacao.close()

    def digest(self, nome: str, etiqueta: str) -> str | None:
        estado, cabecalhos = self._pedir(
            "HEAD", f"/v2/{nome}/manifests/{etiqueta}", Accept=f"{MANIFESTO}, {MANIFESTO_DOCKER}"
        )
        if estado == 404:
            return None
        digest = cabecalhos.get("Docker-Content-Digest", "")
        if estado != 200 or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            raise RegistoError(f"{nome}:{etiqueta}: o registo respondeu {estado}")
        return digest

    def enviar(self, nome: str, etiqueta: str, pacote: Path) -> str:
        with tarfile.open(pacote) as tar:
            manifesto, tipo = _manifesto(tar)
            conteudo = json.loads(manifesto)
            for parte in [conteudo["config"], *conteudo["layers"]]:
                self._enviar_parte(nome, tar, parte)
        digest = "sha256:" + hashlib.sha256(manifesto).hexdigest()
        estado, cabecalhos = self._pedir(
            "PUT", f"/v2/{nome}/manifests/{etiqueta}", manifesto, Content_Type=tipo
        )
        if estado != 201 or cabecalhos.get("Docker-Content-Digest") != digest:
            raise RegistoError(f"{nome}: o registo nao aceitou o manifesto ({estado})")
        return digest

    def _enviar_parte(self, nome: str, tar: tarfile.TarFile, parte: dict) -> None:
        digest = parte["digest"]
        if self._pedir("HEAD", f"/v2/{nome}/blobs/{digest}")[0] == 200:
            return
        estado, cabecalhos = self._pedir("POST", f"/v2/{nome}/blobs/uploads/", b"")
        if estado != 202:
            raise RegistoError(f"{nome}: o registo nao abriu o envio ({estado})")
        onde = urllib.parse.urlsplit(cabecalhos["Location"])
        consulta = f"{onde.query}&" if onde.query else ""
        consulta += urllib.parse.urlencode({"digest": digest})
        estado, _ = self._pedir(
            "PUT", f"{onde.path}?{consulta}", tar.extractfile(_caminho(digest)),
            Content_Type="application/octet-stream", Content_Length=str(parte["size"]),
        )
        if estado != 201:
            raise RegistoError(f"{nome}: o registo nao aceitou {digest} ({estado})")


def _caminho(digest: str) -> str:
    algoritmo, _, valor = digest.partition(":")
    return f"blobs/{algoritmo}/{valor}"


def _manifesto(tar: tarfile.TarFile) -> tuple[bytes, str]:
    """O manifesto linux/amd64 de um pacote OCI, e o tipo dele."""
    descritores = json.loads(tar.extractfile("index.json").read())["manifests"]
    while True:
        if len(descritores) > 1:
            descritores = [
                d for d in descritores
                if d.get("platform", {}).get("os") == "linux"
                and d.get("platform", {}).get("architecture") == "amd64"
            ]
        if len(descritores) != 1:
            raise RegistoError("a imagem construida nao tem um so manifesto linux/amd64")
        bruto = tar.extractfile(_caminho(descritores[0]["digest"])).read()
        if descritores[0]["mediaType"] != INDICE:
            return bruto, descritores[0]["mediaType"]
        descritores = json.loads(bruto)["manifests"]


def contexto_tls(juncao: Path) -> ssl.SSLContext:
    contexto = ssl.create_default_context(cafile=str(juncao / "ca.crt"))
    # Estrito em qualquer Python, e nao so a partir do 3.13, que o liga por omissao: um
    # certificado que so passasse aqui nas versoes antigas avariava nas novas.
    contexto.verify_flags |= ssl.VERIFY_X509_STRICT
    contexto.load_cert_chain(str(juncao / "cliente.crt"), str(juncao / "cliente.key"))
    return contexto


def publicar(raiz: Path, registo: Registo, construtor=construir) -> dict[str, str]:
    resumo, sha = arvore(raiz)
    etiqueta = f"arvore-{resumo}"
    lidos: dict[str, str] = {}
    with tempfile.TemporaryDirectory() as temporaria:
        contexto = Path(temporaria) / "contexto"
        for dockerfile in dockerfiles(raiz):
            nome = nome_da_imagem(dockerfile)
            digest = registo.digest(nome, etiqueta)
            if digest is None:
                if not contexto.exists():
                    exportar(raiz, contexto)
                pacote = Path(temporaria) / "imagem.tar"
                construtor(contexto, dockerfile, sha, pacote)
                digest = registo.enviar(nome, etiqueta, pacote)
                pacote.unlink()
                print(f"enviada: {nome}")
            else:
                print(f"ja la estava: {nome}")
            lidos[dockerfile] = f"{REGISTO}/{nome}@{digest}"
    # O `aplicar` so aplica imagens de um commit da principal (KAM-350); e o sha com que se construiu.
    return lidos | {"commit": sha}


def escrever(raiz: Path, lidos: dict[str, str]) -> None:
    destino = raiz / SAIDA
    parcial = destino.with_suffix(".parcial")
    parcial.write_text(json.dumps(lidos, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    parcial.replace(destino)


def main(argv: list[str] | None = None) -> int:
    analisador = argparse.ArgumentParser(prog="k3s_instalacao")
    comandos = analisador.add_subparsers(dest="comando", required=True)
    imagens = comandos.add_parser("imagens")
    imagens.add_argument("--ambiente")
    imagens.add_argument("--ligar", required=True)
    imagens.add_argument("--juncao", type=Path, required=True)
    imagens.add_argument("--raiz", type=Path, default=Path(__file__).resolve().parents[2])
    args = analisador.parse_args(argv)
    try:
        so_staging(args.ambiente, os.environ.get("KAMBA_ENV"))
        lidos = publicar(args.raiz, Registo(args.ligar, contexto_tls(args.juncao)))
        escrever(args.raiz, lidos)
    except RecusadoError as erro:
        print(f"imagens: {erro}", file=sys.stderr)
        return 3
    except (RegistoError, OSError, subprocess.CalledProcessError) as erro:
        print(f"imagens: {erro}", file=sys.stderr)
        return 1
    print(f"{len(lidos) - ('commit' in lidos)} imagens em {SAIDA}")
    return 0
