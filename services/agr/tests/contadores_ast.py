"""Os contadores do *checkpoint* que entram num id de idempotencia (KAM-345, I4).

Le a fonte do AGR pelo `ast`, pela razao do `politica_ast.py`: a resposta do
codigo **escrito**, sem importar nada.

Um contador `<nome>_seq` entra num id quando uma funcao que chama
`hashlib.sha256` le `estado.get("<nome>_seq")` ou `estado["<nome>_seq"]`. Dois
defeitos medidos em staging vieram dai: o `turn_seq` (KAM-114) e o `handoff_seq`
(KAM-333) nasciam no `estado_inicial`, voltavam a zero em cada turno, e o id do
segundo pedido era o do primeiro.

A segunda metade da invariante e a **semente**: um contador cujo primeiro valor e
uma constante (`estado.get("x_seq") or 0`) volta a dar os mesmos ids depois de a
retencao apagar o *checkpoint*, e colide com as linhas que ficaram na base. O
`turn_seq` tem semente desde o KAM-291 (`primeiro_ordinal`, a partir do
`turn_id`); `escritas_sem_semente` devolve os que nao tem.
"""

from __future__ import annotations

import ast
from collections.abc import Iterable
from pathlib import Path

FONTE = Path(__file__).resolve().parents[1] / "src" / "kamba_agr"


def _chave_lida(no: ast.AST) -> str | None:
    """`x.get("k")` ou `x["k"]`, com `k` constante: devolve `k`."""
    if (
        isinstance(no, ast.Call)
        and isinstance(no.func, ast.Attribute)
        and no.func.attr == "get"
        and no.args
        and isinstance(no.args[0], ast.Constant)
        and isinstance(no.args[0].value, str)
    ):
        return no.args[0].value
    if (
        isinstance(no, ast.Subscript)
        and isinstance(no.slice, ast.Constant)
        and isinstance(no.slice.value, str)
    ):
        return no.slice.value
    return None


def _chama_sha256(funcao: ast.AST) -> bool:
    return any(
        isinstance(no, ast.Call)
        and isinstance(no.func, ast.Attribute)
        and no.func.attr == "sha256"
        for no in ast.walk(funcao)
    )


def _arvores(fontes: Iterable[tuple[str, str]]) -> list[tuple[str, ast.AST]]:
    return [(nome, ast.parse(texto, filename=nome)) for nome, texto in fontes]


def fontes_do_agr() -> list[tuple[str, str]]:
    return [
        (p.relative_to(FONTE).as_posix(), p.read_text(encoding="utf-8"))
        for p in sorted(FONTE.rglob("*.py"))
    ]


def contadores_de_ids(fontes: Iterable[tuple[str, str]] | None = None) -> set[str]:
    """Os `*_seq` lidos dentro de uma funcao que deriva um id por `sha256`."""
    achados: set[str] = set()
    for _, arvore in _arvores(fontes_do_agr() if fontes is None else fontes):
        for funcao in ast.walk(arvore):
            if not isinstance(funcao, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if not _chama_sha256(funcao):
                continue
            for no in ast.walk(funcao):
                chave = _chave_lida(no)
                if chave and chave.endswith("_seq"):
                    achados.add(chave)
    return achados


def _sem_semente(valor: ast.AST, chave: str) -> bool:
    """O valor escrito contem `<leitura de chave> or <constante>`."""
    return any(
        isinstance(no, ast.BoolOp)
        and isinstance(no.op, ast.Or)
        and _chave_lida(no.values[0]) == chave
        and all(isinstance(v, ast.Constant) for v in no.values[1:])
        for no in ast.walk(valor)
    )


def escritas_sem_semente(
    chaves: set[str], fontes: Iterable[tuple[str, str]] | None = None
) -> list[str]:
    """`ficheiro:linha chave` de cada escrita de um contador que recomeca numa constante."""
    achados: list[str] = []
    for nome, arvore in _arvores(fontes_do_agr() if fontes is None else fontes):
        for no in ast.walk(arvore):
            pares: list[tuple[str | None, ast.AST]] = []
            if isinstance(no, ast.Dict):
                pares = [
                    (k.value if isinstance(k, ast.Constant) else None, v)
                    for k, v in zip(no.keys, no.values)
                ]
            elif isinstance(no, ast.Assign):
                pares = [(_chave_lida(alvo), no.value) for alvo in no.targets]
            for chave, valor in pares:
                if chave in chaves and _sem_semente(valor, chave):
                    achados.append(f"{nome}:{valor.lineno} {chave}")
    return sorted(achados)
