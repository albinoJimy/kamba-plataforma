"""O registo tem cada imagem do inventario (KAM-531, incidente de 2026-12-28).

O `imagens` confere que o digest tem 64 hexadecimais e que e o mesmo em todo o
lado. Um digest mal copiado, igual nos tres sitios, passa — e so se descobre a
instalar. Foi o que aconteceu com o `clamav/clamav`: dois algarismos trocados.

Pergunta-se ao registo por cada digest, com um `HEAD` ao manifesto e nada mais:
uma vez por imagem, sem descarregar camadas. Tres respostas, tres regras:

* `imagem-inexistente`    o registo respondeu 404: o endereco esta errado;
* `registo-recusou`       401 ou 403 **depois** de pedido o token anonimo. O
                          registo nao diz se a imagem nao existe ou e privada;
* `registo-nao-respondeu` 429, 5xx ou sem rede, depois das tentativas. A falha e
                          do fornecedor e nao do endereco. Falha na mesma: uma
                          verificacao que nao corre nao passa.

Fica fora do `check`, que corre sem rede e que o canario repete por mutacao. O
canario daqui e o `_troca_prova`: com tudo verde, pede uma imagem que existe com
dois algarismos trocados, e exige o 404.

O que **nao** se ve daqui: se o espelho no GHCR (`imagens.ESPELHO`) tem a imagem.
"""

from __future__ import annotations

import dataclasses
import http.client
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Mapping

from . import imagens as imagens_mod
from .base import Achado

TENTATIVAS = 3
ESPERA_ENTRE_TENTATIVAS_S = 5.0
#: Um `Retry-After` maior do que isto nao se espera: o gate diz quem falhou.
ESPERA_MAXIMA_S = 30.0
LIMITE_DO_PEDIDO_S = 15.0
EM_PARALELO = 4

_ACEITA = ", ".join(
    (
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    )
)
_PARAMETRO = re.compile(r'(\w+)="([^"]*)"')


@dataclasses.dataclass(frozen=True)
class Resposta:
    #: `0` quando nao houve resposta HTTP; `razao` diz porque.
    codigo: int
    cabecalhos: Mapping[str, str] = dataclasses.field(default_factory=dict)
    corpo: bytes = b""
    razao: str = ""


#: (metodo, endereco, cabecalhos) -> resposta. Os ensaios poem aqui um registo falso.
Pedir = Callable[[str, str, Mapping[str, str]], Resposta]


def _pedir(metodo: str, endereco: str, cabecalhos: Mapping[str, str]) -> Resposta:
    pedido = urllib.request.Request(endereco, method=metodo, headers=dict(cabecalhos))
    try:
        with urllib.request.urlopen(pedido, timeout=LIMITE_DO_PEDIDO_S) as resposta:
            return Resposta(resposta.status, _minusculas(resposta.headers), resposta.read())
    except urllib.error.HTTPError as excepcao:
        with excepcao:
            return Resposta(excepcao.code, _minusculas(excepcao.headers))
    except (OSError, http.client.HTTPException) as excepcao:
        return Resposta(0, razao=str(excepcao) or type(excepcao).__name__)


def _minusculas(cabecalhos) -> dict[str, str]:
    return {nome.lower(): valor for nome, valor in cabecalhos.items()}


def endereco_do_manifesto(nome: str, digest: str) -> str:
    """O endereco do manifesto, pelo nome tal como o motor de contentores o le."""
    if imagens_mod.do_docker_hub(nome):
        canonico = imagens_mod.nome_canonico(nome)
        anfitriao = "registry-1.docker.io"
        caminho = canonico if "/" in canonico else f"library/{canonico}"
    else:
        anfitriao, _, caminho = nome.partition("/")
    return f"https://{anfitriao}/v2/{caminho}/manifests/{digest}"


def _perguntar(endereco: str, pedir: Pedir) -> Resposta:
    """Um `HEAD`, com o token anonimo que o registo mandar pedir."""
    cabecalhos = {"Accept": _ACEITA}
    resposta = pedir("HEAD", endereco, cabecalhos)
    desafio = resposta.cabecalhos.get("www-authenticate", "")
    if resposta.codigo != 401 or not desafio.lower().startswith("bearer "):
        return resposta
    parametros = dict(_PARAMETRO.findall(desafio))
    onde = parametros.pop("realm", "")
    if not onde.startswith("https://"):
        return resposta
    pergunta = {c: parametros[c] for c in ("service", "scope") if c in parametros}
    dado = pedir("GET", f"{onde}?{urllib.parse.urlencode(pergunta)}", {})
    if dado.codigo != 200:
        return dado
    try:
        lido = json.loads(dado.corpo)
        token = lido.get("token") or lido.get("access_token")
    except (ValueError, AttributeError):
        token = None
    if not isinstance(token, str) or not token:
        return Resposta(0, razao="o registo nao deu um token que se leia")
    return pedir("HEAD", endereco, {**cabecalhos, "Authorization": f"Bearer {token}"})


