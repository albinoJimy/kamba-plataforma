"""`python -m pagina_publica [--root ..] gerar|check`."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import NaoSeLeu, conferir, gerar


def main(argumentos: list[str] | None = None) -> int:
    a = argparse.ArgumentParser(prog="pagina_publica", description="A página /privacidade de produção (KAM-593).")
    a.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    a.add_argument("comando", choices=("gerar", "check"))
    opcoes = a.parse_args(argumentos)
    try:
        if opcoes.comando == "gerar":
            gerar(opcoes.root)
        estado, defeitos = conferir(opcoes.root)
    except NaoSeLeu as erro:
        print(f"pagina_publica: não se conseguiu ler: {erro}", file=sys.stderr)
        return 2
    print(f"pagina_publica: {estado}")
    for defeito in defeitos:
        print(f"  - {defeito}")
    return 1 if defeitos else 0


if __name__ == "__main__":
    raise SystemExit(main())
