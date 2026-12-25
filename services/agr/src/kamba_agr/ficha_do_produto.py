"""A ficha de um produto, lida no COM (KAM-388): a descricao, as caracteristicas e a garantia.

E uma porta das `Dependencias` do Vendedor, e nao uma tool: nenhum modelo a chama. O COM so da a
ficha de um produto publicado, e o texto passou pelo `screen` antes de se gravar.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

ROTA: Final = "/internal/product-details"

#: O tecto da leitura (*proposta*). Mais curto do que os outros: sem ela so falta uma opcao.
TECTO_MS: Final = 1_500


class FichaPorLer(RuntimeError):
    """O COM nao deu uma resposta utilizavel. O motivo e curto e nao leva identificadores."""


@dataclass(frozen=True, slots=True)
class _Ctx:
    """O que o `ClienteDoCom.chamar` le de um contexto."""

    tenant_id: str
    vertical: str
    turn_id: str


class FichasDoProduto:
    """A porta pela API interna do COM. Sincrona: quem a chama do grafo usa uma *thread*."""

    __slots__ = ("_cliente",)

    def __init__(self, cliente: Any) -> None:
        self._cliente = cliente

    def ler(self, *, tenant_id: str, sku: str, turn_id: str) -> tuple[str, ...]:
        """As linhas que o cliente le, pela ordem em que saem. Vazio e um produto sem ficha."""
        try:
            ficha = self._cliente.chamar(ROTA, _Ctx(tenant_id, "vendedor", turn_id), {"sku": sku}, TECTO_MS)
        except Exception as erro:  # noqa: BLE001 — o codigo do COM, a rede, um JSON partido
            raise FichaPorLer("com_indisponivel") from erro
        if not isinstance(ficha, Mapping) or not isinstance(ficha.get("caracteristicas"), list):
            raise FichaPorLer("ficha_ilegivel")
        linhas = [
            ficha.get("descricao"),
            *(f"{c['nome']}: {c['valor']}" for c in ficha["caracteristicas"]),
            f"Garantia: {ficha['garantia']}" if ficha.get("garantia") else None,
        ]
        return tuple(linha for linha in linhas if linha)
