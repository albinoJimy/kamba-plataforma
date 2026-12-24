"""O carrinho guardado de um contacto, no COM (KAM-393).

E uma **porta** das `Dependencias` do Vendedor, e nao uma tool: nenhum modelo a chama. O
*checkpoint* guarda o carrinho da conversa meia hora; quem o guarda dias e o COM, que tambem
o fecha com a encomenda e manda o lembrete.

O que volta e o que o cliente viu, e **nao o que vale agora**: o preco e o stock sao os do
`propose_cart` que o no faz a seguir.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

GUARDAR: Final = "/internal/save-cart"
LER: Final = "/internal/saved-cart"
LARGAR: Final = "/internal/drop-cart"

#: O tecto de cada chamada (*proposta*), o da leitura das encomendas (`encomendas_abertas.py`).
TECTO_MS: Final = 2_000


class CarrinhoPorLer(RuntimeError):
    """O COM nao deu uma resposta utilizavel. O motivo e curto e nao leva identificadores."""


@dataclass(frozen=True, slots=True)
class LinhaGuardada:
    sku: str
    nome: str
    preco_tipo: str
    qty: int
    #: O preco que o cliente viu, em centimos. `None` numa cotacao.
    preco_minor: int | None


@dataclass(frozen=True, slots=True)
class CarrinhoGuardado:
    guardado_id: str
    total_minor: int
    linhas: tuple[LinhaGuardada, ...]
    #: Quantas linhas a loja apagou entretanto. Nao vem nas `linhas`: nao ha nome que lhes dar.
    apagadas: int = 0
    #: O lembrete deste carrinho foi a ultima coisa que o cliente recebeu.
    lembrado: bool = False


@dataclass(frozen=True, slots=True)
class _Ctx:
    """O que o `ClienteDoCom.chamar` le de um contexto."""

    tenant_id: str
    vertical: str
    turn_id: str


def _minor(valor: Any) -> int:
    if not (isinstance(valor, str) and valor.isascii() and valor.isdigit()):
        raise CarrinhoPorLer("montante_ilegivel")
    return int(valor)


def _linha(crua: Any) -> LinhaGuardada:
    if not isinstance(crua, Mapping):
        raise CarrinhoPorLer("linha_ilegivel")
    sku, nome, tipo, qty = (crua.get(c) for c in ("sku", "nome", "precoTipo", "qty"))
    if (
        not all(isinstance(c, str) and c for c in (sku, nome, tipo))
        or not isinstance(qty, int)
        or isinstance(qty, bool)
        or qty < 1
    ):
        raise CarrinhoPorLer("linha_ilegivel")
    preco = crua.get("precoMinor")
    return LinhaGuardada(sku, nome, tipo, qty, None if preco is None else _minor(preco))  # type: ignore[arg-type]


class CarrinhosGuardados:
    """A porta pela API interna do COM. Sincrona: quem a chama do grafo usa uma *thread*."""

    __slots__ = ("_aviso", "_cliente")

    def __init__(self, cliente: Any, *, aviso: Callable[[str], None] | None = None) -> None:
        self._cliente = cliente
        self._aviso = aviso

    def _chamar(self, rota: str, tenant_id: str, turn_id: str, corpo: dict[str, Any]) -> Any:
        try:
            valor = self._cliente.chamar(rota, _Ctx(tenant_id, "vendedor", turn_id), corpo, TECTO_MS)
        except Exception as erro:  # noqa: BLE001 — o codigo do COM, a rede, um JSON partido
            self._avisar(f"{rota.rpartition('/')[2]}_por_responder")
            raise CarrinhoPorLer("com_indisponivel") from erro
        return valor

    def _avisar(self, motivo: str) -> None:
        if self._aviso is not None:
            self._aviso(motivo)

    def guardar(
        self,
        *,
        tenant_id: str,
        contact_id: str,
        turn_id: str,
        guardado_id: str | None,
        draft_id: str,
        total_minor: int,
        linhas: Sequence[tuple[str, int, int | None]],
    ) -> tuple[str | None, bool]:
        """Guarda e devolve `(id, substituiu)`.

        Sem id, o carrinho ja virou encomenda. `substituiu`: fechou-se outro, que o cliente
        ainda podia retomar.
        """
        valor = self._chamar(
            GUARDAR,
            tenant_id,
            turn_id,
            {
                "contact_id": contact_id,
                "guardado_id": guardado_id,
                "draft_id": draft_id,
                "total_minor": str(total_minor),
                "linhas": [
                    {"sku": sku, "qty": qty, "preco_minor": None if preco is None else str(preco)}
                    for sku, qty, preco in linhas
                ],
            },
        )
        novo = valor.get("guardadoId")
        return novo if isinstance(novo, str) else None, valor.get("substituiu") is True

    def ler(self, *, tenant_id: str, contact_id: str, turn_id: str) -> CarrinhoGuardado | None:
        """O carrinho aberto e no prazo, ou `None`."""
        valor = self._chamar(LER, tenant_id, turn_id, {"contact_id": contact_id})
        carrinho = valor.get("carrinho")
        if carrinho is None:
            return None
        try:
            if not isinstance(carrinho, Mapping) or not isinstance(carrinho.get("guardadoId"), str):
                raise CarrinhoPorLer("carrinho_ilegivel")
            linhas = tuple(_linha(l) for l in carrinho.get("linhas") or ())
            return CarrinhoGuardado(
                carrinho["guardadoId"],
                _minor(carrinho.get("totalMinor")),
                linhas,
                apagadas=int(carrinho.get("apagadas") or 0),
                lembrado=carrinho.get("lembrado") is True,
            )
        except CarrinhoPorLer as erro:
            self._avisar(str(erro))
            raise

    def largar(
        self, *, tenant_id: str, contact_id: str, turn_id: str, guardado_id: str | None = None
    ) -> bool:
        """Larga o aberto, ou so o `guardado_id`. Diz se ficou largado."""
        corpo: dict[str, Any] = {"contact_id": contact_id}
        if guardado_id is not None:
            corpo["guardado_id"] = guardado_id
        return self._chamar(LARGAR, tenant_id, turn_id, corpo).get("largado") is True
