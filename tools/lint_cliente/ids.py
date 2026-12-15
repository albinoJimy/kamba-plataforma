"""Verificacao 1 — nenhum id deriva de um contador mutavel (padrao P1, invariante I4).

A I4 do KAM-346 (`services/agr/tests/test_invariantes_do_cliente.py`) afirma-o em ensaio,
so no AGR e so para o `sha256` de uma funcao que le um `*_seq` do estado. Aqui
generaliza-se a todo o codigo do produto, nas duas linguagens, e a qualquer derivacao:
`hashlib.*`, `uuid5`, `createHash`, e o proprio `id_estavel` com um contador na semente
(o mutante do `handoff_id` que o gate 8 ja guarda, `db/mutacoes.py`).

**Python, pelo `ast`, e mais estreito do que o hook `padroes_e8.py`:** so conta um contador
que *entra* na chamada — um argumento, ou um nome local atribuido a partir dele —, e nao
um que esteja a cinco linhas. O literal `"turn_seq:"` do `primeiro_ordinal` e o `turn_id`
lido do estado no classificador, os dois falsos alarmes do hook, nao contam aqui.

**TypeScript, por linhas**, com a janela de cinco do hook: o TS nao tem `ast` na
biblioteca padrao, e esta ferramenta corre antes de qualquer instalacao.
"""

from __future__ import annotations

import ast
import re

from lint_cliente import fontes

CODIGO = "id_de_contador"
#: Um contador do *checkpoint*: `turn_seq`, `handoff_seq`, `turnSeq`.
CONTADOR = re.compile(r"(?:^|_)seq$|[a-z]Seq$")
#: As derivacoes de id em Python, alem de tudo o que se chama no `hashlib`.
DERIVA_PY = {"sha256", "sha1", "md5", "blake2b", "uuid5", "id_estavel"}
DERIVA_TS = re.compile(r"createHash\s*\(|\bidEstavel\s*\(|\bid_estavel\s*\(|\buuidv5\s*\(")
CONTADOR_TS = re.compile(r"\b\w+_seq\b|\b\w*[a-z]Seq\b")
COMENTARIO_TS = re.compile(r"^\s*(?://|\*|/\*)")
JANELA = 5


def _deriva(no: ast.Call) -> bool:
    f = no.func
    if isinstance(f, ast.Attribute):
        return (isinstance(f.value, ast.Name) and f.value.id == "hashlib") or f.attr in DERIVA_PY
    return isinstance(f, ast.Name) and f.id in DERIVA_PY


def _chave(no: ast.AST) -> str | None:
    """`x.get("k")`, `x["k"]` ou `x.k`: devolve `k`."""
    if isinstance(no, ast.Call) and isinstance(no.func, ast.Attribute) and no.func.attr == "get":
        if no.args and isinstance(no.args[0], ast.Constant) and isinstance(no.args[0].value, str):
            return no.args[0].value
    if isinstance(no, ast.Subscript) and isinstance(no.slice, ast.Constant) and isinstance(no.slice.value, str):
        return no.slice.value
    if isinstance(no, ast.Attribute):
        return no.attr
    return None


def _locais(ambito: ast.AST) -> dict[str, list[ast.AST]]:
    atribuidos: dict[str, list[ast.AST]] = {}
    for no in ast.walk(ambito):
        if isinstance(no, ast.Assign):
            for alvo in no.targets:
                if isinstance(alvo, ast.Name):
                    atribuidos.setdefault(alvo.id, []).append(no.value)
        elif isinstance(no, (ast.AnnAssign, ast.AugAssign)) and isinstance(no.target, ast.Name) and no.value:
            atribuidos.setdefault(no.target.id, []).append(no.value)
    return atribuidos


def _contador(no: ast.AST, locais: dict[str, list[ast.AST]], vistos: set[str]) -> str | None:
    """O primeiro contador que entra em `no`, seguindo os nomes locais."""
    for filho in ast.walk(no):
        chave = _chave(filho)
        if chave and CONTADOR.search(chave):
            return chave
        if isinstance(filho, ast.Name):
            if CONTADOR.search(filho.id):
                return filho.id
            if filho.id in locais and filho.id not in vistos:
                vistos.add(filho.id)
                for valor in locais[filho.id]:
                    achado = _contador(valor, locais, vistos)
                    if achado:
                        return achado
    return None


def _python(rel: str, texto: str) -> list[str]:
    raiz = fontes.arvore(rel, texto)
    if raiz is None:
        return []
    achados: dict[int, str] = {}
    ambitos = [raiz, *(n for n in ast.walk(raiz) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))]
    for ambito in ambitos:
        locais = _locais(ambito) if ambito is not raiz else {}
        # O parametro `turn_seq` de uma funcao conta como contador pelo nome.
        for no in ast.walk(ambito):
            if not (isinstance(no, ast.Call) and _deriva(no)) or no.lineno in achados:
                continue
            for arg in [*no.args, *(k.value for k in no.keywords)]:
                contador = _contador(arg, locais, set())
                if contador:
                    achados[no.lineno] = f"{rel}:{no.lineno} {CODIGO}: `{ast.unparse(no.func)}` deriva um id de `{contador}`"
                    break
    return [achados[n] for n in sorted(achados)]


def _typescript(rel: str, texto: str) -> list[str]:
    linhas = texto.splitlines()
    achados = []
    for i, linha in enumerate(linhas):
        if COMENTARIO_TS.match(linha) or not DERIVA_TS.search(linha):
            continue
        janela = [x for x in linhas[max(0, i - JANELA) : i + JANELA + 1] if not COMENTARIO_TS.match(x)]
        m = CONTADOR_TS.search("\n".join(janela))
        if m:
            achados.append(f"{rel}:{i + 1} {CODIGO}: hash perto de `{m.group(0)}`")
    return achados


def verificar(arvore: dict[str, str]) -> list[str]:
    achados: list[str] = []
    for rel in sorted(arvore):
        if rel.endswith(".py"):
            achados += _python(rel, arvore[rel])
        elif rel.endswith(tuple(fontes.EXT_TS)):
            achados += _typescript(rel, arvore[rel])
    return achados


#: O canario: o defeito do KAM-333 nas duas linguagens, e a semente estavel ao lado.
#: O primeiro e o `_CANARIO` da I4 (`test_invariantes_do_cliente.py`), tal e qual.
CANARIO = {
    "services/agr/src/canario.py": '''
import hashlib
def _id(estado):
    return hashlib.sha256(f"{estado['thread_id']}:{estado.get('x_seq') or 0}".encode()).hexdigest()
def no(estado):
    return {"x_seq": int(estado.get("x_seq") or 0) + 1}
''',
    "services/agr/src/canario_estavel.py": '''
from kamba_core.id_estavel import id_estavel
def _id(estado):
    return id_estavel("handoff", f"{estado['thread_id']}:{estado['turn_id']}")
''',
    "packages/core-ts/src/canario.ts": """
const semente = `${estado.threadId}:${estado.handoffSeq}`;
export const id = createHash("sha256").update(semente).digest("hex");
""",
}
CANARIO_ESPERADO = 2
