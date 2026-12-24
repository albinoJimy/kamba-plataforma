"""«Refazer pedido»: a encomenda que expirou sem pagamento volta como carrinho (KAM-398).

Um toque, e o cliente ve o mesmo carrinho **proposto outra vez ao COM**: preco, stock, total e
condicoes de agora, e o que ja nao se vende sai com a razao dita. **O toque nao cria encomenda**:
essa nasce no «Confirmar», com um rascunho novo, e por isso dois toques seguidos dao um carrinho e
nao duas encomendas.

Um carrinho que ja esteja a espera nunca se troca calado pelo pedido antigo: fica, e diz-se.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Mapping
from typing import Any, Final

from ...encomenda_expirada import JaNaoExpirada
from ...saida import PREFIXO_DE_REFAZER
from ...validador.render import Oferta
from .apoio import Dependencias, _avisos_com, _mensagens_deste_turno
from .arestas import (
    ARTIGO_FORA_DO_PEDIDO,
    CARRINHO_POR_FECHAR,
    CARRINHO_VAZIO,
    FALHA_DE_MOMENTO,
    PEDIDO_AINDA_CONTA,
    PEDIDO_JA_REFEITO,
    PEDIDO_POR_REFAZER,
    PEDIDO_POR_VERIFICAR,
    PEDIDO_REFEITO,
)
from .leitura import sem_acento_minusculo


#: «refazer o pedido», «quero refazer a encomenda», «refaz». So o verbo: «ainda quero o pedido»
#: tanto pode ser o que expirou como o que esta por pagar.
_REFAZER: Final = re.compile(
    r"^\W*(?:(?:quero|queria|gostava de|pode|podem|podes|posso|sim|ola|por favor|entao)\W+)*"
    r"refa(?:zer|z|ca|cam|zem)(?:-o|-me)?(?:\W+(?:o|a|esse|essa|este|esta|meu|minha|me|mesmo|mesma|ultimo|ultima"
    r"|pedido|encomenda|compra|que|expirou|por|favor|pfv|outra|vez))*\W*$"
)


async def pedido_a_refazer(
    deps: Dependencias, estado: Mapping[str, Any], aberta: Any
) -> str | None:
    """O numero do pedido de quem **escreveu** «refazer pedido», ou `None`.

    Com o botao no ecra decide a leitura das opcoes (KAM-458), que sabe de que pedido e. Sem ele,
    e o ultimo que expirou. Sem leitura segue o caminho de sempre.
    """
    if not deps.revisao or not deps.varias_linhas or deps.encomendas_expiradas is None:
        return None
    if not any(_REFAZER.match(sem_acento_minusculo(t)) for t in _mensagens_deste_turno(estado)):
        return None
    if aberta is not None and any(o.id.startswith(PREFIXO_DE_REFAZER) for o in aberta.opcoes):
        return None
    try:
        return await asyncio.to_thread(
            deps.encomendas_expiradas.ultima,
            tenant_id=str(estado["tenant_id"]),
            contact_id=str(estado["contact_id"]),
            turn_id=str(estado["turn_id"]),
        )
    except Exception:  # noqa: BLE001 — o COM em baixo: responde a consulta dos pedidos
        return None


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
        delta = await mostrar_outra_vez(deps, estado, *(() if do_pedido else (CARRINHO_POR_FECHAR,)))
        if CARRINHO_VAZIO in delta["avisos"]:
            # Nada ficou a espera: o cliente ve o que saiu, e o botao continua no ecra.
            delta["avisos"] = tuple(a for a in delta["avisos"] if a != CARRINHO_POR_FECHAR)
        return delta
    try:
        pedido = await asyncio.to_thread(
            deps.encomendas_expiradas.ler,
            tenant_id=str(estado["tenant_id"]),
            contact_id=str(estado["contact_id"]),
            turn_id=str(estado["turn_id"]),
            numero=numero,
        )
    except JaNaoExpirada:
        return {"avisos": _avisos_com(estado, PEDIDO_AINDA_CONTA)}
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


__all__ = ["pedido_a_refazer", "refazer"]
