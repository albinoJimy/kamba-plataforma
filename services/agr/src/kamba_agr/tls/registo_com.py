"""A `PortaDoRegisto` do Catalogo AI sobre a API interna do COM (KAM-119).

O pipeline do KAM-049 escreve o produto no Registo por uma porta de dois
metodos (`rascunho`, `publicar`), e o Registo e do COM, em TypeScript. Este
adaptador fala com as duas rotas que o KAM-119 acrescentou a API interna, pelo
mesmo `ClienteDoCom` das tools de comercio (o `com_internal_token` e o
`x-kamba-tenant`):

| Metodo | Rota | No COM |
|---|---|---|
| `rascunho` | `POST /internal/upsert-product-draft` | `upsertProductDraft` da porta — **nunca publica** |
| `publicar` | `POST /internal/publish-product` | `assertPublishable` do KAM-088 sobre a categoria do tenant e o `nome`, e so depois `publishProduct` |
| `ficha` | `POST /internal/save-product-details` | a marca, a cor, o tamanho, o material e a garantia, nunca por cima do dono (KAM-388) |
| `oferta` | `POST /internal/get-offer` | `obterOferta`: o nome, o estado e os termos de agora (KAM-303) |

## Preco e stock sao do dono, e chegam aqui ja lidos

Os campos que o pipeline passa sao os da ingestao, confirmados pelo dono no
resumo. O `preco` e o valor em centimos que o eco gravou (`catalogo/regras.py`);
vai ao COM como cadeia de digitos, a forma canonica do `emMinor` da API
interna, e so quando o `preco_tipo` leva numero — o `sob_consulta` vai com
`null`, que e o que o `offer_terms_preco_ck` exige. A **quantidade** em stock
nao tem campo no rascunho da porta (`ProductDraft`), e por isso vai com a
**publicacao** (KAM-231): o `stock` do `publish-product`, que o COM passa ao
`ajustarStock` do Registo na mesma transaccao.

## A categoria e a da lista fechada (KAM-209)

O texto livre da `categoria` vai ao COM como o `id` da lista de
`policy/categorias_de_produto.yaml` que o `categoria_de_produto` lhe da, o mesmo
que o resumo mostra ao dono entre parenteses. O COM guarda-o em
`offer_terms.categoria`, e a base nao publica uma oferta sem ele.

## *Fail-closed*

Qualquer recusa do COM sobe como `ErroDeBackend` com o codigo canonico, e o
pipeline nao a engole: um rascunho que o Registo recusou nao e um rascunho, e
uma publicacao que o `assertPublishable` recusou nao e uma publicacao.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from kamba_core.catalogo.categorias import categoria_de_produto
from kamba_core.catalogo.completude import PRECO_TIPOS, PRECO_TIPOS_COM_NUMERO, STOCK_MODOS
from kamba_core.catalogo.extraccao import Campo
from kamba_core.catalogo.pipeline import ConfirmacaoDoDono, OfertaNoRegisto

from .com import ClienteDoCom
from .erros import NOT_FOUND, UPSTREAM_TIMEOUT, VALIDATION_ERROR
from .especificacoes import ErroDeBackend

#: As duas rotas. Iguais as da constante `ROTAS` de `services/com/src/api/interna.ts`.
ROTA_DO_RASCUNHO: Final = "/internal/upsert-product-draft"
ROTA_DA_PUBLICACAO: Final = "/internal/publish-product"
#: KAM-303: a leitura da oferta, a mesma rota que o painel usa (`obterOferta`).
ROTA_DA_OFERTA: Final = "/internal/get-offer"
#: KAM-388.
ROTA_DA_FICHA: Final = "/internal/save-product-details"
#: O que a ingestao extrai e entra na ficha como caracteristica, com o nome que o cliente le.
#: As `variantes` ficam de fora: dizem o que a loja costuma ter, e nao este produto.
CARACTERISTICAS_DA_FICHA: Final = (
    ("marca", "Marca"),
    ("cor", "Cor"),
    ("tamanho", "Tamanho"),
    ("material", "Material"),
)

#: O tecto de uma chamada. *Proposta*: as duas sao escritas curtas na base.
TEMPO_MAXIMO_MS: Final = 5_000


@dataclass(frozen=True, slots=True)
class _Ctx:
    """O `ctx` que o `ClienteDoCom.chamar` le: tenant, vertical e o fio do pedido."""

    tenant_id: str
    vertical: str
    turn_id: str


def _texto(campos: Mapping[str, Campo], nome: str) -> str | None:
    campo = campos.get(nome)
    return campo.valor if campo is not None and isinstance(campo.valor, str) else None


def corpo_do_rascunho(sku: str, campos: Mapping[str, Campo]) -> dict[str, object]:
    """O corpo do `upsert-product-draft`, ou levanta `ErroDeBackend(VALIDATION_ERROR)`.

    Recusa **antes** da rede o que o COM recusaria: sem nome, sem `preco_tipo`
    conhecido, um preco que nao e digitos quando o tipo o pede.
    """
    nome = _texto(campos, "nome")
    preco_tipo = _texto(campos, "preco_tipo")
    if not nome or preco_tipo not in PRECO_TIPOS:
        raise ErroDeBackend(VALIDATION_ERROR, "rascunho_incompleto")
    preco_minor: str | None = None
    if preco_tipo in PRECO_TIPOS_COM_NUMERO:
        preco = _texto(campos, "preco")
        if preco is None or not preco.isdigit() or int(preco) <= 0:
            raise ErroDeBackend(VALIDATION_ERROR, "rascunho_sem_preco")
        preco_minor = preco
    corpo: dict[str, object] = {
        "sku": sku,
        "nome": nome,
        "preco_tipo": preco_tipo,
        "preco_minor": preco_minor,
    }
    stock_modo = _texto(campos, "stock_modo")
    if stock_modo in STOCK_MODOS:
        corpo["stock_modo"] = stock_modo
    # KAM-209: a categoria da oferta e o `id` da lista fechada que o resumo
    # mostrou ao dono (`pipeline.resumo`), e nao o texto livre da ingestao. Sem
    # categoria, nao vai: a completude pede-a antes do rascunho, e o COM recusa
    # publicar uma oferta sem ela.
    categoria = categoria_de_produto(_texto(campos, "categoria"))
    if categoria is not None:
        corpo["categoria"] = categoria
    return corpo


def corpo_da_ficha(sku: str, campos: Mapping[str, Campo]) -> dict[str, object] | None:
    """O corpo do `save-product-details` (KAM-388), ou `None` se a ingestao nada tem para ela."""
    caracteristicas = [
        {"nome": rotulo, "valor": valor}
        for campo, rotulo in CARACTERISTICAS_DA_FICHA
        if (valor := _texto(campos, campo))
    ]
    garantia = _texto(campos, "garantia") or None
    if not caracteristicas and garantia is None:
        return None
    return {"sku": sku, "caracteristicas": caracteristicas, "garantia": garantia}


@dataclass(frozen=True, slots=True)
class RegistoPeloCom:
    """A `PortaDoRegisto` do KAM-049 sobre o COM."""

    cliente: ClienteDoCom
    #: A vertical que o `actor` do COM nomeia (`grafo-<vertical>`).
    vertical: str = "dono"
    timeout_ms: int = TEMPO_MAXIMO_MS

    def _ctx(self, tenant_id: str) -> _Ctx:
        return _Ctx(tenant_id=tenant_id, vertical=self.vertical, turn_id=uuid.uuid4().hex)

    def _tecto_ms(self, tecto_s: float | None) -> int:
        """O menor dos dois tectos (KAM-244); sem tempo, recusa sem chamar o COM.

        A recusa e a de um COM que nao respondeu, e o executor ja a trata: a
        ingestao gravada diz a verdade, e a publicacao volta a sincronizar o
        Registo (`_sincronizar_registo` do KAM-049).
        """
        tecto = self.timeout_ms if tecto_s is None else int(min(self.timeout_ms, tecto_s * 1000))
        if tecto <= 0:
            raise ErroDeBackend(UPSTREAM_TIMEOUT, "registo_sem_tempo")
        return tecto

    def rascunho(
        self, tenant_id: str, sku: str, campos: Mapping[str, Campo], *, tecto_s: float | None = None
    ) -> None:
        corpo = corpo_do_rascunho(sku, campos)
        self.cliente.chamar(ROTA_DO_RASCUNHO, self._ctx(tenant_id), corpo, self._tecto_ms(tecto_s))

    def publicar(
        self,
        tenant_id: str,
        sku: str,
        confirmacao: ConfirmacaoDoDono,
        *,
        stock: int | None = None,
        foto_ref: str | None = None,
        tecto_s: float | None = None,
    ) -> None:
        if confirmacao.em.tzinfo is None:
            raise ErroDeBackend(VALIDATION_ERROR, "confirmacao_sem_fuso")
        if stock is not None and (isinstance(stock, bool) or stock < 0):
            raise ErroDeBackend(VALIDATION_ERROR, "stock_invalido")
        corpo: dict[str, object] = {
            "sku": sku,
            "confirmacao": {"actor_id": confirmacao.actor, "em": confirmacao.em.isoformat()},
        }
        if stock is not None:
            corpo["stock"] = stock
        if foto_ref is not None:
            corpo["foto_ref"] = foto_ref
        self.cliente.chamar(ROTA_DA_PUBLICACAO, self._ctx(tenant_id), corpo, self._tecto_ms(tecto_s))

    def oferta(self, tenant_id: str, sku: str, *, tecto_s: float | None = None) -> OfertaNoRegisto | None:
        """A oferta deste `sku` no COM, ou `None` se ele responde `NOT_FOUND` (KAM-303)."""
        try:
            valor = self.cliente.chamar(ROTA_DA_OFERTA, self._ctx(tenant_id), {"sku": sku}, self._tecto_ms(tecto_s))
        except ErroDeBackend as erro:
            if erro.codigo == NOT_FOUND:
                return None
            raise
        return oferta_do_corpo(valor)

    def ficha(
        self, tenant_id: str, sku: str, campos: Mapping[str, Campo], *, tecto_s: float | None = None
    ) -> None:
        corpo = corpo_da_ficha(sku, campos)
        if corpo is not None:
            self.cliente.chamar(ROTA_DA_FICHA, self._ctx(tenant_id), corpo, self._tecto_ms(tecto_s))


def oferta_do_corpo(valor: Mapping[str, object]) -> OfertaNoRegisto:
    """A `OfertaDoPainel` do COM na forma do pipeline, ou `ErroDeBackend(UPSTREAM_DOWN)`.

    O `precoMinor` chega como cadeia de digitos (o `semBigInt` da API interna) ou
    `null`. Um corpo fora desta forma e o COM a nao responder como o COM.
    """
    nome, estado, tipo = valor.get("nome"), valor.get("estado"), valor.get("precoTipo")
    preco, modo = valor.get("precoMinor"), valor.get("stockModo")
    if not isinstance(nome, str) or not isinstance(estado, str) or tipo not in PRECO_TIPOS:
        raise ErroDeBackend("UPSTREAM_DOWN", "oferta_ilegivel")
    if isinstance(preco, int) and not isinstance(preco, bool):
        preco = str(preco)
    if preco is not None and not (isinstance(preco, str) and preco.isdigit()):
        raise ErroDeBackend("UPSTREAM_DOWN", "oferta_ilegivel")
    return OfertaNoRegisto(
        nome=nome,
        estado=estado,
        preco_tipo=str(tipo),
        preco_minor=preco,
        stock_modo=modo if modo in STOCK_MODOS else None,
    )


class RegistoPorLigar:
    """A porta sem COM configurado (`KAMBA_COM_URL` vazio). **Levanta sempre**."""

    def rascunho(
        self, tenant_id: str, sku: str, campos: Mapping[str, Campo], *, tecto_s: float | None = None
    ) -> None:
        raise ErroDeBackend("UPSTREAM_DOWN", "registo_por_ligar")

    def publicar(
        self,
        tenant_id: str,
        sku: str,
        confirmacao: ConfirmacaoDoDono,
        *,
        stock: int | None = None,
        foto_ref: str | None = None,
        tecto_s: float | None = None,
    ) -> None:
        raise ErroDeBackend("UPSTREAM_DOWN", "registo_por_ligar")

    def oferta(self, tenant_id: str, sku: str, *, tecto_s: float | None = None) -> OfertaNoRegisto | None:
        raise ErroDeBackend("UPSTREAM_DOWN", "registo_por_ligar")

    def ficha(
        self, tenant_id: str, sku: str, campos: Mapping[str, Campo], *, tecto_s: float | None = None
    ) -> None:
        raise ErroDeBackend("UPSTREAM_DOWN", "registo_por_ligar")


__all__ = [
    "ROTA_DA_FICHA",
    "ROTA_DA_OFERTA",
    "ROTA_DA_PUBLICACAO",
    "ROTA_DO_RASCUNHO",
    "RegistoPeloCom",
    "RegistoPorLigar",
    "corpo_da_ficha",
    "corpo_do_rascunho",
    "oferta_do_corpo",
]
