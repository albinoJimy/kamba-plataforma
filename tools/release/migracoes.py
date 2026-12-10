"""KAM-328, critério 7 — cada migração diz se é `expand`, `contract` ou `expand-only`.

A regra (`db/migrations/README.md`, «A fase de cada revisão»): cada revisão
`db/migrations/versions/NNNN_*.py` declara, ao nível do módulo, `fase = "expand"`,
`"contract"` ou `"expand-only"`. As duas primeiras exigem um `downgrade()` com corpo
— não só `pass`, `...` ou `raise` —, porque o `down` é o que o gate 8 desce e testa.

Lê-se pelo `ast`, sem importar: importar uma revisão corre o código dela, e o
`alembic.op` só existe dentro de um contexto de migração. Um ficheiro que o `ast` não
lê é achado, e não «nada a dizer».
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

FASES = ("expand", "contract", "expand-only")
COM_DOWN = ("expand", "contract")

# shortcut: as revisões até à 0101 (as que a main tinha a 2026-12-10; a 0101, do KAM-248, fundiu
# antes desta regra e entrou na integração) ficam sem `fase`,
# porque as revisões que já existem não se reescrevem; revê-se se alguma delas voltar a
# ser editada, ou se se decidir classificá-las num ticket próprio.
DISPENSADAS_ATE = 101

_REVISAO = re.compile(r"^(\d{4,})_.+\.py$")


def _fase(arvore: ast.Module) -> ast.expr | None:
    valor = None
    for no in arvore.body:
        if isinstance(no, ast.Assign) and any(
            isinstance(alvo, ast.Name) and alvo.id == "fase" for alvo in no.targets
        ):
            valor = no.value
        elif (
            isinstance(no, ast.AnnAssign)
            and isinstance(no.target, ast.Name)
            and no.target.id == "fase"
        ):
            valor = no.value
    return valor


def _so_vazio(instrucao: ast.stmt) -> bool:
    if isinstance(instrucao, (ast.Pass, ast.Raise)):
        return True
    # `...` e a docstring são expressões constantes soltas: não fazem nada.
    return isinstance(instrucao, ast.Expr) and isinstance(instrucao.value, ast.Constant)


def _downgrade_com_corpo(arvore: ast.Module) -> bool:
    for no in arvore.body:
        if isinstance(no, (ast.FunctionDef, ast.AsyncFunctionDef)) and no.name == "downgrade":
            return not all(_so_vazio(instrucao) for instrucao in no.body)
    return False


def verificar(raiz: Path) -> list[str]:
    """Os achados das revisões de `raiz`; vazia se todas estão conformes."""
    pasta = raiz / "db" / "migrations" / "versions"
    if not pasta.is_dir():
        return [f"{pasta.as_posix()}: o directório das revisões não existe"]
    achados: list[str] = []
    for ficheiro in sorted(pasta.glob("*.py")):
        nome = f"db/migrations/versions/{ficheiro.name}"
        correspondencia = _REVISAO.match(ficheiro.name)
        if correspondencia is None:
            # O Alembic carrega todo o .py da pasta: um nome fora do padrão escapava à regra.
            achados.append(f"{nome}: o nome não segue NNNN_<descrição>.py")
            continue
        try:
            arvore = ast.parse(ficheiro.read_bytes(), filename=nome)
        except (SyntaxError, ValueError) as erro:
            achados.append(f"{nome}: o ast não o lê ({erro.__class__.__name__}: {erro})")
            continue
        if int(correspondencia.group(1)) <= DISPENSADAS_ATE:
            continue
        valor = _fase(arvore)
        if valor is None:
            achados.append(f'{nome}: falta `fase = "expand"`, `"contract"` ou `"expand-only"`')
            continue
        fase = valor.value if isinstance(valor, ast.Constant) else None
        if fase not in FASES:
            achados.append(
                f"{nome}: `fase` tem de ser um literal entre {', '.join(FASES)}, "
                f"e é {ast.unparse(valor)}"
            )
            continue
        if fase in COM_DOWN and not _downgrade_com_corpo(arvore):
            achados.append(
                f"{nome}: a fase {fase} exige um downgrade() que não seja só pass, ... ou raise"
            )
    return achados
