"""Que gates correr para o diff contra a `publico/main`, e com que comando nesta maquina.

    python .claude/skills/software-factory/scripts/gates_do_diff.py
    python .claude/skills/software-factory/scripts/gates_do_diff.py --base <ref>

**Imprime, nao corre.** Correr fica para a sessao, que ve o tempo e a saida. Cada
gate sai com o alvo `ci-N` do `Makefile` e os comandos sem `make` (aqui nao ha), pela
ordem *fail-fast* da referencia, e marcado `[docker]` quando precisa de Docker.

**O roteamento vive em `roteamento.json`**, que e a fonte unica: o
`references/portoes-e-velocidade.md` remete para ele, em vez de ter uma segunda
tabela que divergisse calada. La estao os eixos (caminho tocado -> gates), os
comandos de cada gate e as regras transversais, cada uma com a licao que a fundou.

**O diff e o do worktree**, e nao o do ultimo *commit*: o `git diff` contra a base
comum com a `publico/main`, mais os ficheiros por versionar. Um ficheiro que o ticket
acabou de criar e ainda nao entrou no `git add` tambem pede os seus gates — o lint
que so ve os versionados deixa-o passar. A base e a *ref* local: faz
`git fetch publico main:refs/remotes/publico/main` antes, se a queres de agora.

Codigos de saida: 0 com o plano impresso; 2 quando nao se conseguiu ler o diff ou os
dados (sem base comum, `git` a falhar, dados incoerentes) — nunca e verde.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import fonte  # noqa: E402

DADOS = Path(__file__).with_name("roteamento.json")


@dataclass
class Mudanca:
    estado: str  # A, M ou D, do `git diff --name-status`; os por versionar sao A
    caminho: str
    linhas: list[str] = field(default_factory=list)  # so as acrescentadas
    removidas: list[str] = field(default_factory=list)
    texto: str = ""  # o ficheiro inteiro, como esta no disco; vazio se apagado


@dataclass
class Plano:
    gates: dict[str, list[str]]  # gate -> porques, pela ordem fail-fast
    transversais: list[tuple[dict, list[Mudanca]]]


class DadosIncoerentes(ValueError):
    pass


def carregar(caminho: Path = DADOS) -> dict:
    dados = json.loads(caminho.read_text(encoding="utf-8"))
    validar(dados)
    return dados


def validar(dados: dict) -> None:
    """Um gate citado que nao existe, ou uma regra sem licao, e dado partido: levanta."""
    gates = dados["gates"]
    for grupo in ("eixos", "transversais"):
        for regra in dados[grupo]:
            for gate in regra["gates"]:
                if gate not in gates:
                    raise DadosIncoerentes(f"{grupo}: o gate {gate!r} nao esta em `gates`")
            if "linha" in regra:
                re.compile(regra["linha"])
    for nome, gate in gates.items():
        for incluido in gate.get("inclui", []):
            if incluido not in gates:
                raise DadosIncoerentes(f"o gate {nome!r} inclui {incluido!r}, que nao existe")
    for regra in dados["transversais"]:
        if not regra.get("licao"):
            raise DadosIncoerentes(f"a regra {regra['regra']!r} nao diz a licao que a fundou")


def casa(regra: dict, mudanca: Mudanca) -> bool:
    """Caminho, estado e linha. A `linha` procura-se nas acrescentadas; com
    `removidas` tambem nas que sairam (um numero a menos falha o inventario como um
    a mais), e com `no_ficheiro` no ficheiro inteiro (editar o corpo de um diagrama
    nao acrescenta a cerca)."""
    if "estado" in regra and mudanca.estado != regra["estado"]:
        return False
    if not any(fnmatch.fnmatchcase(mudanca.caminho, p) for p in regra["caminhos"]):
        return False
    if any(fnmatch.fnmatchcase(mudanca.caminho, p) for p in regra.get("excluir", [])):
        return False
    if "linha" in regra:
        padrao = re.compile(regra["linha"], re.MULTILINE)
        if regra.get("no_ficheiro"):
            return bool(padrao.search(mudanca.texto))
        linhas = mudanca.linhas + (mudanca.removidas if regra.get("removidas") else [])
        return any(padrao.search(linha) for linha in linhas)
    return True


def rotear(dados: dict, mudancas: list[Mudanca]) -> Plano:
    gates: dict[str, list[str]] = {}
    for eixo in dados["eixos"]:
        casadas = [m for m in mudancas if casa(eixo, m)]
        if casadas:
            for gate in eixo["gates"]:
                gates.setdefault(gate, []).append(f"{eixo['tocaste']} ({_amostra(casadas)})")
    transversais = []
    for regra in dados["transversais"]:
        casadas = [m for m in mudancas if casa(regra, m)]
        if casadas:
            transversais.append((regra, casadas))
            for gate in regra["gates"]:
                gates.setdefault(gate, []).append(f"regra: {regra['regra']}")
    for nome in list(gates):  # o alvo do Makefile chama estes: correm com ele
        for incluido in dados["gates"][nome].get("inclui", []):
            gates.setdefault(incluido, []).append(f"o alvo {nome} corre-o")
    ordem = {nome: g["ordem"] for nome, g in dados["gates"].items()}
    return Plano(dict(sorted(gates.items(), key=lambda par: ordem[par[0]])), transversais)


def _amostra(mudancas: list[Mudanca]) -> str:
    nomes = [m.caminho for m in mudancas]
    return ", ".join(nomes[:3]) + (f" e mais {len(nomes) - 3}" if len(nomes) > 3 else "")


# --- comandos ---------------------------------------------------------------

def suites_do_alvo(makefile: str, alvo: str) -> list[str]:
    """Os `--suite X` da receita de um alvo do `Makefile`, para que a lista nao se copie.

    So contam as linhas de receita (com tab, sem `@#`): um comentario que cite uma
    suite nao a corre. Vazia e erro: um gate 8 sem suites parecia inteiro.
    """
    achado = re.search(rf"^{re.escape(alvo)}:[^\n]*\n(.*?)(?=^[A-Za-z0-9_.-]+:|\Z)",
                       makefile, re.MULTILINE | re.DOTALL)
    receita = [linha for linha in (achado.group(1) if achado else "").splitlines()
               if linha.startswith("\t") and not linha.strip().startswith("@#")]
    suites = re.findall(r"--suite\s+(\w+)", "\n".join(receita))
    if not suites:
        raise DadosIncoerentes(f"o alvo {alvo!r} do Makefile nao tem nenhum `--suite`")
    return suites


def expandir(comando: dict, casadas: list[Mudanca], makefile: str,
             raiz: Path | None = None) -> list[str]:
    """Um comando dos dados em linhas para a consola. Tres marcas, e so nos comandos:

    `{suite}`       uma linha por `--suite` do alvo `por_suite_do_alvo` do `Makefile`;
    `{ferramenta}`  uma por `tools/<x>/` tocado com `tests/test_*.py` (com `raiz`),
                    a mesma regra do `SUITES_DE_TOOLS` do `Makefile`;
    `{pasta}`       uma pela pasta de cada ficheiro casado.
    """
    cmd = comando["cmd"]
    if "{suite}" in cmd:
        return [cmd.replace("{suite}", s)
                for s in suites_do_alvo(makefile, comando["por_suite_do_alvo"])]
    if "{ferramenta}" in cmd:
        ferramentas = sorted({m.caminho.split("/")[1] for m in casadas
                              if m.caminho.startswith("tools/") and m.caminho.count("/") >= 2})
        if raiz is not None:
            ferramentas = [f for f in ferramentas
                           if any((raiz / "tools" / f / "tests").glob("test_*.py"))]
        return [cmd.replace("{ferramenta}", f) for f in ferramentas]
    if "{pasta}" in cmd:
        pastas = sorted({m.caminho.rsplit("/", 1)[0] for m in casadas if "/" in m.caminho})
        return [cmd.replace("{pasta}", p) for p in pastas]
    return [cmd]


def imprimir(dados: dict, plano: Plano, makefile: str, raiz: Path | None = None) -> str:
    saida: list[str] = []

    def comandos(lista: list[dict], casadas: list[Mudanca], recuo: str) -> None:
        for comando in lista:
            marca = "[docker] " if comando.get("contentor") else ""
            for linha in expandir(comando, casadas, makefile, raiz):
                saida.append(f"{recuo}{marca}$ {linha}")

    saida.append("Preparacao, uma vez por consola:")
    for passo in dados["preparacao"]:
        saida.append(f"  $ {passo['cmd']}")
        saida.append(f"      {passo['porque']}")
    if plano.transversais:
        saida.append("")
        saida.append("Regras transversais (antes dos gates: sao o que se esquece):")
    for regra, casadas in plano.transversais:
        saida.append(f"- {regra['regra']} ({_amostra(casadas)})")
        saida.append(f"    licao: {regra['licao']}")
        saida.append(f"    nota: {regra['nota']}")
        comandos(regra["comandos"], casadas, "    ")
    for nome, porques in plano.gates.items():
        gate = dados["gates"][nome]
        docker = " [docker]" if any(c.get("contentor") for c in gate["comandos"]) else ""
        saida.append("")
        saida.append(f"{nome} — {gate['nome']}{docker}")
        for porque in porques:
            saida.append(f"  porque: {porque}")
        comandos(gate["comandos"], [], "  ")
        if gate.get("nota"):
            saida.append(f"  nota: {gate['nota']}")
    return "\n".join(saida)


# --- o diff -----------------------------------------------------------------

def linhas_do_patch(patch: str) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """`({caminho: acrescentadas}, {caminho: removidas})` de um `git diff -U0`.

    O `--- a/x` e o `+++ b/x` so sao cabecalho juntos, nesta ordem, logo a seguir a
    uma linha que nao e de *hunk*: uma linha acrescentada que comece por `++ `
    aparece como `+++ ` e nao muda de ficheiro.
    """
    mais: dict[str, list[str]] = {}
    menos: dict[str, list[str]] = {}
    novo: str | None = None
    velho: str | None = None
    linhas = patch.splitlines()
    i = 0
    while i < len(linhas):
        linha = linhas[i]
        if (linha.startswith("--- ") and i + 1 < len(linhas)
                and linhas[i + 1].startswith("+++ ")
                and (i == 0 or not linhas[i - 1].startswith(("+", "-", " ", "@@")))):
            velho = linha[6:] if linha.startswith("--- a/") else None
            seguinte = linhas[i + 1]
            novo = seguinte[6:] if seguinte.startswith("+++ b/") else None
            i += 2
            continue
        if linha.startswith("+") and novo is not None:
            mais.setdefault(novo, []).append(linha[1:])
        elif linha.startswith("-") and velho is not None:
            menos.setdefault(velho, []).append(linha[1:])
        i += 1
    return mais, menos


def _ler(raiz: Path, caminho: str) -> str:
    alvo = raiz / caminho
    return alvo.read_text(encoding="utf-8", errors="replace") if alvo.is_file() else ""


def ler_diff(base_ref: str) -> tuple[str, list[Mudanca]]:
    base = fonte.base_comum(base_ref, "HEAD")
    if base is None:
        raise fonte.FalhaDoGit(f"{base_ref} e HEAD nao tem antepassado comum")
    mais, menos = linhas_do_patch(fonte.git("diff", "-U0", "--no-renames", base))
    raiz = Path(fonte.raiz())
    mudancas = []
    for registo in fonte.git("diff", "--name-status", "--no-renames", base).splitlines():
        estado, _, caminho = registo.partition("\t")
        mudancas.append(Mudanca(estado[:1], caminho, mais.get(caminho, []),
                                menos.get(caminho, []), _ler(raiz, caminho)))
    for caminho in fonte.git("ls-files", "--others", "--exclude-standard").splitlines():
        texto = _ler(raiz, caminho)  # um symlink de pasta nao e ficheiro: fica vazio
        mudancas.append(Mudanca("A", caminho, texto.splitlines(), [], texto))
    return base, mudancas


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", default=fonte.BASE, help="a ref contra a qual se mede")
    args = parser.parse_args(argv)
    try:
        dados = carregar()
        base, mudancas = ler_diff(args.base)
        raiz = Path(fonte.raiz())
        makefile = (raiz / "Makefile").read_text(encoding="utf-8")
        print(f"Diff contra {args.base} (base comum {base[:8]}): {len(mudancas)} ficheiros")
        if not mudancas:
            print("Nada mudou: nenhum gate a correr.")
            return 0
        print(imprimir(dados, rotear(dados, mudancas), makefile, raiz))
    except (fonte.FalhaDoGit, DadosIncoerentes, OSError, KeyError, ValueError) as erro:
        print(f"NAO SE CONSEGUIU VERIFICAR: {erro}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
