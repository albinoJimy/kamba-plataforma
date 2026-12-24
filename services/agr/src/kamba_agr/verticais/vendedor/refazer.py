"""«Refazer pedido»: a encomenda que expirou sem pagamento volta como carrinho (KAM-398).

Um toque, e o cliente ve o mesmo carrinho **proposto outra vez ao COM**: preco, stock, total e
condicoes de agora, e o que ja nao se vende sai com a razao dita. **O toque nao cria encomenda**:
essa nasce no «Confirmar», com um rascunho novo, e por isso dois toques seguidos dao um carrinho e
nao duas encomendas.

Um carrinho que ja esteja a espera nunca se troca calado pelo pedido antigo: fica, e diz-se.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

from ...validador.render import Oferta
from .apoio import Dependencias, _avisos_com
from .arestas import (
    ARTIGO_FORA_DO_PEDIDO,
    CARRINHO_POR_FECHAR,
    FALHA_DE_MOMENTO,
    PEDIDO_JA_REFEITO,
    PEDIDO_POR_REFAZER,
    PEDIDO_POR_VERIFICAR,
    PEDIDO_REFEITO,
)


async def refazer(deps: Dependencias, estado: Mapping[str, Any], numero: str) -> dict[str, Any]:
    """O delta do `cart_build` de um toque em `refazer:{numero}`."""
    from .guardado import _por_verificar
    from .linhas import _deste_turno, carrinho_vivo, mostrar_outra_vez

    if not deps.varias_linhas or deps.encomendas_expiradas is None:
        return {"avisos": _avisos_com(estado, PEDIDO_POR_REFAZER)}
    no_estado = estado.get("cart") or {}
    do_pedido = no_estado.get("refeito_de") == numero
    if _por_verificar(deps, estado):
        return {"avisos": _avisos_com(estado, PEDIDO_POR_VERIFICAR)}
    if do_pedido and no_estado.get("draft_gasto"):
        return {"avisos": _avisos_com(estado, PEDIDO_JA_REFEITO)}
    antes = no_estado.get("antes") or {}
    if _deste_turno(estado) and antes.get("refeito_de") == numero:
        # O mesmo turno outra vez parte do carrinho que ele trouxe, com a identidade da primeira
        # volta: com outro total, o botao que ja saiu tem de deixar de valer (KAM-283).
        return await mostrar_outra_vez(deps, estado, *_avisos(antes))
    if carrinho_vivo(deps, estado) is not None:
        return await mostrar_outra_vez(deps, estado, *(() if do_pedido else (CARRINHO_POR_FECHAR,)))
    try:
        pedido = await asyncio.to_thread(
            deps.encomendas_expiradas.ler,
            tenant_id=str(estado["tenant_id"]),
            contact_id=str(estado["contact_id"]),
            turn_id=str(estado["turn_id"]),
            numero=numero,
        )
    except Exception:  # noqa: BLE001 — o COM em baixo: o botao continua no ecra
        return {"avisos": _avisos_com(estado, FALHA_DE_MOMENTO)}
    if pedido is None:
        return {"avisos": _avisos_com(estado, PEDIDO_POR_REFAZER)}
    linhas = tuple(l for l in pedido.linhas if _mostra_se(l))
    if not linhas:
        return {"avisos": _avisos_com(estado, PEDIDO_POR_REFAZER)}
    carrinho = {
        "cart_id": "",
        "refeito_de": numero,
        "linhas": tuple({"sku": l.sku, "qty": l.qty} for l in linhas),
        "ofertas": tuple({"sku": l.sku, "nome": l.nome, "preco_tipo": l.preco_tipo} for l in linhas),
        "precos": {l.sku: l.preco_minor for l in linhas if l.preco_minor is not None},
        # Sem total: o do pedido levava a taxa de entao.
        "total_minor": None,
        "faltam_artigos": len(linhas) < len(pedido.linhas),
        "expira_at": deps.relogio() + deps.ttl_do_carrinho_s,
    }
    delta = await mostrar_outra_vez(deps, dict(estado, cart=carrinho), *_avisos(carrinho))
    if "cart" in delta:
        return delta
    # O COM caiu entre as duas chamadas: um carrinho por revalidar nao fica na conversa.
    return {
        "avisos": _avisos_com(estado, FALHA_DE_MOMENTO),
        "cart": None,
        "stage": "browsing",
        "ultima_oferta": None,
    }


def _avisos(trazido: Mapping[str, Any]) -> tuple[str, ...]:
    return (PEDIDO_REFEITO, *((ARTIGO_FORA_DO_PEDIDO,) if trazido.get("faltam_artigos") else ()))


def _mostra_se(linha: Any) -> bool:
    try:
        Oferta(sku=linha.sku, nome=linha.nome, preco_tipo=linha.preco_tipo)
    except ValueError:
        return False
    return True


__all__ = ["refazer"]
