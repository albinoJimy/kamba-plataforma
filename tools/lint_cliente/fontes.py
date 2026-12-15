"""O que as quatro verificacoes leem: o codigo do produto, e as constantes de texto dele.

Cada verificacao recebe as fontes como `{caminho relativo: texto}`, e nao le o disco
sozinha: o canario passa-lhe uma arvore escrita a mao, e o repositorio passa-lhe o
`git ls-files` (a metrica que le o disco ve os worktrees irmaos).
"""

from __future__ import annotations

import ast
import re
import subprocess
from pathlib import Path

#: O codigo que fala com o cliente ou com outro servico. `tools/` e `db/` nao.
PRODUTO = ("packages/", "services/", "libs/")
EXT_PY = {".py"}
EXT_TS = {".ts", ".tsx", ".js", ".mjs", ".cjs"}
#: Textos ao lojista, e nao ao cliente: ficam fora do registo ate o fundador decidir
#: se entram (ADR-L015 §P3).
DO_DONO = ("/verticais/dono/", "/kamba_agr/dono/")


def e_ensaio(rel: str) -> bool:
    """O mesmo criterio do hook `padroes_e8.py`: os ensaios nao sao produto."""
    nome = rel.rsplit("/", 1)[-1]
    return (
        "/tests/" in f"/{rel}"
        or "/tests_" in f"/{rel}"
        or "/dist/" in f"/{rel}"
        or nome.startswith("test_")
        or ".test." in nome
        or ".spec." in nome
        or nome.endswith(".d.ts")
    )


def do_produto(raiz: Path) -> dict[str, str]:
    """`{rel: texto}` de cada ficheiro de codigo do produto seguido pelo git."""
    seguidos = subprocess.run(
        ["git", "ls-files", *PRODUTO], cwd=raiz, capture_output=True, text=True, check=True
    ).stdout.split()
    return {
        rel: (raiz / rel).read_text(encoding="utf-8", errors="replace")
        for rel in seguidos
        if Path(rel).suffix in EXT_PY | EXT_TS and not e_ensaio(rel) and (raiz / rel).is_file()
    }


def linha_de(texto: str, posicao: int) -> int:
    return texto.count("\n", 0, posicao) + 1


# --- Python ------------------------------------------------------------------


def arvore(rel: str, texto: str) -> ast.AST | None:
    try:
        return ast.parse(texto, filename=rel)
    except SyntaxError:
        return None


def constantes_py(texto: str, rel: str = "<py>") -> dict[str, tuple[int, object]]:
    """`{nome: (linha, valor)}` das atribuicoes de topo com um literal (texto, lista, mapa)."""
    raiz = arvore(rel, texto)
    if raiz is None:
        return {}
    achadas: dict[str, tuple[int, object]] = {}
    for no in getattr(raiz, "body", []):
        if isinstance(no, ast.Assign) and len(no.targets) == 1:
            alvo, valor = no.targets[0], no.value
        elif isinstance(no, ast.AnnAssign) and no.value is not None:
            alvo, valor = no.target, no.value
        else:
            continue
        if not isinstance(alvo, ast.Name):
            continue
        try:
            lido = ast.literal_eval(valor)
        except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
            # `re.compile("...")` e `frozenset({...})`: guarda-se o primeiro literal de dentro.
            lido = _primeiro_literal(valor)
            if lido is None:
                continue
        achadas[alvo.id] = (no.lineno, lido)
    return achadas


def _primeiro_literal(valor: ast.AST) -> object | None:
    if isinstance(valor, ast.Call) and valor.args:
        try:
            return ast.literal_eval(valor.args[0])
        except (ValueError, TypeError, SyntaxError):
            return None
    return None


# --- TypeScript ---------------------------------------------------------------

_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "\\": "\\", "'": "'", '"': '"', "`": "`"}


class NaoLiteral(ValueError):
    """A expressao nao e so literais de texto (tem `${}`, uma chamada, um nome)."""


