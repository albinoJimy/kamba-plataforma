"""«voltar»: o passo anterior da compra, e mais nenhum sitio o decide (KAM-671).

O que se escreve vale por um toque que ja existe (`modo:mudar`, `zona:atras`, `cart:rever:`, `cart:abrir:`): cada no
continua a fazer o que fazia com ele. Nenhum destes toques larga o carrinho nem regista um pedido.

«sair» fica de fora: nao se sabe se quem o escreve quer recuar ou largar a compra.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ...escolhas import Aberta
from ...saida import (
    MODO_POR_MUDAR,
    OPCAO_VER_O_MENU,
    PREFIXO_DE_ABRIR,
    PREFIXO_DE_MUDAR,
    PREFIXO_DE_REVER,
    PREFIXO_DO_MODO,
    ZONA_ATRAS,
)
from ...tls.contexto import PREFIXO_DE_CONFIRMACAO
from .apoio import Dependencias, _botao_do_turno, _mensagens_deste_turno
from .entrega import escolha_de
from .identificacao import vai_com_o_carrinho
from .leitura import recua
from .linhas import carrinho_vivo
from .ponto_da_compra import (
    BAIRRO,
    MORADA,
    PONTO_DE_LEVANTAMENTO,
    ZONA,
    ponto_da_compra,
)


def pediu_para_voltar(estado: Mapping[str, Any]) -> bool:
    """Se tudo o que o cliente escreveu neste turno foi «voltar»."""
    if _botao_do_turno(estado) or estado.get("input_kind") not in ("text", "audio"):
        return False
    ditas = _mensagens_deste_turno(estado)
    return bool(ditas) and all(recua(t) for t in ditas)


def passo_anterior(deps: Dependencias, estado: Mapping[str, Any], aberta: Aberta | None) -> str | None:
    """O id do toque que leva ao passo anterior, ou `None` sem ter para onde."""
    vivo = carrinho_vivo(deps, estado)
    if vivo is None:
        return OPCAO_VER_O_MENU if deps.menu_de_entrada else None
    ponto = ponto_da_compra(deps, estado)
    if ponto in (ZONA, PONTO_DE_LEVANTAMENTO):
        return MODO_POR_MUDAR
    if ponto in (BAIRRO, MORADA):
        # Com uma zona so nao ha lista onde voltar.
        return MODO_POR_MUDAR if escolha_de(estado).get("zonas_da_loja") == 1 else ZONA_ATRAS
    ids = () if aberta is None else tuple(o.id for o in aberta.opcoes)
    # O carrinho ja esta a vista, com o botao ou com a pergunta do nome: antes dele ha o que o «Alterar» abre.
    a_vista = any(i.startswith((PREFIXO_DE_CONFIRMACAO, PREFIXO_DO_MODO)) and i != MODO_POR_MUDAR for i in ids) or (
        vai_com_o_carrinho(estado) and any(i.startswith(PREFIXO_DE_REVER) for i in ids)
    )
    if a_vista:
        return f"{PREFIXO_DE_REVER if deps.revisao else PREFIXO_DE_MUDAR}{vivo['cart_id']}"
    return f"{PREFIXO_DE_ABRIR}{vivo['cart_id']}"


__all__ = ["passo_anterior", "pediu_para_voltar"]
