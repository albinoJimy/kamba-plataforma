"""As variantes de um produto, lidas no COM (KAM-389): os eixos e as combinacoes que se vendem.

E uma porta das `Dependencias` do Vendedor, e nao uma tool: nenhum modelo a chama. O produto com
variantes nao se vende; vende-se a combinacao, que tem `sku` proprio. Quem o recusa e o COM.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from .tls.erros import NOT_FOUND
from .tls.especificacoes import ErroDeBackend

ROTA: Final = "/internal/product-variants"

#: O tecto de cada leitura (*proposta*), o mesmo da ficha.
TECTO_MS: Final = 1_500


class VariantesPorLer(RuntimeError):
    """O COM nao deu uma resposta utilizavel. O motivo e curto e nao leva identificadores."""


@dataclass(frozen=True, slots=True)
class Nomeado:
    """Um nome e a forma simples dele (`chave`), que e a que vai nos ids."""

    chave: str
    nome: str


@dataclass(frozen=True, slots=True)
class Eixo:
    chave: str
    nome: str
    valores: tuple[Nomeado, ...]


@dataclass(frozen=True, slots=True)
class Combinacao:
    sku: str
    nome: str
    #: A `chave` do valor de cada eixo, pela ordem dos eixos.
    valores: tuple[str, ...]
    com_stock: bool


@dataclass(frozen=True, slots=True)
class Variantes:
    """O `sku` e o do produto, tambem quando se perguntou por uma combinacao. Sem eixos, e simples."""

    sku: str
    nome: str
    eixos: tuple[Eixo, ...] = ()
    #: So as publicadas.
    combinacoes: tuple[Combinacao, ...] = ()


@dataclass(frozen=True, slots=True)
class _Ctx:
    """O que o `ClienteDoCom.chamar` le de um contexto."""

    tenant_id: str
    vertical: str
    turn_id: str


class VariantesDoProduto:
    """A porta pela API interna do COM. Sincrona: quem a chama do grafo usa uma *thread*."""

    __slots__ = ("_cliente",)

    def __init__(self, cliente: Any) -> None:
        self._cliente = cliente

    def ler(self, *, tenant_id: str, sku: str, turn_id: str) -> Variantes | None:
        """As variantes do produto, ou `None` se a loja ja nao o tem a venda."""
        try:
            corpo = self._cliente.chamar(ROTA, _Ctx(tenant_id, "vendedor", turn_id), {"sku": sku}, TECTO_MS)
        except ErroDeBackend as erro:
            if erro.codigo == NOT_FOUND:
                return None
            raise VariantesPorLer("com_indisponivel") from erro
        except Exception as erro:  # noqa: BLE001 — a rede, um JSON partido
            raise VariantesPorLer("com_indisponivel") from erro
        try:
            return _lidas(corpo)
        except (KeyError, TypeError, ValueError) as erro:
            raise VariantesPorLer("variantes_ilegiveis") from erro


def _lidas(corpo: Mapping[str, Any]) -> Variantes:
    eixos = tuple(
        Eixo(e["chave"], e["nome"], tuple(Nomeado(v["chave"], v["nome"]) for v in e["valores"]))
        for e in corpo["eixos"]
    )
    combinacoes = tuple(
        Combinacao(c["sku"], c["nome"], tuple(c["valores"]), c["comStock"] is True)
        for c in corpo["combinacoes"]
        if c["publicada"] is True
    )
    if any(len(c.valores) != len(eixos) for c in combinacoes):
        raise ValueError("uma combinacao tem um valor por eixo")
    return Variantes(str(corpo["sku"]), str(corpo["nome"]), eixos, combinacoes)
