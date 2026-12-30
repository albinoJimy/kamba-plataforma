"""A encomenda que ficou sem resposta, do lado do turno (KAM-440).

O `create_order` pergunta logo se ela existe, e deixa a duvida escrita se nao souber. Quem volta a
perguntar e o consumidor do evento (`eventos/incertas.py`), que nao toca no *checkpoint*: por isso o
`ingest` do turno seguinte acerta o carrinho com o que o COM disser entao.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any, Final

from ...encomenda_incerta import (
    CRIADA,
    IDADE_DEFINITIVA_S,
    INEXISTENTE,
    PRAZO_DA_DUVIDA_S,
    IncertaPorLer,
    Situacao,
)
from ...saida import PREFIXO_DO_MEIO, meio_e_referencia
from ...tls.contexto import PREFIXO_DE_CONFIRMACAO
from .apoio import Dependencias, _botao_do_turno

#: O que um carrinho em duvida leva no *checkpoint*, e deixa de levar quando se sabe.
MARCAS_DA_DUVIDA: Final = ("criacao_incerta", "incerta")


def _rascunho(estado: Mapping[str, Any]) -> dict[str, Any] | None:
    """As partes da intencao que o carrinho guarda, com o contacto que as confirmou."""
    carrinho = estado.get("cart") or {}
    draft_id, versao = carrinho.get("draft_id"), carrinho.get("draft_version")
    if not draft_id or not versao:
        return None
    contacto = (carrinho.get("incerta") or {}).get("contact_id") or estado["contact_id"]
    return {
        "tenant_id": str(estado["tenant_id"]),
        "contact_id": str(contacto),
        "draft_id": str(draft_id),
        "draft_version": int(versao),
        "turn_id": str(estado["turn_id"]),
    }


async def perguntar_ao_com(deps: Dependencias, estado: Mapping[str, Any]) -> Situacao | None:
    """O que o COM sabe da intencao do carrinho, ou `None` se nao respondeu."""
    partes = _rascunho(estado)
    if deps.incertas is None or partes is None:
        return None
    try:
        return await asyncio.to_thread(lambda: deps.incertas.situacao(**partes))
    except IncertaPorLer as erro:
        deps.incertas.avisar(str(erro))
        return None


async def deixar_anotada(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any] | None:
    """O carrinho com a marca, depois de a duvida ficar escrita. `None`: nao ficou, e vai a uma pessoa."""
    carrinho = dict(estado.get("cart") or {})
    carrinho.pop("incerta", None)  # outra confirmacao e outra duvida, e do contacto de agora
    partes = _rascunho({**estado, "cart": carrinho})
    if deps.incertas is None or partes is None or not carrinho.get("cart_id"):
        return None
    try:
        await asyncio.to_thread(
            lambda: deps.incertas.anotar(
                **partes, conversation_id=str(estado["conversation_id"]), cart_id=str(carrinho["cart_id"])
            )
        )
    except Exception:  # noqa: BLE001 — sem o evento ninguem voltava a perguntar
        deps.incertas.avisar("duvida_por_escrever")
        return None
    return {
        **carrinho,
        "criacao_incerta": True,
        "incerta": {
            "turn_id": estado["turn_id"],
            "contact_id": partes["contact_id"],
            "em": deps.relogio(),
        },
    }


def por_esclarecer(deps: Dependencias, estado: Mapping[str, Any]) -> bool:
    """Se ainda se esta a perguntar pela encomenda deste carrinho.

    Enquanto dura, o carrinho nao se troca nem se larga: outro igual dava a segunda encomenda, e o
    «Confirmar» de quem lhe disser que ela nao ficou feita e o deste.
    """
    carrinho = estado.get("cart") or {}
    duvida = carrinho.get("incerta")
    return (
        deps.incertas is not None
        and bool(carrinho.get("criacao_incerta"))
        and isinstance(duvida, Mapping)
        and deps.relogio() - float(duvida.get("em", 0)) < PRAZO_DA_DUVIDA_S
    )


def largar_o_carrinho(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any]:
    """O delta de quem cancela: o carrinho sai, a nao ser que possa ja ser uma encomenda."""
    if por_esclarecer(deps, estado):
        return {}
    from .linhas import carrinho_vivo  # o `linhas.py` chega aqui pelo `carrinho.py`

    # KAM-597. O pedido ja registado nao se largou: quem o cancela mesmo e o `cancelar_encomenda.py`.
    fica = estado.get("stage") == "awaiting_payment" and carrinho_vivo(deps, estado) is None
    return {"cart": None} if fica else {"cart": None, "stage": "browsing"}


def _confirma_outra_vez(estado: Mapping[str, Any], carrinho: Mapping[str, Any]) -> bool:
    """O toque volta a pedir este carrinho: se ela existe, o `create_order` devolve-a, com a mesma chave."""
    botao = _botao_do_turno(estado)
    do_meio = meio_e_referencia(PREFIXO_DO_MEIO, botao)
    citado = do_meio[1] if do_meio else botao.removeprefix(PREFIXO_DE_CONFIRMACAO)
    return bool(botao) and citado == carrinho.get("cart_id")


async def acertar_o_carrinho(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any]:
    """O delta do `ingest`: o carrinho deixa de estar em duvida se o COM ja souber responder.

    So le e so mexe no estado. Quem o diz ao cliente e o consumidor do evento.
    """
    carrinho = estado.get("cart")
    if deps.incertas is None or not isinstance(carrinho, Mapping):
        return {}
    duvida = carrinho.get("incerta")
    if not carrinho.get("criacao_incerta") or not isinstance(duvida, Mapping):
        return {}
    agora = deps.relogio()
    repete = _confirma_outra_vez(estado, carrinho) and float(carrinho.get("expira_at", 0)) > agora
    lida = await perguntar_ao_com(deps, estado)
    sem_marca = {c: v for c, v in carrinho.items() if c not in MARCAS_DA_DUVIDA}
    if lida is not None and lida.situacao == CRIADA:
        return {} if repete else {
            "stage": "awaiting_payment",
            "cart": {
                **sem_marca,
                "draft_gasto": duvida["turn_id"],
                **({"encomenda_id": lida.order_id} if deps.meios else {}),
            },
        }
    if (
        lida is not None
        and lida.situacao == INEXISTENTE
        and agora - float(duvida.get("em", agora)) >= IDADE_DEFINITIVA_S
    ):
        # Tambem no toque: sem a marca, um preco ou um stock que mudou volta a propor-se.
        return {"cart": sem_marca}
    return {}
