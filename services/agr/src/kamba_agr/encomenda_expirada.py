"""As linhas de uma encomenda que expirou sem pagamento, lidas no COM para a refazer (KAM-398).

E uma **porta** das `Dependencias` do Vendedor, e nao uma tool: nenhum modelo a chama. Le
`/internal/get-order` pelo numero publico, que e o que o botao leva, e **confere o contacto
aqui**, como o `get_order_status` do `tls/com.py`: a rota filtra so pela loja.

O que volta e o que o cliente encomendou, e **nao o que vale agora**: o preco e o stock sao os do
`propose_cart` que o no faz a seguir.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from .tls.erros import NOT_FOUND, VALIDATION_ERROR
from .tls.especificacoes import ErroDeBackend

ROTA: Final = "/internal/get-order"
ROTA_DA_ULTIMA: Final = "/internal/list-orders"
#: O tecto da leitura (*proposta*), o das encomendas por concluir (`encomendas_abertas.py`).
TECTO_MS: Final = 2_000
EXPIRADA: Final = "expirada"


class EncomendaExpiradaPorLer(RuntimeError):
    """O COM nao deu uma resposta utilizavel. O motivo e curto e nao leva identificadores."""


class JaNaoExpirada(RuntimeError):
    """A encomenda e deste contacto, e ja nao esta expirada: o pagamento chegou tarde e contou."""


@dataclass(frozen=True, slots=True)
class LinhaEncomendada:
    sku: str
    nome: str
    preco_tipo: str
    qty: int
    #: Em centimos. `None` numa cotacao, que nao e um preco do catalogo.
    preco_minor: int | None


@dataclass(frozen=True, slots=True)
class EncomendaExpirada:
    numero_publico: str
    linhas: tuple[LinhaEncomendada, ...]


@dataclass(frozen=True, slots=True)
class _Ctx:
    """O que o `ClienteDoCom.chamar` le de um contexto."""

    tenant_id: str
    vertical: str
    turn_id: str


def _inteiro(valor: Any) -> int | None:
    return valor if type(valor) is int and valor >= 0 else None


def _centimos(valor: Any) -> int | None:
    """O COM escreve o dinheiro como texto de algarismos (`bigint`)."""
    return int(valor) if isinstance(valor, str) and valor.isascii() and valor.isdigit() else _inteiro(valor)


def _linha(crua: Any) -> LinhaEncomendada:
    if not isinstance(crua, Mapping):
        raise EncomendaExpiradaPorLer("linha_ilegivel")
    sku, nome, tipo = (crua.get(c) for c in ("sku", "nome", "precoTipo"))
    qty = _inteiro(crua.get("qty"))
    if not all(isinstance(c, str) and c for c in (sku, nome, tipo)) or not qty:
        raise EncomendaExpiradaPorLer("linha_ilegivel")
    do_catalogo = crua.get("origemPreco") == "offer_terms"
    return LinhaEncomendada(
        sku, nome, tipo, qty, _centimos(crua.get("precoMinor")) if do_catalogo else None  # type: ignore[arg-type]
    )


class EncomendasExpiradas:
    """A porta pela API interna do COM. Sincrona: quem a chama do grafo usa uma *thread*."""

    __slots__ = ("_cliente",)

    def __init__(self, cliente: Any) -> None:
        self._cliente = cliente

    def ler(
        self, *, tenant_id: str, contact_id: str, turn_id: str, numero: str
    ) -> EncomendaExpirada | None:
        """A encomenda expirada **deste contacto** com este numero, ou `None`.

        `None` diz o mesmo de uma que nao existe e de uma de outra pessoa. A dele que ja nao esta
        expirada levanta `JaNaoExpirada`, porque ha outra coisa a dizer-lhe.
        """
        try:
            lida = self._cliente.chamar(
                ROTA, _Ctx(tenant_id, "vendedor", turn_id), {"order_id": numero}, TECTO_MS
            )
        except ErroDeBackend as erro:
            if erro.codigo in (NOT_FOUND, VALIDATION_ERROR):
                return None
            raise EncomendaExpiradaPorLer("com_indisponivel") from erro
        except Exception as erro:  # noqa: BLE001 — a rede, um JSON partido
            raise EncomendaExpiradaPorLer("com_indisponivel") from erro
        if (
            str(lida.get("contactId") or "").lower() != contact_id.lower()
            or lida.get("numeroPublico") != numero
        ):
            return None
        if lida.get("estado") != EXPIRADA:
            raise JaNaoExpirada
        linhas = lida.get("linhas")
        if not isinstance(linhas, (list, tuple)) or not linhas:
            raise EncomendaExpiradaPorLer("resposta_sem_linhas")
        return EncomendaExpirada(numero, tuple(_linha(l) for l in linhas))

    def ultima(self, *, tenant_id: str, contact_id: str, turn_id: str) -> str | None:
        """O numero da expirada mais recente deste contacto, ou `None`.

        E para quem **escreve** «refazer pedido» sem o botao a vista: passada a janela de 24 h o
        aviso sai por um *template*, que nao leva botao nem numero.
        """
        try:
            pagina = self._cliente.chamar(
                ROTA_DA_ULTIMA,
                _Ctx(tenant_id, "vendedor", turn_id),
                {"contact_id": contact_id, "estado": EXPIRADA, "limite": 1},
                TECTO_MS,
            )
            itens = pagina["itens"]
            if not itens:
                return None
            lida = itens[0]
            numero = lida["numeroPublico"]
            dele = str(lida["contactId"]).lower() == contact_id.lower() and lida["estado"] == EXPIRADA
        except Exception as erro:  # noqa: BLE001 — o codigo do COM, a rede, uma pagina ilegivel
            raise EncomendaExpiradaPorLer("com_indisponivel") from erro
        return numero if dele and isinstance(numero, str) and numero else None


__all__ = [
    "EncomendaExpirada",
    "EncomendaExpiradaPorLer",
    "EncomendasExpiradas",
    "JaNaoExpirada",
    "LinhaEncomendada",
]
