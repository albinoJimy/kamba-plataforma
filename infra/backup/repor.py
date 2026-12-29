"""Repoe a base noutro servidor, a partir da copia (KAM-575). O procedimento e o RB-K08.

    python repor.py --para <pasta vazia> [--ate T] [--destino-em T] [--linha N] [--por-de-lado] [--sem-a-fila]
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
from datetime import datetime, timezone
from pathlib import Path

from kamba_core.backup.__main__ import ligar_ao_destino
from kamba_core.backup.reposicao import conferente, repor
from kamba_core.backup.repositorio import CopiaFalhou, corredor


#: Onde a base entrega. Num servidor novo esta vazia.
FILA = Path("/arquivo/fila")


def so_neste_servidor(base: Path) -> str | None:
    """O que se escreveu e o destino nao tem. Repor sem isso perdia-o calado."""
    fila = sum(not p.name.startswith(".") for p in FILA.iterdir()) if FILA.is_dir() else 0
    if fila:
        return f"ha {fila} segmentos na fila. Liga o copia-base ate ela se esvaziar"
    presos = len(list((base / "pg_wal/archive_status").glob("*.ready")))
    if presos:
        return f"a base que la esta tem {presos} segmentos que nao chegou a entregar (RB-K08 §3.2). Liga-a ate os entregar"
    try:
        perda = "perda" in json.loads((FILA.parent / "estado.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        perda = False
    if perda or (FILA.parent / "perdido").exists():
        return "perderam-se segmentos e ainda nao houve copia depois. Liga a base e o copia-base ate ele fazer uma"
    return None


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
        "--sem-a-fila", action="store_true", help="repor mesmo sem o que so existe neste servidor; a fila fica guardada ao lado"
    )
    a.add_argument(
        "--linha", type=int, help="a linha temporal a seguir. Sem ela segue-se a mais nova, a do ultimo restauro"
    )
    op = a.parse_args(argumentos)
    falta = so_neste_servidor(op.para) if op.para else None
    if falta and not op.sem_a_fila:
        print(f"NAO REPOS: {falta}; se nao pode ser, --sem-a-fila repoe sem isso", file=sys.stderr)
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
            por_de_lado=op.por_de_lado, linha=op.linha,
        )
        if op.sem_a_fila and FILA.is_dir() and any(FILA.iterdir()):
            # A fila sai por ordem e pára no primeiro que o destino recusa: estes prendiam os da base reposta.
            FILA.rename(FILA.with_name(f"fila.antes-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}"))
            FILA.mkdir(mode=0o750)
    except CopiaFalhou as exc:
        print(f"{exc.texto}\nNAO {'CHEGOU' if op.ver else 'REPOS'}: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(asdict(reposta)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
