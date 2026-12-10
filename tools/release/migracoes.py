"""KAM-328, critério 7 — cada migração diz se é `expand`, `contract` ou `expand-only`.

A regra (`db/migrations/README.md`, «A fase de cada revisão»): cada revisão
`db/migrations/versions/NNNN_*.py` declara, ao nível do módulo, `fase = "expand"`,
`"contract"` ou `"expand-only"`. As três exigem um `downgrade()` com corpo — não só
`pass`, `...` ou `raise` —, porque o `down` é o que o gate 8 desce e testa: o ciclo
dele vai até `base`. A `expand-only` exige-o desde o KAM-336, por decisão do fundador
de 2026-12-10 («(i) downgrade com corpo (rec.)»): sem `downgrade()`, ou só com `pass`,
o gate 8 parte (medido no ensaio do KAM-336), e a `expand-only` fica como marca de
intenção para quem lê.

Lê-se pelo `ast`, sem importar: importar uma revisão corre o código dela, e o
`alembic.op` só existe dentro de um contexto de migração. Um ficheiro que o `ast` não
lê é achado, e não «nada a dizer».

KAM-336: a `fase` exige-se às revisões que a árvore acrescenta face a uma base
(`git diff --diff-filter=A <base>...HEAD`), e não a partir de um número. As que já
existiam não se reescrevem: uma revisão aplicada que mudasse de texto desalinhava o
ficheiro do que já correu nas bases. Sem base não se sabe o que é novo, e uma base que
o `git` não resolve é erro, nunca «0 revisões novas».
"""

from __future__ import annotations

import ast
import re
import subprocess
from pathlib import Path

FASES = ("expand", "contract", "expand-only")

PASTA = "db/migrations/versions"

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


def novas(raiz: Path, base: str) -> set[str]:
    """Os nomes das revisões que `HEAD` acrescenta face a `base`.

    `ValueError` se a base não se resolve ou não tem antepassado comum com `HEAD`.
    """
    def _git(*argumentos: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", "-C", str(raiz), *argumentos],
            capture_output=True, text=True, encoding="utf-8", check=False,
        )

    # Uma base que comece por `-` o git lia como opção.
    resolvida = None if not base or base.startswith("-") else _git(
        "rev-parse", "--verify", "--quiet", f"{base}^{{commit}}"
    )
    if resolvida is None or resolvida.returncode != 0:
        raise ValueError(f"a base {base!r} não se resolve num commit")
    # `--no-renames`: uma revisão nova parecida com uma apagada sairia como R, e não como A.
    # `-z`: sem ele o git cita um nome fora do ASCII (`core.quotepath`), e a revisão escapava.
    diff = _git(
        "diff", "--name-only", "-z", "--no-renames", "--diff-filter=A",
        f"{resolvida.stdout.strip()}...HEAD", "--", PASTA,
    )
    if diff.returncode != 0:
        raise ValueError(f"git diff contra a base {base!r} falhou: {diff.stderr.strip()}")
    prefixo = PASTA + "/"
    return {
        caminho[len(prefixo):]
        for caminho in diff.stdout.split("\0")
        if caminho.startswith(prefixo) and "/" not in caminho[len(prefixo):]
    }


def verificar(raiz: Path, base: str) -> list[str]:
    """Os achados das revisões de `raiz`; vazia se todas estão conformes.

    O nome e a leitura pelo `ast` confirmam-se em todas; a `fase`, só nas que a
    árvore acrescenta face a `base` (`novas`).
    """
    pasta = raiz / PASTA
    if not pasta.is_dir():
        return [f"{pasta.as_posix()}: o directório das revisões não existe"]
    acrescentadas = novas(raiz, base)
    achados: list[str] = []
    for ficheiro in sorted(pasta.glob("*.py")):
        nome = f"{PASTA}/{ficheiro.name}"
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
        if ficheiro.name not in acrescentadas:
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
        if not _downgrade_com_corpo(arvore):
            achados.append(
                f"{nome}: a fase {fase} exige um downgrade() que não seja só pass, ... ou raise"
            )
    return achados
