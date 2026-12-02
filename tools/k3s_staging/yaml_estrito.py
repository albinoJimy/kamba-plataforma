"""Escreve e le o YAML dos manifestos: uma forma so, e mais nenhuma.

Mapas e listas em blocos, dois espacos, e cada escalar em JSON (uma cadeia vai
sempre entre aspas). E YAML valido para o `kubectl` e para o `supply_chain`, que
le daqui cada `image:`. O leitor aceita **so** o que o escritor escreve: um
manifesto mexido a mao noutra forma levanta, e nao passa por lido.
"""

from __future__ import annotations

import json
import re

_CHAVE = re.compile(r'(?:(?P<nua>[A-Za-z][A-Za-z0-9._/-]*)|(?P<aspas>"(?:[^"\\]|\\.)*")):(?: (?P<resto>.+))?')
_NUA = re.compile(r"[A-Za-z][A-Za-z0-9._/-]*")
_RECUO = 2


class YamlRecusado(ValueError):
    """Uma forma que o escritor nao escreve."""


def escrever(valor: object, cabecalho: str = "") -> str:
    linhas = [f"# {x}".rstrip() for x in cabecalho.splitlines()]
    _bloco(valor, 0, linhas)
    return "\n".join(linhas) + "\n"


def _escalar(valor: object) -> str:
    return json.dumps(valor, ensure_ascii=False)


def _vazio_ou_escalar(valor: object) -> bool:
    return not isinstance(valor, (dict, list)) or not valor


def _chave(nome: str) -> str:
    return nome if _NUA.fullmatch(nome) else json.dumps(nome)


def _bloco(valor: object, recuo: int, linhas: list[str]) -> None:
    prefixo = " " * recuo
    if isinstance(valor, dict):
        for chave, filho in valor.items():
            if _vazio_ou_escalar(filho):
                linhas.append(f"{prefixo}{_chave(chave)}: {_escalar(filho)}")
            else:
                linhas.append(f"{prefixo}{_chave(chave)}:")
                _bloco(filho, recuo + _RECUO, linhas)
    elif isinstance(valor, list):
        for filho in valor:
            if _vazio_ou_escalar(filho):
                linhas.append(f"{prefixo}- {_escalar(filho)}")
                continue
            dentro: list[str] = []
            _bloco(filho, recuo + _RECUO, dentro)
            dentro[0] = f"{prefixo}- {dentro[0][recuo + _RECUO:]}"
            linhas += dentro
    else:
        raise YamlRecusado(f"so mapas e listas na raiz, e nao {type(valor).__name__}")


def ler(texto: str) -> object:
    linhas = [
        (len(x) - len(x.lstrip(" ")), x.strip(), n)
        for n, x in enumerate(texto.split("\n"), start=1)
        if x.strip() and not x.lstrip().startswith("#")
    ]
    if not linhas:
        raise YamlRecusado("vazio")
    valor, resto = _ler(linhas, 0)
    if resto != len(linhas):
        raise YamlRecusado(f"linha {linhas[resto][2]}: indentacao que nao se segue")
    return valor


def _ler_escalar(texto: str, linha: int) -> object:
    try:
        return json.loads(texto)
    except json.JSONDecodeError as erro:
        raise YamlRecusado(f"linha {linha}: escalar que nao e JSON ({texto[:40]!r})") from erro


def _ler(linhas: list[tuple[int, str, int]], i: int) -> tuple[object, int]:
    recuo = linhas[i][0]
    if linhas[i][1].startswith("- "):
        lista: list[object] = []
        while i < len(linhas) and linhas[i][0] == recuo and linhas[i][1].startswith("- "):
            corpo, numero = linhas[i][1][2:], linhas[i][2]
            if _CHAVE.fullmatch(corpo):
                linhas[i] = (recuo + _RECUO, corpo, numero)
                filho, i = _ler(linhas, i)
            else:
                filho, i = _ler_escalar(corpo, numero), i + 1
            lista.append(filho)
        return lista, i
    mapa: dict[str, object] = {}
    while i < len(linhas) and linhas[i][0] == recuo and not linhas[i][1].startswith("- "):
        _, corpo, numero = linhas[i]
        achado = _CHAVE.fullmatch(corpo)
        if achado is None:
            raise YamlRecusado(f"linha {numero}: nem chave nem item ({corpo[:40]!r})")
        chave = achado["nua"] or json.loads(achado["aspas"])
        if chave in mapa:
            raise YamlRecusado(f"linha {numero}: chave repetida `{chave}`")
        if achado["resto"] is not None:
            mapa[chave], i = _ler_escalar(achado["resto"], numero), i + 1
        else:
            if i + 1 >= len(linhas) or linhas[i + 1][0] != recuo + _RECUO:
                raise YamlRecusado(f"linha {numero}: `{chave}` sem valor")
            mapa[chave], i = _ler(linhas, i + 1)
    return mapa, i