def _e_do_fornecedor(resposta: Resposta) -> bool:
    return resposta.codigo in (0, 408, 425, 429) or resposta.codigo >= 500


def _espera(resposta: Resposta, tentativa: int) -> float:
    pedida = resposta.cabecalhos.get("retry-after", "")
    segundos = float(pedida) if pedida.isdigit() else ESPERA_ENTRE_TENTATIVAS_S * tentativa
    return min(segundos, ESPERA_MAXIMA_S)


def perguntar(
    nome: str, digest: str, pedir: Pedir = _pedir, dormir: Callable[[float], None] = time.sleep
) -> Resposta:
    endereco = endereco_do_manifesto(nome, digest)
    resposta = _perguntar(endereco, pedir)
    for tentativa in range(1, TENTATIVAS):
        if not _e_do_fornecedor(resposta):
            break
        dormir(_espera(resposta, tentativa))
        resposta = _perguntar(endereco, pedir)
    return resposta


def _achado(nome: str, digest: str, resposta: Resposta) -> Achado | None:
    if resposta.codigo == 200:
        return None
    imagem = f"{nome}@{digest}"
    if resposta.codigo == 404:
        return Achado(
            "imagem-inexistente", imagens_mod.INVENTARIO, 0,
            f"o registo diz que {imagem} nao existe (404). Leia o digest outra vez da "
            "fonte e corrija-o aqui e em todas as referencias",
        )
    if resposta.codigo in (401, 403):
        return Achado(
            "registo-recusou", imagens_mod.INVENTARIO, 0,
            f"o registo recusou {imagem} ({resposta.codigo}) com um token anonimo: o nome "
            "nao existe ou a imagem e privada, e o registo nao diz qual dos dois",
        )
    motivo = str(resposta.codigo) if resposta.codigo else resposta.razao
    return Achado(
        "registo-nao-respondeu", imagens_mod.INVENTARIO, 0,
        f"o registo de {imagem} nao deu resposta que sirva ({motivo}). Com esta resposta "
        "a falha e do fornecedor, e nada diz que o endereco esteja errado: corra outra vez",
    )


def trocar_dois(digest: str) -> str:
    """O mesmo digest com dois algarismos vizinhos trocados, como no incidente."""
    prefixo, _, valor = digest.partition(":")
    for i in range(len(valor) - 2, -1, -1):
        if valor[i] != valor[i + 1]:
            return f"{prefixo}:{valor[:i]}{valor[i + 1]}{valor[i]}{valor[i + 2:]}"
    raise ValueError("um digest com os algarismos todos iguais nao serve de prova")


def _troca_prova(entrada: imagens_mod.Entrada, pedir: Pedir, dormir) -> list[Achado]:
    resposta = perguntar(entrada.nome, trocar_dois(entrada.digest), pedir, dormir)
    if resposta.codigo == 404:
        return []
    if _e_do_fornecedor(resposta):
        achado = _achado(entrada.nome, trocar_dois(entrada.digest), resposta)
        return [achado] if achado else []
    return [
        Achado(
            "registo-nao-distingue", imagens_mod.INVENTARIO, 0,
            f"pediu-se {entrada.nome} com dois algarismos trocados e o registo respondeu "
            f"{resposta.codigo} em vez de 404: esta verificacao deixou de provar que as "
            "imagens existem",
        )
    ]


def verificar(
    raiz: Path, pedir: Pedir = _pedir, dormir: Callable[[float], None] = time.sleep
) -> tuple[list[Achado], dict]:
    entradas = imagens_mod.ler_inventario(raiz).entradas
    with ThreadPoolExecutor(max_workers=EM_PARALELO) as equipa:
        respostas = list(
            equipa.map(lambda e: perguntar(e.nome, e.digest, pedir, dormir), entradas)
        )
    achados = [
        achado
        for entrada, resposta in zip(entradas, respostas)
        if (achado := _achado(entrada.nome, entrada.digest, resposta)) is not None
    ]
    if entradas and not achados:
        achados = _troca_prova(entradas[0], pedir, dormir)
    return achados, {"imagens": len(entradas)}
