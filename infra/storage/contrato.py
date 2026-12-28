#!/usr/bin/env python3
"""Suite de contrato do `StorageProvider` contra um SeaweedFS descartavel (KAM-011).

    python infra/storage/contrato.py            # ou: make storage-contrato

O que faz, por esta ordem:

1. gera um par de credenciais de teste e escolhe uma porta livre em 127.0.0.1;
2. levanta `infra/compose/docker-compose.storage.yml` (SeaweedFS 4.48, fixado
   por *digest*, dados em `tmpfs`);
3. espera que o gateway S3 aceite um pedido **assinado**;
4. corre, contra esse servidor: a escrita de interoperabilidade do lado Python,
   a suite TypeScript (bateria de contrato + testes de capacidade) e a suite
   Python (bateria de contrato + leitura de interoperabilidade + o off-boarding
   com chaves fora da forma canonica, KAM-304), e a prova da cifra em repouso
   (KAM-566);
5. apaga o contentor, corra o que correr.

So biblioteca padrao, e nao precisa do `.venv`: o `kamba_core` nao tem
dependencias.

**Corre no *gate* 5 desde o KAM-335** (`make ci-5`, que ainda nao bloqueia: ligar
o *gate* e decisao do fundador). Corre-se tambem a mao, quando se mexe em
`storage/`, e o resultado da primeira execucao esta em
`docs/evidencia/KAM-011-seaweedfs.md`. O que corre no *gate* 4 e a mesma bateria
sobre o *fake* e sobre um servidor S3 em memoria.

As credenciais passam pelo ambiente, nunca pela linha de comandos, e nao sao
escritas em ficheiro nenhum.
"""

from __future__ import annotations

import argparse
import base64
import io
import os
import secrets as _aleatorio
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent.parent
COMPOSE = RAIZ / "infra" / "compose" / "docker-compose.storage.yml"
PY_SRC = RAIZ / "libs" / "py-core" / "src"
PY_TESTES = RAIZ / "libs" / "py-core" / "tests" / "integracao"
TS_PACOTE = RAIZ / "packages" / "core-ts"
TS_SUITE = "tests/integracao/storage.s3real.test.ts"
#: KAM-252: a credencial do painel, so de escrita na `media_imagem`, recusada no servidor.
TS_SUITE_DO_PAINEL = "tests/integracao/storage.painel.s3real.test.ts"

#: Imagem em que a suite TypeScript corre quando a maquina nao tem `node`. E a
#: dos `Dockerfile` dos servicos, fixada por digest e declarada em
#: `ci/supply-chain/imagens.yaml` (`fontes_adicionais`): `make supply-chain`
#: falha se o digest daqui deixar de ser o do inventario (KAM-067).
IMAGEM_NODE = (
    "ghcr.io/albinojimy/kamba/espelho/node:24.21.0-trixie-slim"
    "@sha256:173f125896c3b47ddf056734c7ea789d04595a6a08769a8f78e0df642781fb66"
)

#: As variaveis de segredo, pelo nome que o `EnvSecretProvider` le: o par do
#: `StorageProvider` e, desde o KAM-252, o do painel.
SEGREDOS = (
    "KAMBA_SECRET_STORAGE_ACCESS_KEY_ID", "KAMBA_SECRET_STORAGE_SECRET_ACCESS_KEY",
    "KAMBA_SECRET_STORAGE_PAINEL_ACCESS_KEY_ID", "KAMBA_SECRET_STORAGE_PAINEL_SECRET_ACCESS_KEY",
)

BUCKET = "kamba-contrato"
REGIAO = "us-east-1"

sys.path.insert(0, str(PY_SRC))


