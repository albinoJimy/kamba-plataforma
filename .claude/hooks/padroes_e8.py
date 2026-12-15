"""Hook PreToolUse (Edit, Write, MultiEdit) dos padroes partilhados P1 e P3 (ADR-L015, KAM-345).

Le do stdin o JSON que o Claude Code entrega ao hook e olha so para o texto que a
edicao *acrescenta*:

- P1: um hash (`hashlib.*`, `sha256(`, `createHash(`, `uuid5(`) a derivar um id de um
  campo `*_seq` (ou `*Seq`) ou de `estado.get(...)`, a cinco linhas.
  O id deriva de uma semente imutavel, pelo `id_estavel` (o caso: o `handoff_id`
  do vendedor, `sha256(thread_id:handoff_seq)`).
- P3: uma constante `MSG_*` ou `TEXTO_*` nova num ficheiro de codigo. O texto ao
  cliente vive no catalogo de fonte unica.

Enquanto o componente do padrao nao existir (o `id_estavel` da linguagem do
ficheiro, ou o catalogo), o hook so avisa: o aviso chega ao agente e ao
utilizador, e a edicao segue pelo caminho normal das permissoes. Quando o
componente existir, recusa. O hook nunca autoriza nada: nao devolve `allow`.

Uma entrada que nao se le deixa passar com aviso no stderr: um hook partido nao
pode parar todas as edicoes do projecto. So ve o Edit, o Write e o MultiEdit: uma
escrita pelo Bash ou pelo NotebookEdit passa-lhe ao lado (ADR-L015 §P8).

Uso: python .claude/hooks/padroes_e8.py < evento.json
     python .claude/hooks/padroes_e8.py --medir   # o que morde hoje na arvore
"""

from __future__ import annotations

import json
import os
from collections import Counter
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
# Qualquer hash ou uuid5 que derive um id: `hashlib.sha256(`, `hashlib.new("sha256"`,
# `sha256(` importado, `uuid5(`, `createHash(` com qualquer aspa e algoritmo.
HASH = re.compile(r"hashlib\.\w+\s*\(|\buuid5\s*\(|createHash\s*\(", re.IGNORECASE)
# O `sha256(` sozinho so numa linha sem crase: com crase e prosa que cita a formula.
SHA256_SOLTO = re.compile(r"(?<![\w.])sha256\s*\(")
# Uma linha de comentario ou de docstring descreve, nao deriva.
COMENTARIO = re.compile(r'^\s*(?:#|//|\*|/\*|"""|\'\'\')')
# O contador nomeia-se primeiro: diz mais ao agente do que o `estado.get(` que o le.
CONTADOR = (re.compile(r"\w+_seq\b|\w+Seq\b"), re.compile(r"\bestado\.get\s*\("))
# O P1 e o P3 valem no codigo do produto; `tools/` e `db/` nao falam com o cliente.
PRODUTO = ("packages/", "services/", "libs/")
# Textos ao lojista, nao ao cliente: fora do catalogo do P3 (ADR-L015 §P3).
FORA_DO_P3 = ("/verticais/dono/", "/kamba_agr/dono/")
CONSTANTE = re.compile(
    # So com valor de texto (aspas, crase ou parentese): `TEXTO_MAXIMO = 4096` nao e texto.
    r"^\s*(?:export\s+)?(?:(?:const|let|var)\s+)?((?:MSG|TEXTO)_[A-Z0-9_]+)\s*(?::[^=\n]+)?=(?!=)\s*[\"'`(]",
    re.MULTILINE,
)
JANELA = 5  # linhas antes e depois do sha256: a semente costuma montar-se na linha de cima


def _raiz() -> Path:
    return Path(os.environ.get("CLAUDE_PROJECT_DIR") or Path(__file__).resolve().parents[2])


