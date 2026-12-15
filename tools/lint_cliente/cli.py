"""Linha de comandos do `lint_cliente` (KAM-352, a E4 da estrutura anti-bloqueio).

    python -m lint_cliente --root .. check [--aviso] [ids textos palavras recusas]
    python -m lint_cliente --root .. canario

Codigos de saida, os do `lint_bloco` e do `canon_lint`: 0 conforme, 1 achados, 2 nao
se conseguiu verificar. Com `--aviso` imprime os achados e sai 0, tambem quando nao
consegue ler: e a semana de aviso que o fundador aprovou a 2026-12-14 («em aviso, nao
bloqueiam»). Tirar o `--aviso` do `ci-3c` e decisao dele.

O `canario` corre cada verificacao sobre o defeito que a abriu, escrito a mao, e sai 1
se alguma nao o apanhar: uma verificacao que nao morde passa sempre.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from kamba_yaml import load

from lint_cliente import fontes, ids, palavras, recusas, textos

VERIFICACOES = ("ids", "textos", "palavras", "recusas")


def correr(nome: str, raiz: Path, arvore: dict[str, str]) -> list[str]:
    if nome == "textos":
        return textos.verificar(textos.ler_registo(raiz), arvore)
    return {"ids": ids, "palavras": palavras, "recusas": recusas}[nome].verificar(arvore)


def canario() -> list[str]:
    """As verificacoes que nao morderam o seu canario (vazio: todas morderam)."""
    mordidas = {
        "ids": (ids.verificar(ids.CANARIO), ids.CANARIO_ESPERADO),
        "textos": (textos.verificar(load(textos.CANARIO_REGISTO), textos.CANARIO), textos.CANARIO_ESPERADO),
        "palavras": (palavras.verificar(palavras.CANARIO), palavras.CANARIO_ESPERADO),
        "recusas": (recusas.verificar(recusas.CANARIO), recusas.CANARIO_ESPERADO),
    }
    return [f"{n}: {len(a)} achado(s), esperados {e}" for n, (a, e) in mordidas.items() if len(a) != e]


def main(argv: list[str] | None = None) -> int:
    analisador = argparse.ArgumentParser(prog="lint_cliente", description=__doc__.splitlines()[0])
    analisador.add_argument("--root", type=Path, default=Path("."))
    sub = analisador.add_subparsers(dest="comando", required=True)
    check = sub.add_parser("check", help="as quatro verificacoes sobre a arvore")
    check.add_argument("--aviso", action="store_true", help="imprime os achados e sai 0 (a semana de aviso)")
    check.add_argument("so", nargs="*", help=f"so estas, de {VERIFICACOES} (omissao: todas)")
    sub.add_parser("canario", help="prova que cada verificacao morde")
    opcoes = analisador.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):  # a consola daqui e cp1252, e os achados levam acentos
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    if opcoes.comando == "canario":
        falhas = canario()
        for linha in falhas:
            print(f"  - {linha}")
        print(f"lint_cliente canario: {'FALHOU' if falhas else 'as quatro mordem'}")
        return 1 if falhas else 0

    if set(opcoes.so) - set(VERIFICACOES):
        analisador.error(f"verificacao desconhecida: {sorted(set(opcoes.so) - set(VERIFICACOES))}")
    raiz = opcoes.root.resolve()
    try:
        arvore = fontes.do_produto(raiz)
        por_verificacao = {n: correr(n, raiz, arvore) for n in (opcoes.so or VERIFICACOES)}
    except Exception as erro:  # noqa: BLE001 — qualquer falha e «nao verificado» (2), nunca verde
        print(f"lint_cliente: nao se conseguiu verificar: {erro}")
        return 0 if opcoes.aviso else 2
    total = 0
    for nome, achados in por_verificacao.items():
        for linha in achados:
            print(f"  - [{nome}] {linha}")
        print(f"lint_cliente {nome}: {len(achados)} achado(s)")
        total += len(achados)
    print(f"lint_cliente (E4): {total} achado(s){' — AVISO, nao bloqueia' if opcoes.aviso and total else ''}")
    return 0 if opcoes.aviso or not total else 1
