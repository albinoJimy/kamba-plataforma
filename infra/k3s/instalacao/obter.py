"""Descarrega os artefactos do k3s e recusa o que nao tiver a soma fixada (KAM-271).

    python obter.py <pasta>

So biblioteca padrao. Corre numa maquina com saida para o GitHub; a pasta copia-se
depois para cada servidor. Um ficheiro que ja la esteja com a soma certa nao se
descarrega outra vez.
"""

from __future__ import annotations

import hashlib
import shutil
import sys
import urllib.parse
import urllib.request
from pathlib import Path

AQUI = Path(__file__).resolve().parent
BASE = "https://github.com/k3s-io/k3s/releases/download"
#: nome do ficheiro -> a chave do `versoes.env` que guarda a soma.
ARTEFACTOS = {
    "k3s": "K3S_SHA256",
    "k3s-airgap-images-amd64.tar.zst": "K3S_IMAGENS_SHA256",
}


class SomaDivergenteError(Exception):
    """O ficheiro descarregado nao e o que se fixou."""


def versoes(caminho: Path = AQUI / "versoes.env") -> dict[str, str]:
    linhas = caminho.read_text(encoding="utf-8").splitlines()
    return dict(li.split("=", 1) for li in linhas if li and not li.startswith("#"))


def soma(caminho: Path) -> str:
    with caminho.open("rb") as ficheiro:
        return hashlib.file_digest(ficheiro, "sha256").hexdigest()


def conferir(caminho: Path, esperada: str) -> None:
    lida = soma(caminho)
    if lida != esperada:
        raise SomaDivergenteError(f"{caminho.name}: esperava {esperada}, veio {lida}")


def _trazer(url: str, parcial: Path, abrir) -> None:
    """Continua de onde uma corrida anterior parou. Quem decide se presta e a soma."""
    ja = parcial.stat().st_size if parcial.is_file() else 0
    pedido = urllib.request.Request(url, headers={"Range": f"bytes={ja}-"} if ja else {})
    with abrir(pedido) as origem:
        continua = ja and getattr(origem, "status", 200) == 206
        with parcial.open("ab" if continua else "wb") as ficheiro:
            shutil.copyfileobj(origem, ficheiro)


def obter(pasta: Path, fixadas: dict[str, str], abrir=urllib.request.urlopen) -> list[str]:
    """Os nomes do que se descarregou. O que diverge apaga-se antes de falhar."""
    pasta.mkdir(parents=True, exist_ok=True)
    versao = urllib.parse.quote(fixadas["K3S_VERSAO"], safe="")
    novos = []
    for nome, chave in ARTEFACTOS.items():
        destino = pasta / nome
        if destino.is_file() and soma(destino) == fixadas[chave]:
            continue
        parcial = pasta / f"{nome}.parcial"
        _trazer(f"{BASE}/{versao}/{nome}", parcial, abrir)
        try:
            conferir(parcial, fixadas[chave])
        except SomaDivergenteError:
            parcial.unlink()
            raise
        parcial.replace(destino)
        novos.append(nome)
    return novos


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        novos = obter(Path(argv[0]), versoes())
    except SomaDivergenteError as erro:
        print(f"recusado: {erro}", file=sys.stderr)
        return 1
    print(f"descarregados: {', '.join(novos) or 'nenhum'}; as somas conferem")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