def porta_livre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def esperar_pelo_s3(endpoint: str, ambiente: dict[str, str], limite_s: float) -> None:
    """Espera ate o gateway aceitar um pedido assinado (criar o *bucket*)."""
    from kamba_core.storage.s3 import PedidoHttp, transporte_por_http
    from kamba_core.storage.sigv4 import Credenciais, assinar_pedido

    credenciais = Credenciais(
        ambiente["KAMBA_SECRET_STORAGE_ACCESS_KEY_ID"],
        ambiente["KAMBA_SECRET_STORAGE_SECRET_ACCESS_KEY"],
    )
    url = f"{endpoint}/{BUCKET}"
    fim = time.monotonic() + limite_s
    ultimo = "sem resposta"
    while time.monotonic() < fim:
        cabecalhos = assinar_pedido(
            metodo="PUT",
            url=url,
            credenciais=credenciais,
            regiao=REGIAO,
            agora=datetime.now(UTC),
        )
        del cabecalhos["host"]
        try:
            resposta = transporte_por_http(5)(PedidoHttp("PUT", url, cabecalhos, b""))
            b"".join(resposta.corpo)
            if resposta.estado in (200, 409):
                return
            ultimo = f"HTTP {resposta.estado}"
        except OSError as erro:
            ultimo = type(erro).__name__
        time.sleep(1)
    raise SystemExit(f"o gateway S3 nao ficou pronto em {limite_s:.0f} s ({ultimo})")


def correr(titulo: str, comando: list[str], ambiente: dict[str, str], cwd: Path) -> bool:
    print(f"\n==> {titulo}", flush=True)
    return subprocess.run(comando, env=ambiente, cwd=cwd, check=False).returncode == 0


def prova_da_cifra(endpoint: str, ambiente: dict[str, str], compose: list[str]) -> bool:
    """KAM-566: o que o `StorageProvider` escreve nao esta em claro no disco do servidor, nem a KEK.

    O controlo e um objecto escrito a mao **sem** o pedido de cifra: tem de se achar em claro.
    Sem ele, um `grep` que nao procurasse nada dava verde. Os octetos sao aleatorios, porque o
    SeaweedFS comprime o que e repetitivo e a marca desaparecia sem cifra nenhuma.
    """
    from kamba_core.storage.motor import MetaBruta
    from kamba_core.storage.s3 import MotorS3, PedidoHttp, transporte_por_http
    from kamba_core.storage.sigv4 import Credenciais, assinar_pedido

    print("\n==> cifra em repouso: o disco do servidor (KAM-566)", flush=True)
    credenciais = Credenciais(
        ambiente["KAMBA_SECRET_STORAGE_ACCESS_KEY_ID"],
        ambiente["KAMBA_SECRET_STORAGE_SECRET_ACCESS_KEY"],
    )

    def corpo(marca: str) -> bytes:
        return b"".join(marca.encode() + os.urandom(200) for _ in range(500))

    marcas = {n: f"KAM566-{n}-{_aleatorio.token_hex(8)}" for n in ("cifrado", "partes", "controlo")}
    pasta = "t/00000000-0000-4000-8000-000000000566/audio/2026/12"
    motor = MotorS3(
        endpoint=endpoint, bucket=BUCKET, regiao=REGIAO, credenciais=lambda: credenciais,
        tamanho_da_parte=5 * 1024 * 1024,
    )
    lidos = True
    for nome, dados in (
        ("cifrado", corpo(marcas["cifrado"])),
        ("partes", corpo(marcas["partes"]) + os.urandom(5 * 1024 * 1024)),
    ):
        motor.put(f"{pasta}/{nome}", [dados], MetaBruta("audio/ogg", {}))
        lidos &= b"".join(motor.get(f"{pasta}/{nome}")) == dados
    url = f"{endpoint}/{BUCKET}/{pasta}/controlo"
    controlo = corpo(marcas["controlo"])
    cabecalhos = assinar_pedido(
        metodo="PUT", url=url, corpo=controlo, credenciais=credenciais, regiao=REGIAO,
        agora=datetime.now(UTC),
    )
    del cabecalhos["host"]
    estado = transporte_por_http(30)(PedidoHttp("PUT", url, cabecalhos, controlo)).estado

    # A pasta sai inteira e procura-se aqui: a KEK em argumento ficava na lista de processos do contentor,
    # e o `grep` nao a achava em bytes.
    kek = ambiente["KAMBA_SECRET_STORAGE_SSE_KEK"]
    formas = {n: (m.encode(),) for n, m in marcas.items()}
    formas["kek"] = (kek.encode(), kek.upper().encode(), bytes.fromhex(kek), base64.b64encode(bytes.fromhex(kek)))
    copia = subprocess.run(
        [*compose, "exec", "-T", "seaweedfs", "tar", "-cf", "-", "/data"],
        env=ambiente, check=False, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    ).stdout
    contagem = dict.fromkeys(formas, 0)
    with tarfile.open(fileobj=io.BytesIO(copia)) as pasta_do_servidor:
        for membro in pasta_do_servidor:
            if membro.isfile():
                conteudo = pasta_do_servidor.extractfile(membro).read()
                for nome, agulhas in formas.items():
                    contagem[nome] += any(a in conteudo for a in agulhas)
    print(f"    lidos iguais: {lidos}; controlo sem cifra: HTTP {estado}; ficheiros com cada marca: {contagem}")
    return (
        lidos and estado == 200 and contagem["controlo"] > 0
        and not any(contagem[n] for n in ("cifrado", "partes", "kek"))
    )


