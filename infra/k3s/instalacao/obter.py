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
K3S = "https://github.com/k3s-io/k3s/releases/download"
#: nome do ficheiro -> (pagina das versoes, chave da versao, chave da soma) no `versoes.env`.
ARTEFACTOS = {
    "k3s": (K3S, "K3S_VERSAO", "K3S_SHA256"),
    "k3s-airgap-images-amd64.tar.zst": (K3S, "K3S_VERSAO", "K3S_IMAGENS_SHA256"),
    "cert-manager.yaml": (
        "https://github.com/cert-manager/cert-manager/releases/download",
        "CERT_MANAGER_VERSAO",
        "CERT_MANAGER_SHA256",
    ),
}


class SomaDivergenteError(Exception):
    """O ficheiro descarregado nao e o que se fixou."""


class DescargaIncompletaError(Exception):
    """A ligacao acabou antes do fim. O que veio fica, e a corrida seguinte continua."""


def versoes(caminho: Path = AQUI / "versoes.env") -> dict[str, str]:
    linhas = caminho.read_text(encoding="utf-8").splitlines()
    return dict(li.split("=", 1) for li in linhas if li and not li.startswith("#"))


def soma(caminho: Path) -> str:
    # Aos bocados, e nao `hashlib.file_digest`: o servidor pode ter um Python anterior ao 3.11.
    resumo = hashlib.sha256()
    with caminho.open("rb") as ficheiro:
        for bocado in iter(lambda: ficheiro.read(1 << 20), b""):
            resumo.update(bocado)
    return resumo.hexdigest()


def conferir(caminho: Path, esperada: str) -> None:
    lida = soma(caminho)
    if lida != esperada:
        raise SomaDivergenteError(f"{caminho.name}: esperava {esperada}, veio {lida}")


def _trazer(url: str, parcial: Path, abrir) -> None:
    """Continua de onde uma corrida anterior parou. Quem decide se presta e a soma."""
    ja = parcial.stat().st_size if parcial.is_file() else 0
    pedido = urllib.request.Request(url, headers={"Range": f"bytes={ja}-"} if ja else {})
    with abrir(pedido, timeout=60) as origem:
        if origem.status != 206:
            ja = 0
        falta = origem.headers.get("Content-Length")
        with parcial.open("ab" if ja else "wb") as ficheiro:
            shutil.copyfileobj(origem, ficheiro)
    # O `read` do urllib nao se queixa de uma ligacao cortada: da o que veio.
    if falta is not None and parcial.stat().st_size != ja + int(falta):
        raise DescargaIncompletaError(f"{parcial.stem}: vieram {parcial.stat().st_size} de {ja + int(falta)} octetos")


def obter(pasta: Path, fixadas: dict[str, str], abrir=urllib.request.urlopen) -> list[str]:
    """Os nomes do que se descarregou. O que diverge apaga-se antes de falhar."""
    pasta.mkdir(parents=True, exist_ok=True)
    novos = []
    for nome, (base, chave_da_versao, chave) in ARTEFACTOS.items():
        versao = urllib.parse.quote(fixadas[chave_da_versao], safe="")
        destino = pasta / nome
        if destino.is_file() and soma(destino) == fixadas[chave]:
            continue
        parcial = pasta / f"{nome}.parcial"
        _trazer(f"{base}/{versao}/{nome}", parcial, abrir)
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
    except (DescargaIncompletaError, OSError) as erro:
        print(f"incompleto, corre outra vez: {erro}", file=sys.stderr)
        return 4
    print(f"descarregados: {', '.join(novos) or 'nenhum'}; as somas conferem")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
