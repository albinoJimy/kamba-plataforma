"""A copia cifrada dos ficheiros e o restauro, entre servidores verdadeiros (KAM-568).

    python infra/storage/prova_da_copia.py

Levanta dois SeaweedFS descartaveis, o da loja e o da copia. Escreve, copia, **destroi o da loja com o volume**,
levanta outro com outra chave de cifra, e restaura nele. No fim le o disco do servidor da copia a procura do que se
escreveu. O controlo e um objecto posto na copia em claro: tem de se achar.

Corre-se a mao; nao faz parte de nenhum *gate*. As credenciais passam pelo ambiente.
"""

from __future__ import annotations

import io
import os
import secrets
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

from contrato import BUCKET, COMPOSE, REGIAO, TS_PACOTE, esperar_pelo_s3, porta_livre

PROGRAMA = "tests/integracao/storage.copia.s3real.ts"


class Servidor:
    def __init__(self, nome: str) -> None:
        porta = porta_livre()
        self.endpoint = f"http://127.0.0.1:{porta}"
        self.compose = ["docker", "compose", "-p", f"kamba-copia-{os.getpid()}-{nome}", "-f", str(COMPOSE)]
        self.acesso = {
            "KAMBA_SECRET_STORAGE_ACCESS_KEY_ID": f"k{secrets.token_hex(4)}",
            "KAMBA_SECRET_STORAGE_SECRET_ACCESS_KEY": secrets.token_hex(24),
        }
        self.ambiente = {
            **os.environ,
            **self.acesso,
            "KAMBA_STORAGE_PORT": str(porta),
            "KAMBA_STORAGE_BUCKET": BUCKET,
            "KAMBA_SECRET_STORAGE_PAINEL_ACCESS_KEY_ID": f"p{secrets.token_hex(4)}",
            "KAMBA_SECRET_STORAGE_PAINEL_SECRET_ACCESS_KEY": secrets.token_hex(24),
            "KAMBA_SECRET_STORAGE_SSE_KEK": secrets.token_hex(32),
        }

    def levantar(self) -> None:
        subprocess.run([*self.compose, "up", "--detach", "--wait"], env=self.ambiente, check=True, capture_output=True)
        esperar_pelo_s3(self.endpoint, self.ambiente, 60)

    def destruir(self) -> None:
        subprocess.run([*self.compose, "down", "--volumes", "--timeout", "5"], env=self.ambiente, capture_output=True, check=False)

    def ficheiros_com(self, marcas: dict[str, bytes]) -> dict[str, int]:
        disco = subprocess.run(
            [*self.compose, "exec", "-T", "seaweedfs", "tar", "-cf", "-", "/data"],
            env=self.ambiente, capture_output=True, check=True,
        ).stdout
        conta = dict.fromkeys(marcas, 0)
        with tarfile.open(fileobj=io.BytesIO(disco)) as pasta:
            for membro in pasta:
                if membro.isfile():
                    conteudo = pasta.extractfile(membro).read()
                    for nome, marca in marcas.items():
                        conta[nome] += marca in conteudo
        return conta


def programa(passo: str, loja: Servidor, copia: Servidor, comum: dict[str, str]) -> None:
    ambiente = {**os.environ, **comum, "KAMBA_COPIA_REGIAO": REGIAO, "KAMBA_COPIA_BUCKET": BUCKET}
    for lado, s in (("LOJA", loja), ("COPIA", copia)):
        ambiente[f"PROVA_{lado}_ENDPOINT"] = s.endpoint
        ambiente[f"PROVA_{lado}_ID"], ambiente[f"PROVA_{lado}_SEGREDO"] = s.acesso.values()
    subprocess.run(["node", PROGRAMA, passo], cwd=TS_PACOTE, env=ambiente, check=True)


def main() -> int:
    pasta = Path(tempfile.mkdtemp(prefix="kamba-copia-"))
    marcas = {n: f"KAM568-{n}-{secrets.token_hex(8)}" for n in ("loja", "controlo")}
    comum = {
        "PROVA_LISTA": str(pasta / "lista.json"),
        "PROVA_MARCA": marcas["loja"],
        "PROVA_CONTROLO": marcas["controlo"],
        "PROVA_CHAVE": secrets.token_hex(32),
    }
    loja, copia, nova = Servidor("loja"), Servidor("copia"), Servidor("nova")
    try:
        loja.levantar()
        copia.levantar()
        programa("copiar", loja, copia, comum)
        loja.destruir()
        nova.levantar()
        programa("restaurar", nova, copia, comum)
        conta = copia.ficheiros_com(
            {**{n: m.encode() for n, m in marcas.items()}, "chave": bytes.fromhex(comum["PROVA_CHAVE"]), "tenant": b"aaaaaaaa-aaaa-4aaa"}
        )
    finally:
        for s in (loja, copia, nova):
            s.destruir()
        shutil.rmtree(pasta)
    print(f"disco da copia, ficheiros com cada marca: {conta}")
    verde = conta.pop("controlo") > 0 and not any(conta.values())
    print(f"prova-da-copia: {'verde' if verde else 'VERMELHO'}.")
    return 0 if verde else 1


if __name__ == "__main__":
    raise SystemExit(main())
