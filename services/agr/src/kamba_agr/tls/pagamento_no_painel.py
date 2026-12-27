"""O dono confirma um pagamento manual no painel dele (KAM-410).

    POST /internal/painel/confirmar-pagamento
    {"tenant_id", "numero_publico", "valor", "chave"}

**A regra e a do WhatsApp**: a mesma porta, a mesma escolha da cobranca, o mesmo leitor do valor e as
mesmas funcoes da base, com a auditoria, os limites e a segunda pessoa delas. Quem confirma e o
contacto do dono da loja, e a `manual_confirmations` distingue os dois canais pelo prefixo do
`canal_msg_id`.

O tenant e o da sessao do painel, que o `onboarding-web` poe no corpo, com a credencial dele
(KAM-223). A resposta leva codigos, sem frases nem valores: os textos sao do painel, e o total nunca
se diz a quem confirma (KAM-403).

A `chave` e uma por resposta que o dono da, como a mensagem no WhatsApp. O mesmo pedido repetido traz
a mesma, e devolve o que ficou decidido.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from typing import Any, Final

from kamba_core import tenant_guard
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from . import pagamento_manual as pm
from .resposta_no_painel import PREFIXO_DO_PAINEL

ROTA: Final = "/internal/painel/confirmar-pagamento"

#: A flag, no `agr` e no `onboarding-web`. So `ligada` a liga.
VARIAVEL_DE_CONFIRMAR_NO_PAINEL: Final = "KAMBA_CONFIRMAR_NO_PAINEL"


def ligado() -> bool:
    """O dono tem a pagina do pagamento no painel? Sem ela, nenhum aviso o manda la (KAM-507).

    Com a flag ligada o arranque exige a credencial do painel, e o `k3s_staging check` exige a ligacao
    dos dois lados: por isso basta le-la.
    """
    return os.environ.get(VARIAVEL_DE_CONFIRMAR_NO_PAINEL, "") == "ligada"


CORPO_MAXIMO: Final = 1024
_CAMPOS: Final = frozenset({"tenant_id", "numero_publico", "valor", "chave"})
_NUMERO: Final = re.compile(r"[0-9A-HJKMNP-TV-Z]{8}")
_CHAVE: Final = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")

#: A confirmacao que esta chave ja gravou neste pedido: um pedido repetido encontra a cobranca ja
#: fechada, e tem de ouvir o que ficou decidido.
SQL_DA_CHAVE: Final = (
    "SELECT c.id, c.metodo FROM platform.manual_confirmations m "
    "JOIN platform.payment_charges c ON c.tenant_id = m.tenant_id AND c.id = m.charge_id "
    "JOIN platform.orders_mirror o ON o.tenant_id = c.tenant_id AND o.id = c.order_id "
    "WHERE m.tenant_id = %s AND m.canal_msg_id = %s AND o.numero_publico = %s LIMIT 1"
)


class CorpoInvalidoError(ValueError):
    """O corpo nao tem a forma da rota."""


def _ler(corpo_cru: bytes) -> tuple[str, str, int, str]:
    if len(corpo_cru) > CORPO_MAXIMO:
        raise CorpoInvalidoError("corpo_grande")
    try:
        corpo = json.loads(corpo_cru)
    except ValueError:
        raise CorpoInvalidoError("json") from None
    if not isinstance(corpo, dict) or set(corpo) != _CAMPOS:
        raise CorpoInvalidoError("campos")
    if not all(isinstance(v, str) for v in corpo.values()):
        raise CorpoInvalidoError("tipos")
    try:
        tenant_id = tenant_guard.normalizar_tenant(corpo["tenant_id"])
    except Exception:  # noqa: BLE001 — um tenant sem forma e um corpo invalido
        raise CorpoInvalidoError("tenant") from None
    if not _NUMERO.fullmatch(corpo["numero_publico"]):
        raise CorpoInvalidoError("numero")
    if not _CHAVE.fullmatch(corpo["chave"]):
        raise CorpoInvalidoError("chave")
    lido = pm.ler_mensagem_do_dono(corpo["valor"])
    if lido is None or lido[0] is not None:
        raise CorpoInvalidoError("valor")
    return tenant_id, corpo["numero_publico"], lido[1], PREFIXO_DO_PAINEL + corpo["chave"]


class PagamentoNoPainel:
    """A confirmacao, sobre a porta que o turno do dono usa."""

    __slots__ = ("_porta", "_abrir")

    def __init__(self, porta: Any, abrir_ligacao: Callable[[], Any]) -> None:
        self._porta = porta
        self._abrir = abrir_ligacao

    def _de_quem(self, tenant_id: str, numero: str, canal_msg_id: str) -> tuple[str | None, Any]:
        """O contacto do dono, e a cobranca que esta chave ja decidiu."""
        ligacao = self._abrir()
        try:
            with tenant_guard.tx(ligacao, tenant_id) as cursor:
                cursor.execute(pm.SQL_DONO_DO_TENANT, (tenant_id,))
                dono = cursor.fetchone()
                cursor.execute(SQL_DA_CHAVE, (tenant_id, canal_msg_id, numero))
                feita = cursor.fetchone()
        finally:
            ligacao.close()
        return (None if dono is None else str(dono[0])), feita

    async def confirmar(self, tenant_id: str, numero: str, valor_minor: int, canal_msg_id: str) -> dict[str, Any]:
        dono, feita = await run_in_threadpool(self._de_quem, tenant_id, numero, canal_msg_id)
        if dono is None:
            return {"outcome": "nao_encontrado"}
        if feita is not None:
            alvo = pm.Pendente(None, str(feita[0]), numero, feita[1] == pm.METODO_EM_NUMERARIO)
        else:
            # A mesma escolha do no `confirm` do dono: o numerario pelo numero, e o resto pelo que
            # espera por ele.
            em_numerario = await self._porta.numerario(tenant_id, dono, numero)
            if em_numerario is not None and em_numerario.pendente is None:
                return {"outcome": "ja_pago" if em_numerario.pago else "fechado"}
            if em_numerario is not None:
                alvo = em_numerario.pendente
            else:
                pendentes = await self._porta.pendentes(tenant_id, dono)
                alvo = next((p for p in pendentes if p.numero_publico == numero), None)
            if alvo is None:
                return {"outcome": "nao_encontrado"}
        feito = await self._porta.confirmar(tenant_id, dono, alvo, canal_msg_id, valor_minor)
        await self._porta.respondido_no_painel(tenant_id, dono, alvo, feito.decisao, canal_msg_id)
        return {
            "outcome": "decidido",
            "decisao": feito.decisao,
            "motivo": feito.motivo,
            "estado": feito.estado,
            "segunda": feito.segunda,
            "numerario": feito.numerario,
            "incompletos": feito.incompletos,
        }


def rotas(
    credencial: Callable[[], str] | None,
    painel: PagamentoNoPainel | None,
    aviso: Callable[[str], None] = lambda _motivo: None,
) -> list[Route]:
    """A rota. `credencial` e o `agr_painel_token`; sem ela, 401.

    | Caso | Estado |
    |---|---|
    | sem credencial, credencial errada, ou por configurar | 401 |
    | corpo fora da forma, ou um valor que nao se le | 400 `corpo_invalido` |
    | a flag desligada | 503 `painel_por_ligar` |
    | a base nao respondeu, e nao se sabe se ficou | 503 `pagamento_indisponivel` |
    | o que a base decidiu | 200 `decidido` |
    | nada a confirmar | 200 `nao_encontrado`, `ja_pago` ou `fechado` |
    """
    # Dentro da funcao: o `api_interna` arrasta o grafo, que esta rota nao precisa.
    from ..api_interna import _autenticado_ou_fechado, _nao_autorizado

    async def confirmar_pagamento(pedido: Request) -> JSONResponse:
        if not _autenticado_ou_fechado(pedido, credencial):
            return _nao_autorizado()
        try:
            tenant_id, numero, valor_minor, canal_msg_id = _ler(await pedido.body())
        except CorpoInvalidoError as erro:
            return JSONResponse({"outcome": "corpo_invalido", "error_code": str(erro)}, status_code=400)
        if painel is None:
            return JSONResponse({"outcome": "painel_por_ligar"}, status_code=503)
        try:
            return JSONResponse(await painel.confirmar(tenant_id, numero, valor_minor, canal_msg_id))
        except Exception as erro:  # noqa: BLE001 — a mesma chave repete-se sem confirmar duas vezes
            # So a classe: a mensagem da base pode levar identificadores.
            aviso(type(erro).__name__)
            return JSONResponse({"outcome": "pagamento_indisponivel"}, status_code=503)

    return [Route(ROTA, confirmar_pagamento, methods=["POST"])]
