"""O dono poe ou troca a fotografia de um produto no painel dele (KAM-614): conferir a imagem e guardar a copia.

    POST /internal/painel/fotografia-do-produto
    x-kamba-tenant: <a loja da sessao>    idempotency-key: <o UUID do envio>
    <os octetos da imagem, JPEG ou PNG>

A resposta leva a chave da copia, e **quem a poe no produto e o painel**, pelo COM, como o dono: este processo nao escreve
no Registo por ele. A credencial e a do painel (KAM-223).

shortcut: a conta dos envios e de cada processo, e em memoria: com duas replicas o tecto dobra; rever quando o gasto da
visao por loja o pedir.
"""

from __future__ import annotations

import re
import time
from collections import deque
from collections.abc import Callable
from typing import Final

from kamba_core import tenant_guard
from kamba_core.catalogo.fotografia import FotografiaDoProduto, FotoPorConferir, FotoRecusada
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from ..catalogo.fonte import BYTES_MAXIMOS

ROTA: Final = "/internal/painel/fotografia-do-produto"
CABECALHO_DO_TENANT: Final = "x-kamba-tenant"
CABECALHO_DO_ENVIO: Final = "idempotency-key"
_ENVIO: Final = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")

#: *Proposta*. Cada envio paga uma leitura da visao, do mesmo tecto de gasto que serve os clientes da loja.
ENVIOS_POR_HORA: Final = 20
_JANELA_S: Final = 3600.0


class FotografiaNoPainel:
    """Um envio de cada vez por loja, e no maximo `ENVIOS_POR_HORA`."""

    def __init__(self, servico: FotografiaDoProduto, *, relogio: Callable[[], float] = time.monotonic) -> None:
        self._servico = servico
        self._relogio = relogio
        self._em_curso: set[str] = set()
        self._envios: dict[str, deque[float]] = {}

    def _entra(self, tenant_id: str) -> bool:
        agora = self._relogio()
        for loja, envios in list(self._envios.items()):
            while envios and envios[0] <= agora - _JANELA_S:
                envios.popleft()
            if not envios:
                del self._envios[loja]
        envios = self._envios.setdefault(tenant_id, deque())
        if tenant_id in self._em_curso or len(envios) >= ENVIOS_POR_HORA:
            return False
        envios.append(agora)
        self._em_curso.add(tenant_id)
        return True

    async def preparar(self, tenant_id: str, corpo: bytes, envio: str) -> str | None:
        """A chave da copia, ou `None` se a loja ja tem um envio a meio ou passou o tecto."""
        if not self._entra(tenant_id):
            return None
        try:
            return await run_in_threadpool(self._servico.preparar, tenant_id, corpo, envio)
        finally:
            self._em_curso.discard(tenant_id)


async def _ler_ate(pedido: Request, maximo: int) -> bytes | None:
    partes: list[bytes] = []
    lidos = 0
    async for parte in pedido.stream():
        lidos += len(parte)
        if lidos > maximo:
            return None
        partes.append(parte)
    return b"".join(partes)


def rotas(
    credencial: Callable[[], str] | None,
    painel: FotografiaNoPainel | None,
    aviso: Callable[[str], None] = lambda _motivo: None,
) -> list[Route]:
    """A rota. `credencial` e o `agr_painel_token`; sem ela, 401.

    | Caso | Estado |
    |---|---|
    | sem credencial, credencial errada, ou por configurar | 401 |
    | a loja ou o envio sem forma, ou nenhuma imagem | 400 `corpo_invalido` |
    | mais octetos do que o MED aceita | 413 `corpo_grande` |
    | a `KAMBA_FOTO_DO_PRODUTO` desligada, ou sem COM | 503 `painel_por_ligar` |
    | outro envio a meio, ou o tecto por hora | 429 `ocupado` |
    | a imagem nao serve | 200 `recusada`, com o `motivo` |
    | nao se conseguiu conferir nem guardar | 503 `por_conferir`, com o `motivo` |
    | guardada | 200 `guardada`, com a `foto_ref` |
    """
    # Dentro da funcao: o `api_interna` arrasta o grafo, que esta rota nao precisa.
    from ..api_interna import _autenticado_ou_fechado, _nao_autorizado

    async def fotografia_do_produto(pedido: Request) -> JSONResponse:
        if not _autenticado_ou_fechado(pedido, credencial):
            return _nao_autorizado()
        envio = pedido.headers.get(CABECALHO_DO_ENVIO, "")
        try:
            tenant_id = tenant_guard.normalizar_tenant(pedido.headers.get(CABECALHO_DO_TENANT, ""))
        except Exception:  # noqa: BLE001 — uma loja sem forma e um pedido invalido
            tenant_id = ""
        if not tenant_id or not _ENVIO.fullmatch(envio):
            return JSONResponse({"outcome": "corpo_invalido"}, status_code=400)
        if painel is None:
            return JSONResponse({"outcome": "painel_por_ligar"}, status_code=503)
        corpo = await _ler_ate(pedido, BYTES_MAXIMOS)
        if corpo is None:
            return JSONResponse({"outcome": "corpo_grande"}, status_code=413)
        if not corpo:
            return JSONResponse({"outcome": "corpo_invalido"}, status_code=400)
        try:
            chave = await painel.preparar(tenant_id, corpo, envio)
        except FotoRecusada as erro:
            return JSONResponse({"outcome": "recusada", "motivo": erro.motivo})
        except FotoPorConferir as erro:
            aviso(erro.motivo)
            return JSONResponse({"outcome": "por_conferir", "motivo": erro.motivo}, status_code=503)
        except Exception as erro:  # noqa: BLE001 — so a classe: a mensagem pode levar a chave
            aviso(type(erro).__name__)
            return JSONResponse({"outcome": "por_conferir", "motivo": "erro"}, status_code=503)
        if chave is None:
            return JSONResponse({"outcome": "ocupado"}, status_code=429)
        return JSONResponse({"outcome": "guardada", "foto_ref": chave})

    return [Route(ROTA, fotografia_do_produto, methods=["POST"])]