class _Leitor:
    """Um leitor minimo de expressoes TS feitas so de literais.

    Aceita `"a"`, `'a'`, `` `a` `` sem `${`, a soma deles com `+`, uma lista
    `[ ... ]` de literais, um objecto `{ chave: literal, ... }`, e o `.join("x")`
    de uma lista, com comentarios pelo meio. Tudo o resto e `NaoLiteral`: um texto
    que se monta em tempo de execucao nao se compara com o registo.
    """

    def __init__(self, texto: str, i: int) -> None:
        self.t, self.i = texto, i

    def _espaco(self) -> None:
        while self.i < len(self.t):
            if self.t[self.i].isspace():
                self.i += 1
            elif self.t.startswith("//", self.i):
                fim = self.t.find("\n", self.i)
                self.i = len(self.t) if fim == -1 else fim
            elif self.t.startswith("/*", self.i):
                fim = self.t.find("*/", self.i)
                if fim == -1:
                    raise NaoLiteral("comentario por fechar")
                self.i = fim + 2
            else:
                return

    def _texto(self) -> str:
        aspa = self.t[self.i]
        self.i += 1
        partes: list[str] = []
        while self.i < len(self.t):
            c = self.t[self.i]
            if c == "\\":
                seguinte = self.t[self.i + 1 : self.i + 2]
                if seguinte == "u":
                    partes.append(chr(int(self.t[self.i + 2 : self.i + 6], 16)))
                    self.i += 6
                    continue
                if seguinte == "\n":  # continuacao de linha
                    self.i += 2
                    continue
                partes.append(_ESCAPES.get(seguinte, seguinte))
                self.i += 2
                continue
            if c == aspa:
                self.i += 1
                return "".join(partes)
            if aspa == "`" and self.t.startswith("${", self.i):
                raise NaoLiteral("template com ${}")
            if c == "\n" and aspa != "`":
                raise NaoLiteral("texto partido")
            partes.append(c)
            self.i += 1
        raise NaoLiteral("texto por fechar")

    def _chave(self) -> str:
        if self.t[self.i] in "\"'`":
            return self._texto()
        m = re.compile(r"[\w$]+").match(self.t, self.i)
        if not m:
            raise NaoLiteral("chave")
        self.i = m.end()
        return m.group(0)

    def valor(self) -> object:
        self._espaco()
        if self.i >= len(self.t):
            raise NaoLiteral("fim")
        c = self.t[self.i]
        if c in "\"'`":
            lido: object = self._texto()
        elif c == "[":
            self.i += 1
            itens: list[object] = []
            while True:
                self._espaco()
                if self.t[self.i] == "]":
                    self.i += 1
                    break
                itens.append(self.valor())
                self._espaco()
                if self.t[self.i] == ",":
                    self.i += 1
            lido = itens
        elif c == "{":
            self.i += 1
            mapa: dict[str, object] = {}
            while True:
                self._espaco()
                if self.t[self.i] == "}":
                    self.i += 1
                    break
                chave = self._chave()
                self._espaco()
                if self.t[self.i] != ":":
                    raise NaoLiteral("objecto sem `:`")
                self.i += 1
                mapa[chave] = self.valor()
                self._espaco()
                if self.t[self.i] == ",":
                    self.i += 1
            lido = mapa
        else:
            raise NaoLiteral(f"nao e literal: {self.t[self.i:self.i + 20]!r}")
        return self._sufixos(lido)

    def _sufixos(self, lido: object) -> object:
        while True:
            self._espaco()
            if self.t.startswith("as const", self.i):
                self.i += len("as const")
            elif isinstance(lido, str) and self.t.startswith("+", self.i):
                self.i += 1
                outro = self.valor()
                if not isinstance(outro, str):
                    raise NaoLiteral("soma com nao-texto")
                return lido + outro
            elif isinstance(lido, list) and re.compile(r"\.join\s*\(").match(self.t, self.i):
                self.i = self.t.index("(", self.i) + 1
                separador = self.valor()
                self._espaco()
                if not isinstance(separador, str) or self.t[self.i] != ")":
                    raise NaoLiteral("join")
                self.i += 1
                lido = separador.join(str(x) for x in lido)
            else:
                return lido


_DECLARACAO_TS = re.compile(
    r"^[ \t]*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^=\n]+)?=(?!=)", re.MULTILINE
)


def constantes_ts(texto: str) -> dict[str, tuple[int, object]]:
    """`{nome: (linha, valor)}` das declaracoes cujo valor e so literais."""
    achadas: dict[str, tuple[int, object]] = {}
    for m in _DECLARACAO_TS.finditer(texto):
        try:
            valor = _Leitor(texto, m.end()).valor()
        except (NaoLiteral, IndexError, ValueError):
            continue
        achadas.setdefault(m.group(1), (linha_de(texto, m.start(1)), valor))
    return achadas


def constantes(rel: str, texto: str) -> dict[str, tuple[int, object]]:
    return constantes_py(texto, rel) if rel.endswith(".py") else constantes_ts(texto)
