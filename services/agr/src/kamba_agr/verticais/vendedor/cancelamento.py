"""O «cancelar» do cliente: o que se largou, e o que continua registado (KAM-460).

**Nada aqui cancela uma encomenda**: o cancelamento verdadeiro e do KAM-399. O «cancelar» so
larga o carrinho, e quem ja confirmou tem uma encomenda no COM. Le-se la, em cada pedido, e
diz-se ao cliente que ela continua. O modelo nao entra nisto: a leitura e uma porta
(`Dependencias.encomendas_abertas`), e nao uma tool.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from typing import Any, Final

from .apoio import REPETICOES_DE_UPSTREAM, Dependencias, _avisos_com, _mensagens_deste_turno, numero_do_pedido
from .arestas import CANCELAMENTO_POR_CONFIRMAR, CARRINHO_LARGADO, PEDIDO_CONTINUA_REGISTADO
from .guardado import largar
from .leitura import largou_o_carrinho, quer_cancelar
from .textos import FRASE_DO_AVISO, MSG_CANCELADO, TEXTOS_DO_CANCELAMENTO

#: Os estados de uma encomenda que ainda se podia querer cancelar (dicionario, `order_state`). De
#: fora ficam as concluidas, que um COM anterior ao filtro `nao_concluidas` devolve na mesma, e a
#: `reembolso_pendente`, que ja se esta a desfazer. *Proposta*.
POR_CONCLUIR: Final = frozenset(
    "criada aguarda_pagamento pendente_confirmacao paga em_entrega entrega_falhada em_disputa".split()
)

#: Quantas referencias se dizem ao cliente. As mais recentes; o colega recebe-as todas. *Proposta*.
MAXIMO_DE_REFERENCIAS: Final = 3

#: Durante quanto tempo o colega que receba a conversa ve que o cliente pediu para cancelar. Um
#: dia, porque o botao «Falar com um colega» fica no ecra e pode ser tocado horas depois. *Proposta*.
PRAZO_PARA_O_COLEGA_S: Final = 86_400


async def ler_o_que_continua(
    deps: Dependencias, estado: Mapping[str, Any], *, larga: bool = True
) -> dict[str, Any]:
    """`{"cancelamento_pedido": …}` deste «cancelar»: o carrinho que largou e as encomendas que ficam.

    `larga=False` e o do carrinho de varias linhas, que so tira um artigo.
    """
    carrinho = estado.get("cart")
    carrinho = carrinho if larga and isinstance(carrinho, Mapping) else {}
    anterior = _do_turno(estado)
    textos = [] if estado.get("input_kind") == "interactive" else _mensagens_deste_turno(estado)
    # A encomenda pode ter nascido sem o assistente o saber.
    incerta = bool(carrinho.get("criacao_incerta") or anterior.get("incerta"))
    abertas = await _encomendas_abertas(deps, estado)
    # O cliente disse qual. Se nao e nenhuma das abertas, diz-se isso, e nao «cancelada».
    indicado = next((n for t in textos if (n := numero_do_pedido(t)) is not None), None)
    por_achar = indicado if abertas is not None and indicado and indicado not in abertas else None
    if indicado in (abertas or ()):
        abertas = (indicado,)
    elif por_achar:
        abertas = ()
    # O turno que se repete ja nao encontra o carrinho que largou na primeira volta.
    vivo = _por_confirmar(deps, carrinho)
    quer = not textos or any(quer_cancelar(t) for t in textos)
    # KAM-393. O guardado tambem se larga, e com ele o lembrete. Sem carrinho a vista, so com um
    # pedido claro que nao seja de uma encomenda: «não quero essa» fala de outra coisa.
    as_escuras = not indicado and (quer or any(largou_o_carrinho(t) for t in textos))
    guardado = larga and (vivo or as_escuras) and await largar(
        deps, estado, carrinho.get("guardado_id") if vivo else None
    )
    largou = vivo or guardado or bool(anterior.get("carrinho"))
    return {
        "cancelamento_pedido": {
            "pedidos": abertas or (),
            "por_confirmar": abertas is None or (incerta and not abertas),
            "por_achar": por_achar if deps.encomendas_abertas is not None else None,
            "nenhum": quer and not largou and not abertas and deps.encomendas_abertas is not None,
            "quer": quer,
            "carrinho": largou,
            "guardado": bool(guardado and not vivo) or bool(anterior.get("guardado")),
            "incerta": incerta,
            "em": deps.relogio(),
            "turn_id": estado["turn_id"],
        }
    }


def nada_a_cancelar(estado: Mapping[str, Any]) -> dict[str, Any]:
    """O «nao quero cancelar»: apaga o que o colega ia ler, e a resposta di-lo."""
    return {"desistiu": True, "turn_id": estado["turn_id"]}


def _por_confirmar(deps: Dependencias, carrinho: Mapping[str, Any]) -> bool:
    return (
        bool(carrinho)
        and not (carrinho.get("draft_gasto") or carrinho.get("criacao_incerta"))
        and float(carrinho.get("expira_at", 0)) > deps.relogio()
    )


async def _encomendas_abertas(
    deps: Dependencias, estado: Mapping[str, Any]
) -> tuple[str, ...] | None:
    """As referencias das encomendas por concluir do contacto, da mais recente para tras, ou `None` se nao se conseguiu ler.

    Sem porta (o AGR sem COM) nao ha quem crie encomendas, e nao ha nenhuma a dizer.
    """
    if deps.encomendas_abertas is None:
        return ()
    for _ in range(1 + REPETICOES_DE_UPSTREAM):
        try:
            lidas = await asyncio.to_thread(
                deps.encomendas_abertas.ler,
                tenant_id=estado["tenant_id"],
                contact_id=estado["contact_id"],
                turn_id=estado["turn_id"],
            )
        except Exception:  # noqa: BLE001 — nao saber diz-se ao cliente; nunca passa por «nao ha»
            continue
        return tuple(e.numero_publico for e in lidas if e.estado in POR_CONCLUIR)
    return None


def _do_turno(estado: Mapping[str, Any]) -> Mapping[str, Any]:
    pedido = estado.get("cancelamento_pedido") or {}
    return pedido if pedido.get("turn_id") == estado.get("turn_id") else {}


def resposta_ao_cancelar(estado: Mapping[str, Any]) -> str:
    """A resposta do turno que **so** pediu para cancelar.

    Sai pelo `safe_reply`, que passa ao lado do *renderer*: as referencias vem do COM e podem
    levar algarismos.
    """
    pedido = _do_turno(estado)
    if pedido.get("desistiu"):
        return TEXTOS_DO_CANCELAMENTO["fica_como_esta"]
    if pedido.get("pedidos"):
        texto = _o_que_continua(pedido["pedidos"])
    elif pedido.get("por_confirmar"):
        texto = TEXTOS_DO_CANCELAMENTO["por_confirmar"]
    elif pedido.get("por_achar"):
        texto = TEXTOS_DO_CANCELAMENTO["por_achar"].format(pedido=pedido["por_achar"])
    elif pedido.get("nenhum"):
        return TEXTOS_DO_CANCELAMENTO["nenhum"]
    elif pedido.get("guardado"):
        # O cliente nao o tinha a vista: diz-se o que se largou.
        return FRASE_DO_AVISO[CARRINHO_LARGADO]
    else:
        return MSG_CANCELADO
    if pedido.get("carrinho"):
        return f"{TEXTOS_DO_CANCELAMENTO['carrinho_largado']} {texto}"
    return texto


def _o_que_continua(numeros: Sequence[str]) -> str:
    ditos = numeros[:MAXIMO_DE_REFERENCIAS]
    if len(ditos) == 1:
        return TEXTOS_DO_CANCELAMENTO["continua"].format(pedido=ditos[0])
    chave = "continuam_e_mais" if len(numeros) > len(ditos) else "continuam"
    return TEXTOS_DO_CANCELAMENTO[chave].format(pedidos=f"{', '.join(ditos[:-1])} e {ditos[-1]}")


def avisos_do_cancelar(estado: Mapping[str, Any], delta: Mapping[str, Any]) -> tuple[str, ...]:
    """Os avisos do turno que cancelou **e** pediu outra coisa, sobre os que o `delta` ja leva."""
    pedido = delta["cancelamento_pedido"]
    codigos = (
        (PEDIDO_CONTINUA_REGISTADO,)
        if pedido["pedidos"]
        else (CANCELAMENTO_POR_CONFIRMAR,)
        if pedido["por_confirmar"] or pedido["por_achar"]
        else ()
    )
    if pedido["carrinho"] and (codigos or pedido["guardado"]):
        codigos = (CARRINHO_LARGADO, *codigos)
    return _avisos_com({"avisos": delta.get("avisos") or estado.get("avisos")}, *codigos)


def com_o_aviso_do_cancelar(estado: Mapping[str, Any], texto: str) -> str:
    """O `texto` com o aviso do cancelamento antes, nas respostas que nao passam no `compose`."""
    do_cancelar = (CARRINHO_LARGADO, PEDIDO_CONTINUA_REGISTADO, CANCELAMENTO_POR_CONFIRMAR)
    ditos = [FRASE_DO_AVISO[a] for a in do_cancelar if a in (estado.get("avisos") or ())]
    return "\n".join([*ditos, texto])


def para_o_colega(estado: Mapping[str, Any], agora: float) -> str | None:
    """O que o cliente quis cancelar, para o resumo da passagem; `None` se nao pediu ha pouco."""
    pedido = estado.get("cancelamento_pedido") or {}
    if agora - float(pedido.get("em") or 0) > PRAZO_PARA_O_COLEGA_S:
        return None
    # Sem um pedido claro de cancelar, a loja sabe de que encomenda se falou, e nao que a cancele.
    nome = "quer_cancelar_o_pedido" if pedido.get("quer") else "pedido_de_que_se_falou"
    if pedido.get("pedidos"):
        return f"{nome}=" + ",".join(pedido["pedidos"])
    por_ver = pedido.get("por_confirmar") or pedido.get("por_achar")
    return f"{nome}=por_confirmar_no_sistema" if por_ver else None
