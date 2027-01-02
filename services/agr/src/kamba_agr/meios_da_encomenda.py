"""O meio de pagamento de uma encomenda, lido e mudado no COM (KAM-400).

E uma **porta** das `Dependencias` do Vendedor, como a `encomendas_abertas`, e nao uma tool:
nenhum modelo a chama, e so um toque num botao nosso a faz escrever. Quem decide e o COM
(`services/com/src/meios/mudanca.ts`): confere que a encomenda e deste contacto, que o meio esta
activo e que ainda ha tempo, e o servico de pagamentos e que troca a cobranca, pelo evento.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from .encomendas_abertas import TECTO_MS, _Ctx
from .saida import MEIOS_DE_PAGAMENTO

ROTA_DA_LOJA: Final = "/internal/payment-methods"
ROTA: Final = "/internal/change-payment-method"


class MeioPorMudar(RuntimeError):
    """O COM recusou (`motivo` da lista fechada do contrato), ou nao respondeu (`motivo` vazio)."""

    def __init__(self, motivo: str = "") -> None:
        super().__init__(motivo or "com_indisponivel")
        self.motivo = motivo


@dataclass(frozen=True, slots=True)
class MeiosDaEncomenda:
    numero_publico: str
    #: O de agora, ou `None` se nao se sabe.
    meio: str | None
    #: Os que o cliente pode escolher, o de agora incluido. Vazio se ja nao se muda.
    meios: tuple[str, ...]
    mudou: bool

    @property
    def outros(self) -> tuple[str, ...]:
        return tuple(m for m in self.meios if m != self.meio)


class MeiosPeloCom:
    __slots__ = ("_cliente",)

    def __init__(self, cliente: Any) -> None:
        self._cliente = cliente

    def pedir(
        self, *, tenant_id: str, contact_id: str, order_id: str, turn_id: str, meio: str | None = None
    ) -> MeiosDaEncomenda:
        """Sem `meio`, so le. Repetir o mesmo pedido nao muda nada outra vez. Sincrona."""
        corpo = {"order_id": order_id, "contact_id": contact_id, **({"meio": meio} if meio else {})}
        try:
            lido = self._cliente.chamar(ROTA, _Ctx(tenant_id, "vendedor", turn_id), corpo, TECTO_MS)
        except Exception as erro:  # noqa: BLE001 — a recusa do COM, a rede, um JSON partido
            raise MeioPorMudar(getattr(erro, "motivo", "")) from erro
        if not isinstance(lido, Mapping) or not isinstance(lido.get("meios"), (list, tuple)):
            raise MeioPorMudar()
        actual = lido.get("meio")
        return MeiosDaEncomenda(
            numero_publico=str(lido.get("numero_publico") or ""),
            meio=actual if actual in MEIOS_DE_PAGAMENTO else None,
            meios=tuple(m for m in lido["meios"] if m in MEIOS_DE_PAGAMENTO),
            mudou=lido.get("mudou") is True,
        )

    def da_loja(self, *, tenant_id: str, contact_id: str, turn_id: str) -> tuple[str, ...]:
        """Por onde se paga nesta loja, sem encomenda (KAM-681). Vazio se a escolha nao existe. Sincrona."""
        try:
            lido = self._cliente.chamar(
                ROTA_DA_LOJA, _Ctx(tenant_id, "vendedor", turn_id), {"contact_id": contact_id}, TECTO_MS
            )
        except Exception as erro:  # noqa: BLE001 — a recusa do COM, a rede, um JSON partido
            raise MeioPorMudar(getattr(erro, "motivo", "")) from erro
        if not isinstance(lido, Mapping) or not isinstance(lido.get("meios"), (list, tuple)):
            raise MeioPorMudar()
        return tuple(m for m in lido["meios"] if m in MEIOS_DE_PAGAMENTO)

    def ha_outro(self, tenant_id: str, encomenda: Any) -> bool:
        """Se a encomenda de um aviso ainda pode mudar de meio (KAM-403). Sem resposta, `False`."""
        try:
            lido = self.pedir(
                tenant_id=tenant_id,
                contact_id=encomenda.contact_id,
                order_id=encomenda.order_id,
                turn_id=encomenda.order_id,
            )
        except MeioPorMudar:
            return False
        return bool(lido.outros)
