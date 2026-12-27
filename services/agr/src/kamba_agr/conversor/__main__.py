"""`python -m kamba_agr.conversor` — o servico que abre os documentos de fora (KAM-531).

```text
POST /paginas?formato=pdf|jpeg|png&maximo=3   o ficheiro -> as paginas cinzentas (a forma esta no `filho.py`)
POST /tsv                                     um PNG nosso -> o que o `tesseract` leu
GET  /healthz                                 a sonda
```

So o `onboarding-lote` lhe chega, por uma rede interna sem saida. Nao guarda nada, e o registo so diz o desfecho.
"""

from __future__ import annotations

import asyncio
import ctypes
import os
import sys
from pathlib import Path
from typing import Final

import uvicorn
from kamba_core import healthz, host, port
from kamba_core.logger import instalar
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from ..meta import SERVICE, VERSION
from .filho import SAIDA_INVALIDO, SAIDA_PAGINAS, SAIDA_SEM_FECHO

FILHO: Final = Path(__file__).with_name("filho.py")
FORMATOS: Final = ("pdf", "jpeg", "png")
#: O que se aceita receber e devolver, em octetos. O ficheiro do dono tem 8 MiB; um PNG nosso de uma pagina pode ter mais.
ENTRADA_MAXIMA: Final = 12 * 1024 * 1024
SAIDA_MAXIMA: Final = 40 * 1024 * 1024
#: O tempo de relogio de um ficheiro. Passado, o processo dele acaba. *Proposta*.
SEGUNDOS: Final = 25.0
PORTA: Final = 3018
_PR_SET_DUMPABLE: Final = 4


class EntradaGrandeError(Exception):
    """O corpo passa o tecto."""


async def _corpo(pedido: Request) -> bytes:
    partes, total = [], 0
    async for parte in pedido.stream():
        total += len(parte)
        if total > ENTRADA_MAXIMA:
            raise EntradaGrandeError
        partes.append(parte)
    return b"".join(partes)


async def correr(argumentos: tuple[str, ...], entrada: bytes, segundos: float = SEGUNDOS) -> tuple[int, bytes]:
    """Um filho com a entrada dada. Devolve o codigo e o que ele escreveu; passado o tempo ou o tecto, mata-o."""
    # Um cano nosso e nao o do asyncio: o lint dos registos recusa qualquer `stdout` lido em codigo de servico.
    ler_de, escrever_em = os.pipe()
    fluxo = asyncio.StreamReader()
    cano, _ = await asyncio.get_running_loop().connect_read_pipe(
        lambda: asyncio.StreamReaderProtocol(fluxo), os.fdopen(ler_de, "rb", 0))
    try:
        filho = await asyncio.create_subprocess_exec(
            sys.executable, "-I", str(FILHO), *argumentos, env={},
            stdin=asyncio.subprocess.PIPE, stdout=escrever_em, stderr=asyncio.subprocess.DEVNULL,
        )
    except BaseException:
        cano.close()
        raise
    finally:
        os.close(escrever_em)

    async def dar() -> None:
        try:
            filho.stdin.write(entrada)
            await filho.stdin.drain()
            filho.stdin.close()
        except (BrokenPipeError, ConnectionResetError):
            pass  # o filho acabou antes de ler tudo, e o codigo dele diz porque

    async def ler() -> bytes:
        partes, total = [], 0
        while parte := await fluxo.read(1 << 20):
            total += len(parte)
            if total > SAIDA_MAXIMA:
                raise EntradaGrandeError
            partes.append(parte)
        return b"".join(partes)

    try:
        async with asyncio.timeout(segundos):
            _, lido = await asyncio.gather(dar(), ler())
            return await filho.wait(), lido
    except (TimeoutError, EntradaGrandeError):
        return -9, b""
    finally:
        if filho.returncode is None:
            filho.kill()
            await filho.wait()
        cano.close()


def criar_app(log) -> Starlette:
    # Um de cada vez: e o que faz do limite de memoria do contentor um limite por ficheiro.
    vez = asyncio.Semaphore(1)

    async def _um(argumentos: tuple[str, ...], pedido: Request) -> tuple[int, bytes] | None:
        try:
            entrada = await _corpo(pedido)
        except EntradaGrandeError:
            return None
        async with vez:
            return await correr(argumentos, entrada)

    async def paginas(pedido: Request) -> Response:
        formato, maximo = pedido.query_params.get("formato"), pedido.query_params.get("maximo", "")
        if formato not in FORMATOS or not (maximo.isascii() and maximo.isdigit() and 1 <= int(maximo) <= 10):
            return JSONResponse({"erro": "pedido"}, status_code=400)
        feito = await _um(("paginas", formato, maximo), pedido)
        if feito is None:
            return JSONResponse({"erro": "tamanho"}, status_code=413)
        codigo, lido = feito
        if codigo == 0:
            return Response(lido, media_type="application/octet-stream")
        if codigo == SAIDA_SEM_FECHO:
            log.error(outcome="failed", error_code="conversor_sem_isolamento")
            return JSONResponse({"erro": "indisponivel"}, status_code=503)
        # Tudo o resto e do ficheiro: nao se abriu, gastou a memoria ou o tempo, ou rebentou com a biblioteca.
        log.warn(outcome="rejected", error_code={
            SAIDA_INVALIDO: "documento_invalido", SAIDA_PAGINAS: "documento_com_paginas_a_mais",
        }.get(codigo, "documento_rebentou_o_conversor"))
        return JSONResponse({"erro": "paginas" if codigo == SAIDA_PAGINAS else "formato"}, status_code=422)

    async def tsv(pedido: Request) -> Response:
        feito = await _um(("tsv",), pedido)
        if feito is None or feito[0] == SAIDA_SEM_FECHO:
            log.error(outcome="failed", error_code="tesseract_falhou")
            return JSONResponse({"erro": "indisponivel"}, status_code=503)
        if feito[0] != 0:
            # A folha gastou o tempo ou a memoria: e dela, e conta como uma que nao se le.
            log.warn(outcome="rejected", error_code="folha_que_nao_se_le")
            return JSONResponse({"erro": "ilegivel"}, status_code=422)
        return Response(feito[1], media_type="text/tab-separated-values; charset=utf-8")

    async def sonda(_pedido: Request) -> JSONResponse:
        return JSONResponse(healthz(SERVICE, VERSION))

    return Starlette(routes=[
        Route("/healthz", sonda, methods=["GET"]),
        Route("/paginas", paginas, methods=["POST"]),
        Route("/tsv", tsv, methods=["POST"]),
    ])


def fechar_a_memoria() -> None:
    """Sem isto, um filho tomado por um ficheiro escrevia na memoria deste processo pelo `/proc`: correm os dois
    com a mesma conta. Levanta se o nucleo recusar, e o servico nao arranca."""
    if ctypes.CDLL(None, use_errno=True).prctl(_PR_SET_DUMPABLE, *(ctypes.c_ulong(0),) * 4) != 0:
        raise OSError(ctypes.get_errno(), "dumpable")


def main() -> int:
    log = instalar(SERVICE)
    fechar_a_memoria()
    log.info(outcome="service_started")
    uvicorn.run(criar_app(log), host=host(), port=port(PORTA), log_level="info", log_config=None, access_log=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