def _relativo(caminho: str, raiz: Path) -> tuple[str, Path]:
    """O caminho relativo e a raiz da arvore dele: um worktree em `.claude/worktrees/` e a sua."""
    try:
        rel = Path(caminho).resolve().relative_to(raiz.resolve()).as_posix()
    except ValueError:
        return Path(caminho).as_posix(), raiz
    m = re.match(r"\.claude/worktrees/([^/]+)/(.*)", rel)
    if m:
        return m.group(2), raiz / ".claude" / "worktrees" / m.group(1)
    return rel, raiz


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
        chama = HASH.search(linha) or ("`" not in linha and SHA256_SOLTO.search(linha))
        if chama and not COMENTARIO.match(linha):
            janela = "\n".join(linhas[max(0, i - JANELA) : i + JANELA + 1])
            m = CONTADOR[0].search(janela) or CONTADOR[1].search(janela)
            if m:
                achados.append((i + 1, linha.strip(), m.group(0)))
    return achados


def _p1(pares: list[tuple[str, str]], existente: str) -> list[str]:
    # So o que a edicao acrescenta: reescrever um ficheiro com o caso antigo nao morde.
    # Conta-se por linha, e nao se deduplica: uma copia do caso antigo ao lado dele e nova.
    ja = Counter(linha for _, linha, _ in _p1_linhas(existente))
    achados = []
    for antigo, novo in pares:
        antes = ja + Counter(linha for _, linha, _ in _p1_linhas(antigo))
        for n, linha, c in _p1_linhas(novo):
            if antes[linha]:
                antes[linha] -= 1
            else:
                achados.append(f"linha {n} do texto novo: hash perto de `{c}`")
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
    rel, raiz = _relativo(caminho, raiz)
    ext = Path(rel).suffix
    if ext not in EXTENSOES or _e_ensaio(rel) or not rel.startswith(PRODUTO):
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
            f"P1 (id estavel): {rel} deriva um id por hash de um contador mutavel do estado "
            f"({'; '.join(p1)}). Um contador do checkpoint reinicia e colide com uma passagem "
            f"antiga (o handoff_id do vendedor). Usa `id_estavel(dominio, semente)` (`idEstavel` em TS) com uma "
            f"semente imutavel (o wamid ou o turn_id). Ver {ADR} §P1 e a invariante I4."
        )
        (recusas if existe else avisos).append(
            texto if existe else texto + f" Aviso apenas: `{comp}` ainda nao existe."
        )

    if rel not in CATALOGO_GERADOS and not any(d in f"/{rel}" for d in FORA_DO_P3):
        p3 = _p3(pares, existente)
        if p3:
            existe = (raiz / CATALOGO_FONTE).is_file()
            texto = (
                f"P3 (texto ao cliente): {rel} define {', '.join(p3)} fora do catalogo. Todo o "
                f"texto ao cliente vive em `{CATALOGO_FONTE}`, com o campo obrigatorio "
                f"`accao_seguinte`; a copia no codigo regista-se nas `copias` dele, e o "
                f"`tools/lint_cliente` compara-a (KAM-352). Ver {ADR} §P3."
            )
            (recusas if existe else avisos).append(
                texto if existe else texto + " Aviso apenas: o catalogo ainda nao existe."
            )

    if recusas:
        return "deny", "\n".join(recusas + avisos)
    if avisos:
        return "aviso", "\n".join(avisos)
    return None


def medir(raiz: Path) -> int:
    """`--medir`: o que o P1 e o P3 apanham hoje na arvore seguida pelo git."""
    import subprocess

    seguidos = subprocess.run(
        ["git", "ls-files", *PRODUTO], cwd=raiz, capture_output=True, text=True, check=True
    ).stdout.split()
    p1 = p3 = 0
    for rel in seguidos:
        if Path(rel).suffix not in EXTENSOES or _e_ensaio(rel):
            continue
        texto = (raiz / rel).read_text(encoding="utf-8", errors="replace")
        for n, _, c in _p1_linhas(texto):
            print(f"P1 {rel}:{n} ({c})")
            p1 += 1
        if rel not in CATALOGO_GERADOS and not any(d in f"/{rel}" for d in FORA_DO_P3):
            p3 += len(CONSTANTE.findall(texto))
    print(f"P1: {p1} sitio(s); P3: {p3} constante(s) MSG_*/TEXTO_* com texto")
    return 0


def main() -> int:
    if "--medir" in sys.argv:
        return medir(_raiz())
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
    print(json.dumps(saida))  # ASCII: o stdout do Windows nao e UTF-8
    return 0


if __name__ == "__main__":
    sys.exit(main())
