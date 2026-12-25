"""O cliente que cancela uma encomenda, pedido ao COM (KAM-399).

E uma **porta** das `Dependencias` do Vendedor, como a `meios_da_encomenda`, e nao uma tool:
nenhum modelo a chama, e so o «Sim, cancelar» a faz escrever. Quem decide e o COM
(`services/com/src/cancelamento/cancelar.ts`), com a encomenda trancada: por pagar, cancela-se;
paga, o pedido vai a loja; e o resto recusa-se com o motivo.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from .encomendas_abertas import TECTO_MS, _Ctx

ROTA: Final = "/internal/cancel-order"

#: O que o COM fez, e porque nao o fez: as duas listas fechadas do `contrato.ts`.
DESFECHOS: Final = ("cancelada", "pedido", "reembolso")
RECUSAS: Final = ("em_verificacao", "com_recebido", "em_entrega", "entregue", "expirada", "outra")


class CancelamentoPorConfirmar(RuntimeError):
    """O COM nao deu uma resposta utilizavel: **nao se sabe** se cancelou. Repetir nao cancela duas vezes."""


@dataclass(frozen=True, slots=True)
class Cancelamento:
    #: Um dos `DESFECHOS`, ou uma das `RECUSAS`.
    desfecho: str


class CancelamentosPeloCom:
    __slots__ = ("_cliente",)

    def __init__(self, cliente: Any) -> None:
        self._cliente = cliente

    def cancelar(self, *, tenant_id: str, contact_id: str, order_id: str, turn_id: str) -> Cancelamento:
        """Sincrona. O contacto vai no pedido: o COM nao cancela a encomenda de outra pessoa."""
        try:
            lido = self._cliente.chamar(
                ROTA,
                _Ctx(tenant_id, "vendedor", turn_id),
                {"order_id": order_id, "contact_id": contact_id},
                TECTO_MS,
            )
        except Exception as erro:  # noqa: BLE001 — a flag desligada, a rede, um JSON partido
            raise CancelamentoPorConfirmar("com_indisponivel") from erro
        feito = lido.get("feito") if isinstance(lido, Mapping) else None
        if feito is True and lido.get("desfecho") in DESFECHOS:
            return Cancelamento(lido["desfecho"])
        if feito is False and lido.get("motivo") in RECUSAS:
            return Cancelamento(lido["motivo"])
        raise CancelamentoPorConfirmar("resposta_ilegivel")
