"""G4 — uma divida que exige codigo tem dono, prazo e ticket (KAM-348).

    python -m lint_backlog.dividas --root .. [--aviso] [--hoje AAAA-MM-DD]

O `docs/dividas-documentais.md` e para residuos textuais; «o que exige codigo ou
decisao e ticket». A divida 134 era codigo (o `handoff_seq` que reinicia, o mesmo
defeito que o KAM-114 mediu no seu `turn_seq`) e ficou na lista sem dono nem prazo
ate morder: a 2026-12-14 o `handoff_id` repetido travou o fundador em `staging`, e
so depois o KAM-333 a pagou. Este lint le a lista e a tabela
«Dividas que exigem codigo» do mesmo ficheiro e da:

    sem_dono_ou_prazo   divida de codigo sem linha na tabela, ou com o dono ou o
                        prazo (AAAA-MM-DD) por preencher
    prazo_vencido       o prazo ja passou
    src_sem_ticket      divida que cita `services/*/src` ou `packages/*/src` e nao
                        tem `KAM-NNN` na coluna do ticket
    linha_sem_divida    linha da tabela para uma divida que nao existe ou ja esta
                        riscada (paga): sai da tabela no PR que a paga

E divida de codigo a que cita `services/*/src` ou `packages/*/src`, e a que tiver
linha na tabela. **Entra como aviso** (`--aviso`: imprime e sai 0), uma semana, a
medir os falsos alarmes. Saida 0 conforme, 1 achados, 2 nao se conseguiu ler.
"""

from __future__ import annotations

import argparse
import datetime
import re
import sys
from pathlib import Path

REGISTO = "docs/dividas-documentais.md"
LISTA = "## Lista"
CODIGO = "## Dívidas que exigem código"
SRC = re.compile(r"(?:services|packages)/[\w.-]+/src\b")
TICKET = re.compile(r"KAM-\d{3}")
DATA = re.compile(r"\d{4}-\d{2}-\d{2}")


def _tabela(texto: str, titulo: str) -> list[list[str]]:
    """As linhas de corpo da primeira tabela da seccao, celula a celula."""
    if titulo not in texto.splitlines():
        raise ValueError(f"{REGISTO}: falta a seccao «{titulo}»")
    seccao = texto.split(f"\n{titulo}\n", 1)[1].split("\n## ", 1)[0]
    linhas = [l for l in seccao.splitlines() if l.startswith("|")]
    return [[c.strip() for c in l.strip().strip("|").split("|")] for l in linhas[2:]]


def achados(raiz: Path, hoje: datetime.date) -> list[str]:
    texto = (raiz / REGISTO).read_text(encoding="utf-8")
    # So a coluna «Onde»: um `services/*/src` citado na prosa do «O que» nao faz a divida de codigo (revisao, M8).
    abertas = {c[0]: c[1] if len(c) > 1 else "" for c in _tabela(texto, LISTA) if c[0].isdigit()}
    codigo = {}
    for celulas in _tabela(texto, CODIGO):
        if len(celulas) != 4:
            raise ValueError(f"{REGISTO}: a tabela «{CODIGO}» tem quatro colunas (# | Dono | Prazo | Ticket)")
        codigo[celulas[0]] = celulas[1:]
    saida = []
    for numero in sorted(codigo.keys() - abertas.keys(), key=lambda n: int(n) if n.isdigit() else 0):
        saida.append(f"divida {numero}: linha_sem_divida — nao esta aberta na lista; sai da tabela")
    for numero, corpo in abertas.items():
        cita_src = bool(SRC.search(corpo))
        if not cita_src and numero not in codigo:
            continue
        dono, prazo, ticket = codigo.get(numero, ("", "", ""))
        try:
            data = datetime.date.fromisoformat(prazo) if DATA.fullmatch(prazo) else None
        except ValueError:  # 2026-13-45 tem a forma e nao e data: e da linha, nao do ficheiro todo
            data = None
        if dono in ("", "—", "-") or data is None:
            saida.append(f"divida {numero}: sem_dono_ou_prazo — divida de codigo sem dono ou sem prazo AAAA-MM-DD")
        elif data < hoje:
            saida.append(f"divida {numero}: prazo_vencido — o prazo era {prazo}")
        if cita_src and not TICKET.search(ticket):
            saida.append(f"divida {numero}: src_sem_ticket — cita `{SRC.search(corpo).group(0)}` e nao tem ticket")
    return saida


def main(argv: list[str] | None = None) -> int:
    analisador = argparse.ArgumentParser(prog="lint_backlog.dividas", description=__doc__.splitlines()[0])
    analisador.add_argument("--root", type=Path, default=Path("."))
    analisador.add_argument("--aviso", action="store_true", help="imprime os achados e sai 0 (a semana de aviso)")
    analisador.add_argument("--hoje", type=datetime.date.fromisoformat, default=None, metavar="AAAA-MM-DD")
    opcoes = analisador.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):  # a consola daqui e cp1252, e os achados levam acentos
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        lista = achados(opcoes.root.resolve(), opcoes.hoje or datetime.date.today())
    except (OSError, ValueError) as erro:
        print(f"lint_backlog.dividas: nao se conseguiu ler: {erro}")
        return 0 if opcoes.aviso else 2  # em aviso nada bloqueia, nem isto
    for linha in lista:
        print(f"  - {linha}")
    print(f"lint_backlog.dividas (G4): {len(lista)} achado(s){' — AVISO, nao bloqueia' if opcoes.aviso and lista else ''}")
    return 0 if opcoes.aviso or not lista else 1


if __name__ == "__main__":
    sys.exit(main())
