"""Hook PreToolUse (Edit, Write, MultiEdit) dos padroes partilhados P1 e P3 (ADR-L015, KAM-350).

Le do stdin o JSON que o Claude Code entrega ao hook e olha so para o texto que a
edicao *acrescenta*:

- P1: um `sha256` a derivar um id de um campo `*_seq` ou de `estado.get(...)`.
  O id deriva de uma semente imutavel, pelo `id_estavel` (o caso: o `handoff_id`
  do vendedor, `sha256(thread_id:handoff_seq)`).
- P3: uma constante `MSG_*` ou `TEXTO_*` nova num ficheiro de codigo. O texto ao
  cliente vive no catalogo de fonte unica.

Enquanto o componente do padrao nao existir (o `id_estavel` da linguagem do
ficheiro, ou o catalogo), o hook so avisa: o aviso chega ao agente e ao
utilizador, e a edicao segue pelo caminho normal das permissoes. Quando o
componente existir, recusa. O hook nunca autoriza nada: nao devolve `allow`.

Uma entrada que nao se le deixa passar com aviso no stderr: um hook partido nao
pode parar todas as edicoes do projecto.

Uso: python .claude/hooks/padroes_e8.py < evento.json
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

ADR = "docs/adr/ADR-L015-padroes-partilhados-do-fluxo-do-cliente.md"

# Onde o ADR-L015 poe os componentes; a existencia do ficheiro liga a recusa.
ID_ESTAVEL = {
    ".py": "libs/py-core/src/kamba_core/id_estavel.py",
    ".ts": "packages/core-ts/src/id_estavel/index.ts",
}
CATALOGO_FONTE = "canon/textos-ao-cliente.yaml"
# Os ficheiros que o gerador do catalogo escreve: definem as constantes por direito.
CATALOGO_GERADOS = (
    "libs/py-core/src/kamba_core/textos/catalogo.py",
    "packages/core-ts/src/textos/catalogo.ts",
)

EXTENSOES = {".py", ".ts", ".tsx", ".js", ".mjs", ".cjs"}
# So chamadas: um `sha256(thread_id:handoff_seq)` numa docstring descreve, nao deriva.
SHA256 = re.compile(r"hashlib\.sha256\s*\(|createHash\(\s*['\"]sha256['\"]")
# O contador nomeia-se primeiro: diz mais ao agente do que o `estado.get(` que o le.
CONTADOR = (re.compile(r"\w+_seq\b"), re.compile(r"\bestado\.get\s*\("))
CONSTANTE = re.compile(
    r"^\s*(?:export\s+)?(?:(?:const|let|var)\s+)?((?:MSG|TEXTO)_[A-Z0-9_]+)\s*(?::[^=\n]+)?=(?!=)",
    re.MULTILINE,
)
JANELA = 5  # linhas antes e depois do sha256: a semente costuma montar-se na linha de cima


def _raiz() -> Path:
    return Path(os.environ.get("CLAUDE_PROJECT_DIR") or Path(__file__).resolve().parents[2])


def _relativo(caminho: str, raiz: Path) -> str:
    try:
        return Path(caminho).resolve().relative_to(raiz.resolve()).as_posix()
    except ValueError:
        return Path(caminho).as_posix()


def _e_ensaio(rel: str) -> bool:
    nome = rel.rsplit("/", 1)[-1]
    return (
        "/tests/" in f"/{rel}"
        or "/tests_" in f"/{rel}"
        or nome.startswith("test_")
        or ".test." in nome
        or ".spec." in nome
    )


def _pares(entrada: dict) -> list[tuple[str, str]]:
    """(texto antigo, texto novo) de cada troca que a ferramenta faz."""
    nome = entrada.get("tool_name")
    args = entrada.get("tool_input") or {}
    if nome == "Write":
        return [("", args.get("content") or "")]
    if nome == "Edit":
        return [(args.get("old_string") or "", args.get("new_string") or "")]
    if nome == "MultiEdit":
        return [(e.get("old_string") or "", e.get("new_string") or "") for e in args.get("edits") or []]
    return []


def _p1_linhas(texto: str) -> list[tuple[int, str, str]]:
    """(numero, linha do sha256, contador) de cada sha256 com um contador na janela."""
    linhas = texto.splitlines()
    achados = []
    for i, linha in enumerate(linhas):
        if SHA256.search(linha):
            janela = "\n".join(linhas[max(0, i - JANELA) : i + JANELA + 1])
            m = CONTADOR[0].search(janela) or CONTADOR[1].search(janela)
            if m:
                achados.append((i + 1, linha.strip(), m.group(0)))
    return achados


def _p1(pares: list[tuple[str, str]], existente: str) -> list[str]:
    # So o que a edicao acrescenta: reescrever um ficheiro com o caso antigo nao morde.
    ja = {linha for _, linha, _ in _p1_linhas(existente)}
    achados = []
    for antigo, novo in pares:
        antes = ja | {linha for _, linha, _ in _p1_linhas(antigo)}
        achados += [
            f"linha {n} do texto novo: sha256 perto de `{c}`"
            for n, linha, c in _p1_linhas(novo)
            if linha not in antes
        ]
    return achados


def _p3(pares: list[tuple[str, str]], existente: str) -> list[str]:
    ja = set(CONSTANTE.findall(existente))
    novas = []
    for antigo, novo in pares:
        antes = ja | set(CONSTANTE.findall(antigo))
        novas += [c for c in CONSTANTE.findall(novo) if c not in antes and c not in novas]
    return novas


def avaliar(entrada: dict, raiz: Path) -> tuple[str, str] | None:
    """Devolve (decisao, mensagem), com decisao `deny` ou `aviso`; None se nada morde."""
    caminho = (entrada.get("tool_input") or {}).get("file_path") or ""
    rel = _relativo(caminho, raiz)
    ext = Path(rel).suffix
    if ext not in EXTENSOES or _e_ensaio(rel) or rel.startswith(".claude/hooks/"):
        return None
    pares = _pares(entrada)
    if not pares:
        return None

    try:
        existente = (raiz / rel).read_text(encoding="utf-8") if entrada.get("tool_name") == "Write" else ""
    except OSError:
        existente = ""
    recusas, avisos = [], []

    p1 = _p1(pares, existente)
    if p1:
        comp = ID_ESTAVEL.get(".ts" if ext in {".ts", ".tsx", ".js", ".mjs", ".cjs"} else ".py")
        existe = (raiz / comp).is_file()
        texto = (
            f"P1 (id estavel): {rel} deriva um id por sha256 de um contador mutavel do estado "
            f"({'; '.join(p1)}). Um contador do checkpoint reinicia e colide com uma passagem "
            f"antiga (o handoff_id do vendedor). Usa `id_estavel(dominio, semente)` com uma "
            f"semente imutavel (o wamid ou o turn_id). Ver {ADR} §P1 e a invariante I4."
        )
        (recusas if existe else avisos).append(
            texto if existe else texto + f" Aviso apenas: `{comp}` ainda nao existe."
        )

    if rel not in CATALOGO_GERADOS:
        p3 = _p3(pares, existente)
        if p3:
            existe = (raiz / CATALOGO_FONTE).is_file()
            texto = (
                f"P3 (texto ao cliente): {rel} define {', '.join(p3)} fora do catalogo. Todo o "
                f"texto ao cliente vive em `{CATALOGO_FONTE}`, com o campo obrigatorio "
                f"`accao_seguinte`, e o Python e o TS geram-se dele. Ver {ADR} §P3."
            )
            (recusas if existe else avisos).append(
                texto if existe else texto + " Aviso apenas: o catalogo ainda nao existe."
            )

    if recusas:
        return "deny", "\n".join(recusas + avisos)
    if avisos:
        return "aviso", "\n".join(avisos)
    return None


def main() -> int:
    try:
        entrada = json.loads(sys.stdin.read() or "{}")
        resultado = avaliar(entrada, _raiz())
    except Exception as erro:  # noqa: BLE001 — um hook partido nao para o projecto
        print(f"padroes_e8: entrada ilegivel, nada verificado ({erro})", file=sys.stderr)
        return 0
    if resultado is None:
        return 0
    decisao, mensagem = resultado
    if decisao == "deny":
        saida = {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": mensagem,
            }
        }
    else:
        saida = {
            "systemMessage": mensagem,
            "hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": mensagem},
        }
    print(json.dumps(saida, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
