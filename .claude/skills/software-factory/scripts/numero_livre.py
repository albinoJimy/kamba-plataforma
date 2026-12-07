"""O menor KAM-NNN livre para um ticket novo, e de onde vem cada numero reclamado.

    python .claude/skills/software-factory/scripts/numero_livre.py [--sem-fetch]

Mede as quatro fontes do SKILL §0 de uma vez (KAM-314):

1. o §4 da `publico/main`, pelo `fonte.py` — o maior pelo valor, nao a ultima linha
   (o §4 esta agrupado por epic, e o `tail -1` sem ordenar deu o KAM-127 num dia em
   que o maior era o 165);
2. o `title` dos PR abertos e 3. o `ls-remote` dos ramos sem PR — os dois pelo
   `lote.reclamacoes()`, que le o titulo e nao o `headRefName`;
4. os ramos locais e o `.git/worktrees/*/HEAD`, que nenhuma das outras ve: a
   2026-12-06 o numero anterior ao KAM-313 so existia num ramo local, sem *push*.

**Nao reserva nada.** Reclamar continua a ser escrever o ticket e empurra-lo.
**Uma fonte que nao se le e uma falha**, e nao um numero medido em menos fontes.
Um ramo local sem *commits* ha mais de 7 dias reclama na mesma, mas com aviso de
**possivelmente abandonado**, e o relatorio diz que numero ficaria sem eles.
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import fonte  # noqa: E402
import lote  # noqa: E402
import vagas  # noqa: E402

ABANDONO_EM_DIAS = 7
#: O nome local nao passa pelo `pre-push`: `claude/kam-314-...` e minusculo.
TICKET_LOCAL = re.compile(r"KAM-(\d{3})", re.IGNORECASE)


def maior_da_main(leitor: vagas.Leitor) -> int:
    try:
        tickets = vagas.backlog(leitor)
    except ValueError as erro:  # sem o titulo «## 4.»
        raise fonte.FalhaDoGit(f"§4 da publico/main: {erro}") from erro
    if not tickets:
        raise fonte.FalhaDoGit("§4 da publico/main: nenhuma linha KAM-NNN lida do specs/INDICE.md")
    return max(int(t[4:]) for t in tickets)


def ramos_locais() -> list[tuple[str, str, str, int | None]]:
    """`(ramo, upstream, origem, data unix do ultimo commit)` dos `refs/heads` e dos worktrees.

    O ramo de um worktree le-se do `.git/worktrees/<nome>/HEAD`, e nao do nome da
    pasta, que guarda o numero antigo depois de uma renumeracao (references/casos-medidos.md §0).
    """
    try:
        saida = fonte.git("for-each-ref", "--format=%(refname:short)%09%(upstream:lstrip=3)"
                          "%09%(committerdate:unix)", "refs/heads")
        comum = Path(fonte.git("rev-parse", "--path-format=absolute", "--git-common-dir").strip())
        cabecas = {p.parent.name: p.read_text(encoding="utf-8").strip()
                   for p in (comum / "worktrees").glob("*/HEAD")}
    except (fonte.FalhaDoGit, OSError) as erro:
        raise fonte.FalhaDoGit(f"ramos locais e worktrees: {erro}") from erro
    ramos: dict[str, tuple[str, int | None]] = {}
    for linha in saida.splitlines():
        nome, upstream, data = linha.split("\t")
        ramos[nome] = (upstream, int(data) if data else None)
    no_worktree = {cabeca.removeprefix("ref: refs/heads/"): pasta
                   for pasta, cabeca in cabecas.items() if cabeca.startswith("ref: ")}
    vistos: list[tuple[str, str, str, int | None]] = []
    for nome in sorted(set(ramos) | set(no_worktree)):
        upstream, data = ramos.get(nome, ("", None))
        origem = f"ramo local {nome}"
        if nome in no_worktree:
            origem += f" (worktree {no_worktree[nome]})"
        vistos.append((nome, upstream, origem, data))
    return vistos


def reclamacoes_locais(locais: list[tuple[str, str, str, int | None]], prs: list[dict],
                       agora: float) -> list[tuple[str, str, bool]]:
    """`(ticket, origem, abandonado)`. Fora os ramos que sao a cabeca de um PR aberto.

    O numero desses vem do titulo do PR: o do ramo pode ser o antigo. Pelo upstream
    so quando o numero e o mesmo: o `checkout -b <ticket novo> publico/<cabeca de outro PR>`
    de quem integra sobre a cabeca da fila segue o ramo do PR, e o numero novo e dele.
    """
    cabecas = {pr.get("headRefName") for pr in prs}
    pares: list[tuple[str, str, bool]] = []
    for nome, upstream, origem, data in locais:
        if nome in cabecas or (upstream in cabecas and set(TICKET_LOCAL.findall(nome))
                               == set(TICKET_LOCAL.findall(upstream))):
            continue
        dias = None if data is None else int((agora - data) // 86400)
        abandonado = dias is not None and dias > ABANDONO_EM_DIAS
        texto = origem if data is None else (
            f"{origem}, ultimo commit {time.strftime('%Y-%m-%d', time.localtime(data))}")
        if abandonado:
            texto += f" — POSSIVELMENTE ABANDONADO ({dias} dias sem commits)"
        for numero in TICKET_LOCAL.findall(nome):
            pares.append((f"KAM-{numero}", texto, abandonado))
    return pares


def menor_livre(maior: int, tomados: set[int]) -> int:
    n = maior + 1
    while n in tomados:
        n += 1
    return n


def medir(maior: int, remotas: list[tuple[str, str]],
          locais: list[tuple[str, str, bool]]) -> tuple[int, int, dict[int, list[str]]]:
    """`(livre, livre sem os abandonados, origens por numero acima do maior da main)`."""
    origens: dict[int, list[str]] = {}
    firmes: set[int] = set()
    for ticket, origem, abandonado in [(t, o, lote.DO_INTERVALO in o) for t, o in remotas] + locais:
        n = int(ticket[4:])
        if n <= maior:
            continue
        origens.setdefault(n, []).append(origem)
        if not abandonado:
            firmes.add(n)
    return menor_livre(maior, set(origens)), menor_livre(maior, firmes), origens


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sem-fetch", action="store_true",
                        help="mede a publico/main que ja tens, sem a actualizar")
    args = parser.parse_args(argv)
    try:
        if not args.sem_fetch:
            try:
                fonte.actualizar_base()
            except (fonte.FalhaDoGit, OSError) as erro:
                raise fonte.FalhaDoGit(f"§4 da publico/main (fetch): {erro}") from erro
        maior = maior_da_main(fonte.Arvore(fonte.BASE))
        prs = lote.prs_abertos()
        remotas = lote.reclamacoes(prs, lote.ramos_remotos())
        locais = reclamacoes_locais(ramos_locais(), prs, time.time())
    except fonte.FalhaDoGit as erro:
        print(f"FONTE EM FALHA — {erro}\nSem numero: medido em menos fontes, podia colidir.",
              file=sys.stderr)
        return 2
    livre, sem_abandonados, origens = medir(maior, remotas, locais)
    print(f"maior na publico/main: KAM-{maior:03d}")
    if origens:
        print("reclamados acima dele:")
        for n in sorted(origens):
            print(f"  KAM-{n:03d}")
            for origem in dict.fromkeys(origens[n]):
                print(f"      {origem}")
    print(f"LIVRE: KAM-{livre:03d}")
    if sem_abandonados != livre:
        print(f"  (KAM-{sem_abandonados:03d} se os ramos possivelmente abandonados o forem, e os "
              f"numeros {lote.DO_INTERVALO} nao forem de ninguem: confirma antes de o tomares)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
