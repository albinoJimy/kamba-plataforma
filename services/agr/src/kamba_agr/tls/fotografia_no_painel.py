"""O dono poe ou troca a fotografia de um produto no painel dele (KAM-614): conferir a imagem e guardar a copia.

    POST /internal/painel/fotografia-do-produto
    x-kamba-tenant: <a loja da sessao>    idempotency-key: <o UUID do envio>    x-kamba-sku: <o produto, em percentagem>
    <os octetos da imagem, JPEG ou PNG>

A resposta leva a chave da copia, e **quem a poe no produto e o painel**, pelo COM, como o dono: este processo nao escreve
no Registo por ele. A credencial e a do painel (KAM-223).

shortcut: a conta dos envios e de cada processo, e em memoria: com duas replicas o tecto dobra; rever quando o gasto da
visao por loja o pedir.
"""

from __future__ import annotations

import hashlib
import re
import time
from collections import deque
from collections.abc import Callable
from typing import Any, Final
from urllib.parse import unquote

from kamba_core import tenant_guard
from kamba_core.catalogo.fotografia import FotografiaDoProduto, FotoPorConferir, FotoRecusada
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from ..catalogo.fonte import BYTES_MAXIMOS

ROTA: Final = "/internal/painel/fotografia-do-produto"
CABECALHO_DO_TENANT: Final = "x-kamba-tenant"
CABECALHO_DO_SKU: Final = "x-kamba-sku"
CABECALHO_DO_ENVIO: Final = "idempotency-key"
_ENVIO: Final = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")

#: *Proposta*. Cada envio paga uma leitura da visao, do mesmo tecto de gasto que serve os clientes da loja.
ENVIOS_POR_HORA: Final = 20
_JANELA_S: Final = 3600.0

#: O SHA-256 dos desenhos de ensaio (KAM-049), as unicas imagens que entram fora de `prod`: o `DESENHO` da medicao
#: `tools/k3s_staging/foto_do_produto.py`. Vem do codigo, e nunca do pedido: quem envia nao declara nada.
DESENHOS_DE_ENSAIO: Final = frozenset({"9e9b7251ffa9f45467dcf804d8fe927615bd19daec8bdcd5ba80078c1ec6404b"})

#: O nome que o produto tem agora: uma pessoa aprovou-o, e o motor tinha-o travado por esta mesma regra (KAM-503).
SQL_APROVADA: Final = (
    "SELECT 1 FROM platform.offer_terms o JOIN platform.screening_decision d "
    "ON d.tenant_id = o.tenant_id AND d.sujeito_tipo = 'produto' AND d.sujeito_ref = o.sku "
    "WHERE o.tenant_id = %s::uuid AND o.sku = %s AND o.deleted_at IS NULL "
    "AND platform.oferta_publicavel(o.tenant_id, o.sku, o.nome) IS NULL "
    "AND d.origem <> 'humano' AND %s = ANY(d.regras) "
    "AND d.conteudo_sha256 = platform.conteudo_sha256_do_produto(coalesce((SELECT c.sujeito_ref "
    "FROM platform.screening_decision c WHERE c.tenant_id = o.tenant_id AND c.sujeito_tipo = 'categoria' "
    "ORDER BY c.criado_at DESC, c.id DESC LIMIT 1), ''), o.nome) "
    "AND EXISTS (SELECT 1 FROM platform.screening_decision h WHERE h.tenant_id = d.tenant_id "
    "AND h.sujeito_tipo = 'produto' AND h.sujeito_ref = d.sujeito_ref AND h.conteudo_sha256 = d.conteudo_sha256 "
    "AND h.versao_politica = d.versao_politica AND h.origem = 'humano' AND h.decisao = 'permitida') LIMIT 1"
)


def aprovada_por_uma_pessoa(ligar: Callable[[], Any]) -> Callable[[str, str, str], bool]:
    def aprovada(tenant_id: str, sku: str, regra: str) -> bool:
        ligacao = ligar()
        try:
            with tenant_guard.tx(ligacao, tenant_id) as cursor:
                cursor.execute(SQL_APROVADA, (tenant_id, sku, regra))
                return cursor.fetchone() is not None
        finally:
            ligacao.close()

    return aprovada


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

    async def preparar(self, tenant_id: str, corpo: bytes, envio: str, sku: str) -> str | None:
        """A chave da copia, ou `None` se a loja ja tem um envio a meio ou passou o tecto."""
        if not self._entra(tenant_id):
            return None
        sintetica = hashlib.sha256(corpo).hexdigest() in DESENHOS_DE_ENSAIO
        try:
            return await run_in_threadpool(self._servico.preparar, tenant_id, corpo, envio, sku, sintetica=sintetica)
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
    | a loja, o envio ou o produto sem forma, ou nenhuma imagem | 400 `corpo_invalido` |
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
        sku = unquote(pedido.headers.get(CABECALHO_DO_SKU, ""))
        if not tenant_id or not _ENVIO.fullmatch(envio) or not 0 < len(sku) <= 200:
            return JSONResponse({"outcome": "corpo_invalido"}, status_code=400)
        if painel is None:
            return JSONResponse({"outcome": "painel_por_ligar"}, status_code=503)
        corpo = await _ler_ate(pedido, BYTES_MAXIMOS)
        if corpo is None:
            return JSONResponse({"outcome": "corpo_grande"}, status_code=413)
        if not corpo:
            return JSONResponse({"outcome": "corpo_invalido"}, status_code=400)
        try:
            chave = await painel.preparar(tenant_id, corpo, envio, sku)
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
