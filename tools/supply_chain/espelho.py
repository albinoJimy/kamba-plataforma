"""O que o espelho no GHCR tem de ter: cada imagem que o repositorio pede por ele.

    python -m supply_chain.espelho [--root .]

Imprime uma linha por imagem, `origem destino`, para o
`.github/workflows/espelho.yaml` copiar por digest. A origem e o Docker Hub com
o digest do inventario; o destino e `ESPELHO<nome>:<etiqueta>`. Uma referencia ao
espelho que o inventario nao conheca (nome, etiqueta e digest) falha aqui, antes
de se copiar alguma coisa: o espelho nunca guarda o que ninguem leu da fonte.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from .base import ler_texto, percorrer
from .imagens import ESPELHO, ler_inventario, nome_canonico

_REFERENCIA = re.compile(
    re.escape(ESPELHO)
    + r"([a-z0-9][a-z0-9._/-]*)(?::([A-Za-z0-9_][A-Za-z0-9_.-]*))?\"?\s*\"?@(sha256:[0-9a-f]{64})"
)


def pares(raiz: Path) -> list[tuple[str, str]]:
    """`(origem, destino)` de cada imagem pedida pelo espelho, sem repetidos."""
    inventario = ler_inventario(raiz)
    vistos: dict[tuple[str, str, str], str] = {}
    for caminho in percorrer(raiz):
        do_github = caminho.relative_to(raiz).parts[0] == ".github"
        if caminho.suffix != ".py" and not (do_github and caminho.suffix in (".yml", ".yaml")):
            continue
        for nome, etiqueta, digest in _REFERENCIA.findall(ler_texto(caminho)):
            vistos.setdefault((nome, etiqueta, digest), caminho.relative_to(raiz).as_posix())
    resultado = []
    for (nome, etiqueta, digest), onde in sorted(vistos.items()):
        entrada = inventario.procurar(nome, digest)
        # Sem etiqueta na referencia, o destino leva a do inventario.
        etiqueta = etiqueta or (entrada.etiqueta if entrada else "")
        if entrada is None or entrada.etiqueta != etiqueta:
            raise SystemExit(f"{onde}: {ESPELHO}{nome}:{etiqueta}@{digest[:19]}… nao esta no inventario")
        canonico = nome_canonico(nome)
        origem = f"docker.io/{canonico if '/' in canonico else 'library/' + canonico}@{digest}"
        resultado.append((origem, f"{ESPELHO}{canonico}:{etiqueta}"))
    return resultado


def main(argv: list[str] | None = None) -> int:
    argumentos = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    argumentos.add_argument("--root", type=Path, default=Path("."))
    lidos = argumentos.parse_args(argv)
    for origem, destino in pares(lidos.root.resolve()):
        print(origem, destino)
    return 0


if __name__ == "__main__":
    sys.exit(main())
