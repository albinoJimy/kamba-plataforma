"""O que falta saber do cliente pergunta-se com o carrinho, e antes do «Confirmar» (KAM-673).

Ate aqui o resumo saia com o botao, e so o toque nele e que perguntava o nome: quem comprava pela primeira vez
tocava duas vezes, e quem julgava ter acabado na primeira saia sem encomendar.

**A porta fica no `confirm_gate`**: isto muda o sitio da pergunta, e nao quem a exige. Sem se conseguir saber o que
falta, o carrinho sai com o botao, e o toque volta a verificar.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .apoio import Dependencias
from .entrega import entrega_em_falta
from .identificacao import perguntar_com_o_carrinho
from .meios import meios_do_carrinho
from .sugestoes import sugeridos_no_turno


def ja_se_confirma(deps: Dependencias, estado: Mapping[str, Any]) -> bool:
    """Se o carrinho deste turno se mostra com o «Confirmar»: o total e de agora, e nada lhe falta escolher."""
    carrinho = estado.get("cart")
    return (
        isinstance(carrinho, Mapping)
        and estado.get("stage") == "awaiting_confirm"
        and any(f.kind == "total" and f.fact_id == carrinho.get("total_fact_id") for f in estado.get("facts") or ())
        and not sugeridos_no_turno(estado)
        and not carrinho.get("acima_do_maximo")
        and not carrinho.get("ponto_em_falta")
        and meios_do_carrinho(deps, carrinho) != ()
        and entrega_em_falta(deps, carrinho) is None
    )


async def com_o_que_falta_saber(deps: Dependencias, estado: Mapping[str, Any], delta: dict[str, Any]) -> dict[str, Any]:
    """O delta de um turno que mostra o carrinho, com a pergunta do que falta saber do cliente, se falta."""
    if deps.dados_do_cliente is None:
        return delta
    fim = {**estado, **delta}
    if (fim.get("carrinho_do_turno") or {}).get("escolha") is not None or not ja_se_confirma(deps, fim):
        return delta
    return {**delta, **await perguntar_com_o_carrinho(deps, fim)}


__all__ = ["com_o_que_falta_saber", "ja_se_confirma"]
