"""A morada de uma entrega, guardada pelo COM (KAM-395).

E uma **porta** das `Dependencias` do Vendedor, como a `carrinhos_guardados`, e nao uma tool:
nenhum modelo a ve. O que o cliente escreve passa por aqui para o COM, que o cifra, e nao volta: a
resposta so diz o que falta. **Nada daqui vai ao registo**, nem o destino nem a morada; a excepcao
leva o motivo e mais nada.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Final

from .encomendas_abertas import TECTO_MS, _Ctx

ROTA_DA_MORADA: Final = "/internal/save-delivery-address"
ROTA_DAS_ZONAS: Final = "/internal/delivery-zones"

#: Os tectos do COM (`DESTINO_MAXIMO`, `LIMITE_DO_BAIRRO` e `MAXIMO_DA_REFERENCIA`).
MAXIMO_DO_DESTINO: Final = 300
MAXIMO_DO_BAIRRO: Final = 80
MAXIMO_DA_REFERENCIA: Final = 300

FALTAS: Final = ("bairro", "referencia")

#: O que fica na janela no lugar da morada, ou do destino, que o cliente escreveu.
MARCA_DA_MORADA: Final = "[MORADA]"

#: `message_id -> texto` do que o `turno.py` tirou da janela antes de o grafo a gravar. So vive o
#: turno, como o `TEXTOS_POR_GUARDAR` dos dados do cliente (KAM-394).
MORADAS_POR_GUARDAR: ContextVar[Mapping[str, str]] = ContextVar("moradas_por_guardar", default={})


class MoradaPorGuardar(RuntimeError):
    """O COM recusou, com o codigo e o `motivo` do contrato, ou nao respondeu (os dois vazios)."""

    def __init__(self, codigo: str = "", motivo: str = "") -> None:
        super().__init__(motivo or codigo or "com_indisponivel")
        self.codigo = codigo
        self.motivo = motivo


@dataclass(frozen=True, slots=True)
class MoradaEmRecolha:
    morada_id: str
    #: O que falta para servir: uma das `FALTAS`, ou `None`.
    falta: str | None
    tem_referencia: bool
    tem_pin: bool


class MoradasPeloCom:
    __slots__ = ("_cliente",)

    def __init__(self, cliente: Any) -> None:
        self._cliente = cliente

    def _chamar(self, rota: str, tenant_id: str, turn_id: str, corpo: dict[str, Any]) -> Mapping[str, Any]:
        try:
            lido = self._cliente.chamar(rota, _Ctx(tenant_id, "vendedor", turn_id), corpo, TECTO_MS)
        except Exception as erro:  # noqa: BLE001 — a recusa do COM, a rede, um JSON partido
            # Sem `from erro`: a causa de uma falha de rede pode levar o corpo do pedido.
            raise MoradaPorGuardar(getattr(erro, "codigo", ""), getattr(erro, "motivo", "")) from None
        if not isinstance(lido, Mapping):
            raise MoradaPorGuardar()
        return lido

    def guardar(
        self,
        *,
        tenant_id: str,
        contact_id: str,
        turn_id: str,
        zona_id: str,
        morada_id: str | None = None,
        bairro: str | None = None,
        referencia: str | None = None,
    ) -> MoradaEmRecolha:
        """Sem `morada_id` comeca uma morada nova; so com ele, le o que ja la esta. Sincrona."""
        lido = self._chamar(
            ROTA_DA_MORADA,
            tenant_id,
            turn_id,
            {
                "contact_id": contact_id,
                "zona_id": zona_id,
                **({"morada_id": morada_id} if morada_id else {}),
                **({"bairro": bairro[:MAXIMO_DO_BAIRRO]} if bairro else {}),
                **({"referencia": referencia[:MAXIMO_DA_REFERENCIA]} if referencia else {}),
            },
        )
        if not lido.get("morada_id") or lido.get("falta") not in (None, *FALTAS):
            raise MoradaPorGuardar()
        return MoradaEmRecolha(
            morada_id=str(lido["morada_id"]),
            falta=lido.get("falta"),
            tem_referencia=lido.get("tem_referencia") is True,
            tem_pin=lido.get("tem_pin") is True,
        )

    def zona_do_destino(self, *, tenant_id: str, turn_id: str, destino: str) -> tuple[str, dict[str, Any] | None]:
        """`("uma", {id, bairros})`, `("varias", None)` ou `("nenhuma", None)`. Na duvida o COM nao escolhe."""
        lido = self._chamar(
            ROTA_DAS_ZONAS, tenant_id, turn_id, {"todas": False, "destino": destino[:MAXIMO_DO_DESTINO]}
        ).get("destino")
        resultado = lido.get("resultado") if isinstance(lido, Mapping) else None
        if resultado == "uma":
            zona = lido["zona"]
            return "uma", {"id": str(zona["id"]), "bairros": tuple(str(b) for b in zona.get("bairros") or ())}
        if resultado not in ("varias", "nenhuma"):
            raise MoradaPorGuardar()
        return resultado, None

    def taxas(self, *, tenant_id: str, turn_id: str) -> tuple[tuple[str, int], ...]:
        """`(zona, taxa em unidade menor)` de cada zona activa, pela ordem do COM (KAM-583)."""
        zonas = self._chamar(ROTA_DAS_ZONAS, tenant_id, turn_id, {"todas": False}).get("zonas")
        try:
            return tuple((str(z["nome"]), int(z["precoMinor"])) for z in zonas)  # type: ignore[union-attr]
        except (KeyError, TypeError, ValueError):
            raise MoradaPorGuardar() from None


__all__ = ["MoradaEmRecolha", "MoradaPorGuardar", "MoradasPeloCom"]
