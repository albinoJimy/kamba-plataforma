"""G3 — um ticket do fluxo do cliente so fecha com a medicao em staging feita (KAM-347).

    python -m lint_backlog.staging --root .. [--aviso] [--piso KAM-NNN]

O KAM-341 fundiu com a caixa «Em *staging*» por marcar e o estado «por medir», e o
`vagas.py` contou-o como fechado, porque fechado e ter a seccao de verificacao. O
fundador ficou travado no WhatsApp de `staging` com defeitos que passaram todos os
gates (2026-12-14). Este lint le os blocos e da dois achados:

    staging_por_medir      bloco do fluxo do cliente com a seccao de verificacao
                           (conta como feito) e uma caixa que fala de `staging`
                           por marcar
    fluxo_sem_staging      bloco do fluxo do cliente, feito e de numero >= ao
                           piso, sem caixa de `staging` nenhuma

Do fluxo do cliente e o bloco que cita uma das SUPERFICIES. Os outros ficam de
fora: medido a 2026-12-14, sem este filtro eram 46 achados, quase todos tickets de
operacao entregues em parte com a caixa de `staging` declarada por fazer.

**Entra como aviso** (`--aviso`: imprime e sai 0), uma semana, a medir os falsos
alarmes; passar a bloquear e do fundador, com a medicao. Saida 0 conforme, 1
achados, 2 nao se conseguiu ler.

O piso do segundo achado e o primeiro numero depois do gate: os tickets antigos nao
tinham `staging` para medir, e o primeiro achado ja apanha os que o prometeram.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from .modelo import TITULO_DE_BLOCO, fora_de_cerca

#: O fluxo do cliente, por caminho. A mesma lista e o gatilho da estacao «jornada do
#: cliente» no `roteamento.json` da `software-factory`, e um ensaio de la exige-o.
SUPERFICIES = (
    "packages/core-ts/src/chr/",
    "packages/core-ts/src/consentimento/",
    "packages/core-ts/src/modos/",
    "packages/core-ts/src/hnd/",
    "packages/core-ts/src/outbound/",
    "packages/core-ts/src/resposta/",
    "packages/core-ts/src/coexistencia/",
    "packages/core-ts/src/dono/",
    "packages/core-ts/src/avisos/",
    "services/agr/src/kamba_agr/verticais/",
    "services/agr/src/kamba_agr/dono/",
    "services/agr/src/kamba_agr/concierge/",
    "services/agr/src/kamba_agr/handoff/",
    "services/agr/src/kamba_agr/guardas/",
    "services/agr/src/kamba_agr/eventos/",
    "services/agr/src/kamba_agr/turno.py",
    "services/agr/src/kamba_agr/grafos.py",
    "services/agr/src/kamba_agr/estado.py",
    "services/agr/src/kamba_agr/conversa.py",
    "services/agr/src/kamba_agr/mensagens.py",
    "services/agr/src/kamba_agr/saida.py",
    "services/agr/src/kamba_agr/degradacao.py",
    "services/agr/src/kamba_agr/api_interna.py",
    "services/worker-canal/src/",
    "services/pay/src/consumo.ts",
)
PISO = 346
VERIFICACAO = "### Verificação dos Critérios de Aceitação"
CAIXA = re.compile(r"^\s*- \[([ xX])\] (.*)$")
STAGING = re.compile(r"staging", re.I)
#: Um bloco cita o caminho a partir da raiz, com `../../` a frente, ou so a partir do
#: pacote (`kamba_agr/verticais/...`, `src/hnd/...`): casam-se os dois ultimos segmentos.
#: Com fronteira dos dois lados: `src/hnd` nao casa `src/hndx` (revisao, M6).
_CITADO = re.compile(
    r"(?<![\w.-])(?:" + "|".join(re.escape("/".join(s.rstrip("/").split("/")[-2:])) for s in SUPERFICIES) + r")(?![\w-])"
)


def blocos(raiz: Path) -> list[tuple[str, str, list[str]]]:
    """(id, onde, linhas fora de cerca) de cada bloco, nos epics e em `specs/tickets/`."""
    ficheiros = sorted((raiz / "specs" / "tickets").glob("KAM-*.md")) + sorted((raiz / "specs").glob("EPIC-*.md"))
    if not ficheiros:
        raise FileNotFoundError("nenhum bloco em specs/")
    saida: list[tuple[str, str, list[str]]] = []
    for caminho in ficheiros:
        rel = caminho.relative_to(raiz).as_posix()
        for numero, linha in fora_de_cerca(caminho.read_text(encoding="utf-8")):
            cabeca = TITULO_DE_BLOCO.match(linha)
            if cabeca:
                saida.append((cabeca.group(1), f"{rel}:{numero}", []))
            elif linha.startswith("## "):
                saida.append(("", "", []))  # fecha o bloco: o que vem a seguir e do epic
            elif saida:
                saida[-1][2].append(linha)
    return [b for b in saida if b[0]]


def achados(raiz: Path, piso: int = PISO) -> list[str]:
    saida = []
    for ident, onde, linhas in blocos(raiz):
        if not any(l.startswith(VERIFICACAO) for l in linhas) or not _CITADO.search("\n".join(linhas)):
            continue
        caixas = [(c.group(1) != " ", c.group(2)) for c in map(CAIXA.match, linhas) if c and STAGING.search(c.group(2))]
        por_marcar = [texto for marcada, texto in caixas if not marcada]
        if por_marcar:
            saida.append(f"{ident} ({onde}): staging_por_medir — conta como feito com a caixa «{por_marcar[0][:80]}» por marcar")
        elif not caixas and int(ident[4:]) >= piso:
            saida.append(f"{ident} ({onde}): fluxo_sem_staging — toca no fluxo do cliente e nao tem caixa de staging")
    return saida


def main(argv: list[str] | None = None) -> int:
    analisador = argparse.ArgumentParser(prog="lint_backlog.staging", description=__doc__.splitlines()[0])
    analisador.add_argument("--root", type=Path, default=Path("."))
    analisador.add_argument("--aviso", action="store_true", help="imprime os achados e sai 0 (a semana de aviso)")
    analisador.add_argument("--piso", type=lambda t: int(t.removeprefix("KAM-")), default=PISO)
    opcoes = analisador.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):  # a consola daqui e cp1252, e os achados levam acentos
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        lista = achados(opcoes.root.resolve(), opcoes.piso)
    except (OSError, ValueError) as erro:
        print(f"lint_backlog.staging: nao se conseguiu ler: {erro}")
        return 0 if opcoes.aviso else 2  # em aviso nada bloqueia, nem isto
    for linha in lista:
        print(f"  - {linha}")
    print(f"lint_backlog.staging (G3): {len(lista)} achado(s){' — AVISO, nao bloqueia' if opcoes.aviso and lista else ''}")
    return 0 if opcoes.aviso or not lista else 1


if __name__ == "__main__":
    sys.exit(main())
