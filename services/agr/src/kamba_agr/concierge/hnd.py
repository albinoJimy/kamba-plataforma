"""O `postDraft` pela rede interna: o rascunho vai ao anfitriao do HND (KAM-377).

O molde e o do `ProvedorDoHnd` do handoff (`handoff/servico.py`): o cabecalho
`x-kamba-interno`, o tecto de 10 s e o mesmo transporte. O HND publica o
rascunho como nota privada na conversa do contacto no Chatwoot e responde 200
com o `external_id` dela; qualquer outra resposta — 503, 401, 5xx, rede em
baixo, cofre em falha — levanta `RascunhoIndisponivel`, que e a degradacao do
`docs/tecnica/01` §11.5 que o `ServicoDeRascunho` ja trata.

**Sem estado.** A idempotencia por `draft_id` e do HND (a marca na nota), pela
razao escrita no `handoff/servico.py`: um `dict` dos ja vistos era uma
propriedade deste processo, perdida no reinicio. Uma repeticao do no manda o
mesmo corpo, e o HND devolve a mesma conversa sem segunda nota.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

from ..handoff.servico import TIMEOUT_DO_HND_S, Transporte, _transporte_httpx
from .portas import RascunhoIndisponivel

#: A rota do anfitriao do HND no `worker-canal`.
ROTA_DO_RASCUNHO: Final = "/internal/rascunho"

#: O tecto do texto, o mesmo do HND (`TECTO_DA_MENSAGEM`, o corpo de uma mensagem
#: de texto da Graph). A pergunta corta-se aqui; o rascunho nao, porque o operador
#: tem de ver o que vai sair, e o HND recusa-o (400) se passar.
TECTO_DO_TEXTO: Final = 4_096


class RascunhoDoHnd:
    """A `PortaDeRascunho` sobre o `POST /internal/rascunho` do HND."""

    __slots__ = ("_url", "_credencial", "_transporte")

    def __init__(
        self,
        *,
        base: str,
        credencial: Callable[[], str],
        transporte: Transporte | None = None,
    ) -> None:
        self._url = base.rstrip("/") + ROTA_DO_RASCUNHO
        self._credencial = credencial
        self._transporte = _transporte_httpx if transporte is None else transporte

    def publicar(
        self,
        *,
        draft_id: str,
        tenant_id: str,
        contact_id: str,
        conversation_id: str,
        texto: str,
        motivos: tuple[str, ...] = (),
        pergunta: str = "",
    ) -> str:
        # Os `motivos` sao a lista fechada, que o HND tem de seu: nao atravessam.
        del motivos
        try:
            credencial = self._credencial()
            estado, corpo = self._transporte(
                self._url,
                {"x-kamba-interno": credencial},
                {
                    "draft_id": draft_id,
                    "tenant_id": tenant_id,
                    "contact_id": contact_id,
                    "conversation_id": conversation_id,
                    "texto": texto,
                    "pergunta": pergunta[:TECTO_DO_TEXTO],
                },
                TIMEOUT_DO_HND_S,
            )
        except RascunhoIndisponivel:
            raise
        except Exception as erro:  # noqa: BLE001 — cofre ou rede em falha e o HND indisponivel
            raise RascunhoIndisponivel("hnd_inalcancavel") from erro
        referencia = corpo.get("external_id")
        if estado != 200 or not isinstance(referencia, str) or not referencia:
            raise RascunhoIndisponivel(f"hnd_{estado}")
        return referencia


__all__ = ["ROTA_DO_RASCUNHO", "RascunhoDoHnd"]
