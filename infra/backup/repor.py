"""Repoe a base noutro servidor, a partir da copia (KAM-575). O procedimento e o RB-K08.

    python repor.py --para <pasta vazia> [--ate T] [--destino-em T] [--por-de-lado] [--sem-a-fila]
    python repor.py --ver       o que o destino guarda, e se o que a base fecha agora la chega

Corre na imagem do `copia-base`, com as mesmas variaveis e a credencial de leitura. Repoe, recupera ate ao ultimo
segmento (ou ate `--ate`), confere, e escreve num JSON quanto demorou, ate que hora voltou e as linhas de cada
tabela. A pasta fica com uma base fechada em condicoes, que o PostgreSQL da pilha arranca.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from kamba_core.backup.__main__ import ligar_ao_destino
from kamba_core.backup.reposicao import conferente, repor
from kamba_core.backup.repositorio import CopiaFalhou, corredor


#: O que a base entregou e ainda nao saiu deste servidor. Num servidor novo esta vazia.
FILA = Path("/arquivo/fila")


def _hora(texto: str) -> datetime:
    hora = datetime.fromisoformat(texto)
    if hora.tzinfo is None:
        raise argparse.ArgumentTypeError("a hora tem de trazer o fuso, por exemplo +01:00")
    return hora


def main(argumentos: list[str] | None = None) -> int:
    a = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    o_que = a.add_mutually_exclusive_group(required=True)
    o_que.add_argument("--para", type=Path)
    o_que.add_argument("--ver", action="store_true")
    a.add_argument("--ate", type=_hora, help="o instante a que se volta: 2026-12-29T10:00:00+01:00")
    a.add_argument(
        "--destino-em", type=_hora, help="ler o destino como estava nessa hora: se alguem la apagou ou estragou copias"
    )
    a.add_argument(
        "--por-de-lado", action="store_true",
        help="se a pasta ja tem uma base (a que a instalacao criou), guarda-a ao lado com outro nome",
    )
    a.add_argument(
        "--sem-a-fila", action="store_true", help="repor mesmo com segmentos que a base entregou e nao chegaram ao destino"
    )
    op = a.parse_args(argumentos)
    por_entregar = [p.name for p in FILA.iterdir() if not p.name.startswith(".")] if FILA.is_dir() else []
    if op.para and por_entregar and not op.sem_a_fila:
        print(
            f"NAO REPOS: ha {len(por_entregar)} segmentos na fila que o destino ainda nao tem, e o que se repusesse ficava "
            "sem eles. Liga o copia-base ate ela se esvaziar; se o destino nao os aceita, --sem-a-fila", file=sys.stderr,
        )
        return 2
    fonte = os.environ
    try:
        ambiente = ligar_ao_destino(fonte)
    except (KeyError, ValueError, PermissionError) as exc:
        print(f"NAO REPOS: {exc}", file=sys.stderr)
        return 2
    if ambiente is None:
        print("NAO REPOS: nao ha destino configurado (KAMBA_COPIA_ENDPOINT)", file=sys.stderr)
        return 2
    if op.destino_em is not None:
        # Pelo ambiente, para tambem valer nos segmentos que o servidor pede enquanto recupera.
        # A opcao nao leva o numero do repositorio no nome, e so vale com ele escolhido.
        ambiente |= {"PGBACKREST_REPO": "1", "PGBACKREST_REPO_TARGET_TIME": op.destino_em.isoformat(sep=" ")}
    try:
        if op.ver:
            correr = corredor(ambiente)
            print(correr(["info"], 120))
            correr(["check"], 900)
            print("check: um segmento fechado agora chegou ao destino")
            return 0
        reposta = repor(
            op.para, correr=corredor(ambiente), ambiente=ambiente, ate=op.ate, conferir=conferente(fonte, ambiente),
            por_de_lado=op.por_de_lado,
        )
    except CopiaFalhou as exc:
        print(f"{exc.texto}\nNAO {'CHEGOU' if op.ver else 'REPOS'}: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(asdict(reposta)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