def comando_ts(
    endpoint_no_host: str, porta: int, ambiente: dict[str, str], suite: str = TS_SUITE
) -> tuple[list[str], dict[str, str]]:
    """O comando da suite TypeScript: `node` da maquina, ou um contentor."""
    if shutil.which("node"):
        return ["node", "--test", suite], {**ambiente, "KAMBA_STORAGE_ENDPOINT": endpoint_no_host}
    # Dentro de um contentor, o servidor publicado em 127.0.0.1 do anfitriao
    # chama-se `host.docker.internal`. As variaveis passam por nome (`-e NOME`),
    # para o valor nao aparecer na linha de comandos.
    passadas = sorted(
        n for n in ambiente if n.startswith("KAMBA_STORAGE_") or n in (*SEGREDOS, "KAMBA_ENV")
    )
    comando = [
        "docker", "run", "--rm",
        "--add-host", "host.docker.internal:host-gateway",
        "-v", f"{RAIZ}:/repo:ro",
        "-w", "/repo/packages/core-ts",
    ]  # fmt: skip
    for nome in passadas:
        comando += ["-e", nome]
    comando += [IMAGEM_NODE, "node", "--test", suite]
    return comando, {
        **ambiente,
        "KAMBA_STORAGE_ENDPOINT": f"http://host.docker.internal:{porta}",
        # O Git Bash do Windows reescreve argumentos que parecem caminhos.
        "MSYS_NO_PATHCONV": "1",
    }


