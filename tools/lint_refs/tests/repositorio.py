"""O `verificar` sobre o repositorio real, corrido uma vez por processo (KAM-306).

Varre os ficheiros do `git ls-files` e resolve cada `§N`: no *runner* leva
~10 s, e a suite corria-o quatro vezes por inteiro (tres no `test_cli.py`, uma
pelo `check` do `test_seccoes.py`), mais o `verificar_seccoes` uma quinta.
O resultado depende so da arvore, que nenhum destes ensaios muda.

Cada chamador recebe uma **copia funda**: as estatisticas levam listas e
dicionarios, e um ensaio que os mutasse contaminava o seguinte.
"""

from __future__ import annotations

import copy
from pathlib import Path

from lint_refs import cli

ROOT = Path(__file__).resolve().parents[3]

#: O `verificar` verdadeiro, guardado antes de qualquer ensaio o substituir.
VERIFICAR = cli.verificar

_RESULTADO: dict[Path, tuple[list[str], dict]] = {}


def verificar_repositorio(raiz: Path = ROOT) -> tuple[list[str], dict]:
    """`cli.verificar(raiz)`, uma vez por raiz; cada chamador recebe a sua copia."""
    chave = Path(raiz).resolve()
    if chave not in _RESULTADO:
        _RESULTADO[chave] = VERIFICAR(chave)
    return copy.deepcopy(_RESULTADO[chave])
