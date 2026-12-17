"""O que o espelho no GHCR tem de ter: cada imagem que o repositorio pede por ele.

    python -m supply_chain.espelho [--root .]

Imprime uma linha por imagem, `origem destino`, para o
`.github/workflows/espelho.yaml` copiar por digest. A origem e o Docker Hub com
o digest do inventario; o destino e `ESPELHO<nome>:<etiqueta>`. Entram as
referencias escritas ao espelho e as imagens dos servicos de `COMPOSES_DO_CI`, que
os gates levantam com a `sobreposicao` por cima do compose. Uma referencia ao
espelho que o inventario nao conheca (nome, etiqueta e digest) falha aqui, antes
de se copiar alguma coisa: o espelho nunca guarda o que ninguem leu da fonte.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from .base import ler_texto, percorrer
from .imagens import ESPELHO, decompor, ler_inventario, nome_canonico, recolher

#: Os composes que o CI levanta, e os servicos de cada um que puxam imagem. O
#: compose fica com o nome de origem (e o de staging e producao); no CI, a
#: `sobreposicao` troca so estas imagens pelo espelho, com o mesmo digest.
COMPOSES_DO_CI: dict[str, tuple[str, ...]] = {
    # gate 6, `compose-prod-egress` (`tools/compose_prod/egress_dez.py`)
    "infra/compose/docker-compose.prod.yml": ("postgres", "proxy-saida"),
    # gate 5, `infra/storage/contrato.py`
    "infra/compose/docker-compose.storage.yml": ("seaweedfs",),
}


def imagens_dos_composes(raiz: Path) -> dict[tuple[str, str], tuple[str, str, str]]:
    """`(compose, servico) -> (nome, etiqueta, digest)`, do inventario.

    Falha se um servico de `COMPOSES_DO_CI` deixar de existir ou de ter imagem
    por digest registada: uma sobreposicao que nao troca nada deixava o gate a
    ir ao Docker Hub sem ninguem dar por isso.
    """
    inventario = ler_inventario(raiz)
    referencias, _ = recolher(raiz, inventario)
    resultado = {}
    for compose, servicos in COMPOSES_DO_CI.items():
        # Uma arvore sem o compose (a dos testes) nao o levanta; o do repositorio
        # confere-o `test_os_composes_do_ci_do_repositorio_resolvem`.
        if not (raiz / compose).is_file():
            continue
        for servico in servicos:
            valores = [r.valor for r in referencias
                       if r.ficheiro == compose and r.origem == f"services.{servico}.image" and r.valor]
            partes = decompor(valores[0]) if len(valores) == 1 else None
            entrada = inventario.procurar(partes.nome, partes.digest) if partes and partes.digest else None
            if entrada is None:
                raise SystemExit(f"{compose}: o servico `{servico}` nao tem uma imagem do inventario")
            resultado[(compose, servico)] = (nome_canonico(entrada.nome), entrada.etiqueta, entrada.digest)
    return resultado


def sobreposicao(raiz: Path, compose: str) -> str:
    """O YAML a passar com `-f` depois de `compose`: as imagens pelo espelho."""
    linhas = ["services:"]
    for (de, servico), (nome, etiqueta, digest) in imagens_dos_composes(raiz).items():
        if de == compose:
            linhas += [f"  {servico}:", f"    image: {ESPELHO}{nome}:{etiqueta}@{digest}"]
    if len(linhas) == 1:
        raise SystemExit(f"{compose} nao esta em COMPOSES_DO_CI")
    return "\n".join(linhas) + "\n"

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
    for (compose, _), imagem in imagens_dos_composes(raiz).items():
        vistos.setdefault(imagem, compose)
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
