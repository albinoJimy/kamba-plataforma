"""KAM-566: a prova da cifra num servidor em uso, sem levar a pasta dele nem ler ficheiros de ninguem.

Escreve dois objectos inventados, um pelo nosso cliente e outro a mao **sem** pedir a cifra. O segundo e o
controlo: tem de se achar em claro, senao a procura nao prova nada. Depois procuram-se as marcas no disco e apagam-se.

Corre dentro do `agr`, que ja tem a credencial; nada sai do Pod alem das marcas:

    kubectl -n kamba-staging exec -i deploy/agr -c agr -- /bin/sh /run/kamba/lancador.sh python - escrever < infra/storage/cifra_no_disco.py
    kubectl -n kamba-staging exec deploy/seaweedfs -- grep -rlF KAM566-cifrado-<sufixo> /data    # nada
    kubectl -n kamba-staging exec deploy/seaweedfs -- grep -rlF KAM566-controlo-<sufixo> /data   # um ficheiro ou mais
    kubectl -n kamba-staging exec -i deploy/agr -c agr -- /bin/sh /run/kamba/lancador.sh python - apagar <sufixo> < infra/storage/cifra_no_disco.py
"""

from __future__ import annotations

import os
import re
import secrets
import sys
from datetime import UTC, datetime

from kamba_core.storage.motor import MetaBruta
from kamba_core.storage.s3 import MotorS3, PedidoHttp, transporte_por_http
from kamba_core.storage.sigv4 import Credenciais, assinar_pedido

#: Uma loja que nao existe.
PASTA = "t/00000000-0000-4000-8000-000000000566/audio/2026/12"


def corpo(marca: str) -> bytes:
    """Octetos aleatorios: o SeaweedFS comprime o repetitivo, e a marca desaparecia sem cifra nenhuma."""
    return b"".join(marca.encode() + os.urandom(200) for _ in range(500))


def main(argumentos: list[str]) -> int:
    env = os.environ
    credenciais = Credenciais(env["KAMBA_SECRET_STORAGE_ACCESS_KEY_ID"], env["KAMBA_SECRET_STORAGE_SECRET_ACCESS_KEY"])
    endpoint, bucket, regiao = (env[f"KAMBA_STORAGE_{n}"] for n in ("ENDPOINT", "BUCKET", "REGION"))
    motor = MotorS3(endpoint=endpoint, bucket=bucket, regiao=regiao, credenciais=lambda: credenciais)

    if argumentos == ["escrever"]:
        sufixo = secrets.token_hex(8)
        cifrado, controlo = (corpo(f"KAM566-{n}-{sufixo}") for n in ("cifrado", "controlo"))
        print(f"sufixo: {sufixo}", flush=True)
        motor.put(f"{PASTA}/cifrado-{sufixo}", [cifrado], MetaBruta("audio/ogg", {}))
        url = f"{endpoint}/{bucket}/{PASTA}/controlo-{sufixo}"
        cabecalhos = assinar_pedido(
            metodo="PUT", url=url, corpo=controlo, credenciais=credenciais, regiao=regiao, agora=datetime.now(UTC),
        )
        del cabecalhos["host"]
        estado = transporte_por_http(30)(PedidoHttp("PUT", url, cabecalhos, controlo)).estado
        iguais = b"".join(motor.get(f"{PASTA}/cifrado-{sufixo}")) == cifrado
        print(f"cifrado: lido igual {iguais}; controlo sem cifra: HTTP {estado}")
        return 0 if iguais and estado == 200 else 1

    if len(argumentos) == 2 and argumentos[0] == "apagar" and re.fullmatch(r"[0-9a-f]{16}", argumentos[1]):
        for nome in ("cifrado", "controlo"):
            motor.delete(f"{PASTA}/{nome}-{argumentos[1]}")
        print(f"ficam {len(motor.list(PASTA, 10).itens)} objectos de ensaio")
        return 0

    print("uso: escrever | apagar <sufixo>", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
