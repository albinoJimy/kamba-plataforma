"""Etapa **escolha**: que artigo da ultima oferta o cliente quer, e quantos."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from .apoio import Dependencias, _oferta_crua
from .leitura import _COMPRA_DA_OFERTA, _SEM_ARTIGO, sem_acento_minusculo
from .quantidade import (
    SEM_QUANTIDADE,
    UNIDADES_DE_VENDA,
    ler_quantidade,
    nucleo_do_nome,
    palavras_soltas,
)


def _pergunta_da_quantidade(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, str] | None:
    """O artigo de que perguntamos «quantas unidades?», se a pergunta ainda valer (KAM-426).

    **Nao depende da flag da jornada**: a pergunta sai em todos os ambientes, e uma
    pergunta cuja resposta («200») nao se percebe era pior do que nao perguntar.
    """
    ultima = estado.get("ultima_oferta")
    if not isinstance(ultima, Mapping) or not ultima.get("quantidade_por_dizer"):
        return None
    return _ultima_oferta_valida(deps, estado)


def _por_dizer_a_quantidade(deps: Dependencias, oferta: Mapping[str, Any]) -> dict[str, Any]:
    """A `ultima_oferta` de um artigo que espera pela quantidade."""
    lembrada: dict[str, Any] = dict(_oferta_crua(oferta))
    lembrada.pop("media_ref", None)
    return dict(lembrada, em=deps.relogio(), quantidade_por_dizer=True)


#: As palavras de uma resposta a «quantas unidades?», alem das do `_SEM_ARTIGO`.
_DE_RESPOSTA: Final = frozenset(
    "obrigado obrigada ola oi bom boa dia tarde noite somente acho que disse vou eram era "
    "seja aí ai entao bem certo muito fica".split()
) | UNIDADES_DE_VENDA


def _so_fala_do_artigo(texto: str, nome: str) -> bool:
    """Se o texto nao nomeia outro artigo: «5 camisas, obrigado» sobre a «Camisa Azul»."""
    nucleo = nucleo_do_nome(nome)
    return all(
        p in _SEM_ARTIGO or p in _DE_RESPOSTA or p in nucleo or p + "s" in _SEM_ARTIGO | _DE_RESPOSTA
        for p in palavras_soltas(texto)
    )


def respondeu_a_quantidade(deps: Dependencias, estado: Mapping[str, Any], texto: str) -> bool:
    """Se o texto responde ao «quantas unidades?», com um numero ou com um «sim» sem ele."""
    perguntado = _pergunta_da_quantidade(deps, estado)
    return (
        perguntado is not None
        and _so_fala_do_artigo(texto, perguntado["nome"])
        and (
            ler_quantidade(texto, perguntado["nome"], resposta=True) != SEM_QUANTIDADE
            or bool(_COMPRA_DA_OFERTA.match(sem_acento_minusculo(texto)))
        )
    )


def _ultima_oferta_valida(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, str] | None:
    """A oferta do turno anterior, se ainda estiver no prazo (KAM-358).

    O prazo e o do carrinho (`ttl_do_carrinho_s`): uma oferta mais velha do que um
    carrinho ja nao e «essa» para o cliente.
    """
    ultima = estado.get("ultima_oferta")
    if not isinstance(ultima, Mapping) or not ultima.get("sku"):
        return None
    if ultima.get("preco_tipo") == "sob_consulta":
        # Um `sob_consulta` nao vai a carrinho (o `propose_cart` recusa-o): o
        # caminho dele e o orcamento (achado 7 da revisao).
        return None
    if deps.relogio() - float(ultima.get("em") or 0) > deps.ttl_do_carrinho_s:
        return None
    return _oferta_crua(ultima)
