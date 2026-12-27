"""A API interna do COM exige o tenant no cabecalho (KAM-042, criterio 4).

«A TLS so chama a API interna do COM com `tenant_id` em cabecalho» e uma regra
sobre **quem chama**, e um *lint* sobre chamadores e um aviso: quem escrever o
cliente noutro ficheiro, com outro nome, passa. O que morde e o lado do
**chamado**, e e isso que se verifica aqui: nenhum ficheiro do COM declara uma
rota `/internal/*` sem nomear o `x-kamba-tenant`. O limite e o da divida 182 de
`docs/dividas-documentais.md`: nomear nao e exigir, e quem prova a recusa sao os
ensaios da API do COM.

Corre dentro do `lint_arch` e nao num *gate* proprio, pela mesma razao que o
`tool_schema`: o `lint_arch` ja corre no *gate* 2 e no 11, e um *job* novo
acrescenta um contexto exigido ao *ruleset* de `main`, que nao se decide aqui.

**De onde veio.** Este passo chamava-se `medusa` e tinha mais tres regras: o SDK
do Medusa e a base dele so dentro do COM, e nenhuma *flag* Enterprise
num `medusa-config`. O Medusa saiu do Piloto (D3, 2026-12-22) e as tres sairam
com ele por decisao do fundador (D2 do KAM-417). Esta nunca foi do Medusa, e
ficou inteira.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

__all__ = ["check"]

#: O cabecalho que a API interna do COM exige, ao lado do `x-kamba-interno`
#: (dicionario §3.39, KAM-042). A forma segue o `x-kamba-hnd-bot` do §3.32:
#: minusculas, porque os cabecalhos ASGI chegam em minusculas e um
#: `X-Kamba-Tenant` escrito no codigo nunca casava.
CABECALHO_TENANT = "x-kamba-tenant"

#: O servico cuja API interna isto verifica.
COM = "services/com/"

#: Extensoes onde uma rota pode viver.
_CODIGO = (".ts", ".tsx", ".mts", ".cts", ".js", ".mjs", ".cjs", ".py", ".sql")

#: Uma rota `/internal/...` declarada num ficheiro. A forma segue a do
#: `services/agr`: a rota aparece como cadeia literal.
_ROTA_INTERNA = re.compile(r"""["'](/internal/[a-z0-9/_-]*)["']""")


def _ficheiros(root: Path) -> list[str]:
    """Os ficheiros do git, seguidos e novos. O mesmo que o `canon_lint` faz.

    Pelo git e nao por `os.walk`: as copias em `.claude/worktrees/*` sao
    repositorios inteiros e o `node_modules` nao foi escrito aqui.
    """
    resultado = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=root,
        capture_output=True,
        check=True,
    )
    saida = resultado.stdout.decode("utf-8", errors="replace")
    return sorted({p for p in saida.split("\0") if p and (root / p).is_file()})


def _ler(root: Path, caminho: str) -> str | None:
    try:
        return (root / caminho).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _branco(m: re.Match[str]) -> str:
    return re.sub(r"[^\n]", " ", m.group(0))


def _sem_comentarios(fonte: str, caminho: str = "") -> str:
    """A fonte com os comentarios substituidos por espaco da mesma altura.

    Substitui em vez de remover para que os numeros de linha nao mudem: um
    achado numa linha errada manda quem o le ao sitio errado, e e assim que um
    *lint* perde a confianca de quem o corre.

    **Por linguagem, e nao os tres de uma vez.** A primeira versao aplicava
    `#`, `//` e `/* */` a tudo, e um canario apanhou-a no primeiro minuto: o
    `//` de um endereco abria um «comentario» que comia o resto da linha, e com
    ele o que o *lint* procurava. Dai o `(?<!:)` no `//` **e** a escolha por
    extensao: um `#` no meio de um `.ts` nao e comentario, e um `//` no meio de
    um `.py` nem isso.
    """
    extensao = caminho.rsplit(".", 1)[-1].lower() if "." in caminho else ""
    if extensao in ("py",):
        return re.sub(r"(?m)#[^\n]*", _branco, fonte)
    if extensao in ("sql",):
        sem_bloco = re.sub(r"/\*.*?\*/", _branco, fonte, flags=re.DOTALL)
        return re.sub(r"(?m)--[^\n]*", _branco, sem_bloco)
    if extensao in ("yaml", "yml"):
        return re.sub(r"(?m)#[^\n]*", _branco, fonte)
    # TypeScript, JavaScript e o resto do codigo com sintaxe de C.
    sem_bloco = re.sub(r"/\*.*?\*/", _branco, fonte, flags=re.DOTALL)
    return re.sub(r"(?<!:)//[^\n]*", _branco, sem_bloco)


def _rotas_internas_do_com(root: Path, ficheiros: list[str]) -> list[str]:
    """Uma rota `/internal/*` do COM num ficheiro que nao nomeia o cabecalho."""
    achados: list[str] = []
    for caminho in ficheiros:
        if not caminho.startswith(COM) or not caminho.endswith(_CODIGO):
            continue
        if "/tests/" in caminho:
            continue
        fonte = _ler(root, caminho)
        if fonte is None:
            continue
        limpa = _sem_comentarios(fonte, caminho)
        rotas = sorted({m.group(1) for m in _ROTA_INTERNA.finditer(limpa)})
        if not rotas:
            continue
        if CABECALHO_TENANT in limpa:
            continue
        achados.append(
            f"{caminho}: declara {len(rotas)} rota(s) interna(s) "
            f"({', '.join(rotas)}) e nao nomeia `{CABECALHO_TENANT}`.\n"
            "    O `ctx.tenantId` da porta vem do cabecalho e nunca do corpo "
            "nem do texto do cliente (KAM-042 criterio 1 e 4).\n"
            "    Ao lado do `x-kamba-interno` do dicionario §3.24, que prova "
            "«vem de dentro da rede» e nao «vem deste tenant»."
        )
    return achados


def check(root: Path) -> list[str]:
    """Os achados. Lista vazia e conforme."""
    try:
        ficheiros = _ficheiros(root)
    except (OSError, subprocess.CalledProcessError) as erro:
        raise OSError(f"nao foi possivel listar os ficheiros do git em {root}: {erro}")
    return _rotas_internas_do_com(root, ficheiros)
