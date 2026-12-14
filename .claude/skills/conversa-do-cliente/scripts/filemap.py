"""Gera o FILEMAP.md da skill conversa-do-cliente (P9 do ADR-L015, KAM-345).

Lista, por superficie do fluxo do cliente, os ficheiros de codigo que o git segue
(fora dos ensaios) e a primeira linha do comentario ou docstring de cada um. Le o
`git ls-files`, nao o disco: os worktrees irmaos e os gerados nao entram.

    python .claude/skills/conversa-do-cliente/scripts/filemap.py          # escreve
    python .claude/skills/conversa-do-cliente/scripts/filemap.py --check  # 0 igual, 1 diverge
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[4]
SAIDA = Path(__file__).resolve().parents[1] / "FILEMAP.md"

# As mesmas superficies do G3 (`tools/lint_backlog/staging.py`) e da estacao «jornada do
# cliente», que chegam com o PR da estrutura anti-bloqueio (por fundir a 2026-12-14).
SUPERFICIES = (
    ("CHR (entrada da mensagem)", "packages/core-ts/src/chr/"),
    ("Consentimento e PARAR", "packages/core-ts/src/consentimento/"),
    ("Modos da conversa", "packages/core-ts/src/modos/"),
    ("HND (passagem a humano)", "packages/core-ts/src/hnd/"),
    ("Outbound (envio)", "packages/core-ts/src/outbound/"),
    ("Resposta", "packages/core-ts/src/resposta/"),
    ("Worker do canal", "services/worker-canal/src/"),
    ("AGR: turno e grafos", "services/agr/src/kamba_agr/turno.py"),
    ("AGR: turno e grafos", "services/agr/src/kamba_agr/grafos.py"),
    ("AGR: verticais (nos)", "services/agr/src/kamba_agr/verticais/"),
    ("AGR: dono", "services/agr/src/kamba_agr/dono/"),
    ("AGR: concierge", "services/agr/src/kamba_agr/concierge/"),
    ("AGR: handoff", "services/agr/src/kamba_agr/handoff/"),
)
EXTENSOES = {".py", ".ts"}


def _e_ensaio(rel: str) -> bool:
    nome = rel.rsplit("/", 1)[-1]
    return "/tests" in rel or nome.startswith("test_") or ".test." in nome


def resumo(texto: str) -> str:
    """A primeira linha com letras do comentario ou docstring de topo."""
    for linha in texto.splitlines()[:15]:
        crua = linha.strip()
        if crua.startswith(("import ", "from ", "export ", "const ", "def ", "class ")):
            return ""
        for marca in ('"""', "'''", "/**", "/*", "*/", "*", "//", "#"):
            crua = crua.removeprefix(marca).removesuffix(marca).strip()
        if re.search(r"\w", crua):
            return crua.replace("|", "\\|")[:140]
    return ""


def ficheiros() -> list[str]:
    saida = subprocess.run(
        ["git", "ls-files", "--", *{c for _, c in SUPERFICIES}],
        cwd=RAIZ, capture_output=True, text=True, check=True,
    ).stdout
    return sorted(f for f in saida.split() if Path(f).suffix in EXTENSOES and not _e_ensaio(f))


def gerar() -> str:
    todos = ficheiros()
    linhas = [
        "# FILEMAP — o código do fluxo do cliente",
        "",
        "Gerado por `scripts/filemap.py` a partir do `git ls-files`; não se edita à mão.",
        "Regenera-se com `python .claude/skills/conversa-do-cliente/scripts/filemap.py`.",
        "Ensaios fora. A descrição é a primeira linha do comentário de topo de cada ficheiro.",
    ]
    vistos: set[str] = set()
    for nome in dict.fromkeys(n for n, _ in SUPERFICIES):
        caminhos = [c for n, c in SUPERFICIES if n == nome]
        deles = [f for f in todos if any(f.startswith(c) for c in caminhos) and f not in vistos]
        vistos.update(deles)
        linhas += ["", f"## {nome}", "", "| Ficheiro | Descrição |", "|---|---|"]
        for f in deles:
            try:
                desc = resumo((RAIZ / f).read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError):
                desc = ""
            linhas.append(f"| `{f}` | {desc} |")
    return "\n".join(linhas) + "\n"


def main(argv: list[str]) -> int:
    novo = gerar()
    if "--check" in argv:
        actual = SAIDA.read_text(encoding="utf-8") if SAIDA.exists() else ""
        if actual != novo:
            print("FILEMAP.md diverge da arvore: regenera com scripts/filemap.py", file=sys.stderr)
            return 1
        return 0
    SAIDA.write_text(novo, encoding="utf-8", newline="\n")
    print(f"escrito {SAIDA.relative_to(RAIZ).as_posix()}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