def main() -> int:
    analisador = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    analisador.add_argument("--manter", action="store_true", help="nao apaga o contentor no fim")
    analisador.add_argument(
        "--so", choices=("ts", "py", "painel"),
        help="corre so uma das suites (painel: so a da credencial do painel, KAM-252)",
    )
    opcoes = analisador.parse_args()

    if shutil.which("docker") is None:
        raise SystemExit("FALTA docker: a suite levanta um SeaweedFS num contentor.")

    porta = porta_livre()
    endpoint = f"http://127.0.0.1:{porta}"
    projecto = f"kamba-storage-contrato-{os.getpid()}"
    ambiente = {
        **os.environ,
        "KAMBA_ENV": "dev",
        "KAMBA_STORAGE_PORT": str(porta),
        "KAMBA_STORAGE_ENDPOINT": endpoint,
        "KAMBA_STORAGE_BUCKET": BUCKET,
        "KAMBA_STORAGE_REGION": REGIAO,
        "KAMBA_STORAGE_DESTINO_COUNTRY": "AO",
        "KAMBA_STORAGE_DESTINO_PROVIDER": "seaweedfs_contrato",
        "KAMBA_SECRET_STORAGE_ACCESS_KEY_ID": f"kamba-contrato-{_aleatorio.token_hex(4)}",
        "KAMBA_SECRET_STORAGE_SECRET_ACCESS_KEY": _aleatorio.token_hex(24),
        "KAMBA_SECRET_STORAGE_PAINEL_ACCESS_KEY_ID": f"kamba-painel-{_aleatorio.token_hex(4)}",
        "KAMBA_SECRET_STORAGE_PAINEL_SECRET_ACCESS_KEY": _aleatorio.token_hex(24),
        "KAMBA_SECRET_STORAGE_SSE_KEK": _aleatorio.token_hex(32),
        "PYTHONPATH": str(PY_SRC),
    }
    # O SeaweedFS vem pelo espelho no GHCR, com o mesmo digest: o compose fica
    # com o nome de origem, e o CI nao vai ao Docker Hub (KAM-067).
    sys.path.insert(0, str(RAIZ / "tools"))
    from supply_chain.espelho import sobreposicao

    espelho = Path(tempfile.gettempdir()) / f"{projecto}-espelho.yml"
    espelho.write_text(sobreposicao(RAIZ, COMPOSE.relative_to(RAIZ).as_posix()), encoding="utf-8")
    compose = ["docker", "compose", "-p", projecto, "-f", str(COMPOSE), "-f", str(espelho)]

    print(f"==> SeaweedFS descartavel em {endpoint} (projecto {projecto})", flush=True)
    resultados: dict[str, bool] = {}
    try:
        subprocess.run([*compose, "up", "--detach", "--wait"], env=ambiente, check=True)
        esperar_pelo_s3(endpoint, ambiente, 120)

        python = [sys.executable, "-m", "unittest", "discover", "-s", str(PY_TESTES), "-t", str(PY_TESTES)]
        if opcoes.so not in ("ts", "painel"):
            resultados["interoperabilidade: Python escreve"] = correr(
                "Python escreve o objecto de interoperabilidade",
                [*python, "-k", "InteropEscreve"],
                ambiente,
                RAIZ,
            )
        if opcoes.so not in ("py", "painel"):
            comando, ambiente_ts = comando_ts(endpoint, porta, ambiente)
            resultados["suite TypeScript"] = correr(
                "suite TypeScript: bateria de contrato e testes de capacidade",
                comando,
                ambiente_ts,
                TS_PACOTE,
            )
        if opcoes.so != "py":
            comando, ambiente_ts = comando_ts(endpoint, porta, ambiente, TS_SUITE_DO_PAINEL)
            resultados["suite TypeScript do painel (KAM-252)"] = correr(
                "suite TypeScript: a credencial do painel recusada no servidor",
                comando,
                ambiente_ts,
                TS_PACOTE,
            )
        if opcoes.so not in ("ts", "painel"):
            # KAM-304: o off-boarding com chaves fora da forma canonica, no servidor.
            selector = ["-k", "ContratoNoServidorReal", "-k", "AAssinaturaEVerificada",
                        "-k", "ChavesForaDaFormaNoServidorReal"]
            if opcoes.so is None:
                selector += ["-k", "InteropLe"]
            resultados["suite Python"] = correr(
                "suite Python: bateria de contrato",
                [*python, "-v", *selector],
                ambiente,
                RAIZ,
            )
        if opcoes.so is None:
            resultados["cifra em repouso (KAM-566)"] = prova_da_cifra(endpoint, ambiente, compose)
    finally:
        if opcoes.manter:
            print(f"\n(contentor mantido; para o apagar: docker compose -p {projecto} down -v)")
        else:
            subprocess.run(
                [*compose, "down", "--volumes", "--timeout", "5"],
                env=ambiente,
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            espelho.unlink(missing_ok=True)

    print("\n==> resultado")
    for nome, passou in resultados.items():
        print(f"    {'verde   ' if passou else 'VERMELHO'} {nome}")
    if not resultados or not all(resultados.values()):
        print("\nstorage-contrato: VERMELHO.")
        return 1
    print("\nstorage-contrato: verde.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
