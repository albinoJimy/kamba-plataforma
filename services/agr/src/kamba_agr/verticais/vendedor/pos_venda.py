"""Etapa **pos-venda**: o estado de uma encomenda ja feita (`order_status`)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Final

from ...tls.erros import NOT_FOUND, VALIDATION_ERROR
from .apoio import (
    Dependencias,
    _aviso_do_erro,
    _avisos_com,
    _com_retry,
    _invocar,
    _ultima_resposta,
    numero_do_pedido,
)
from .arestas import COMPRA_POR_REPETIR, PEDIDO_NAO_ENCONTRADO, REFERENCIA_EM_FALTA
from .leitura import _separar_o_cancelamento, _separar_o_pedido_da_compra, _texto_a_tratar
from .pagamento import _declarar_pagamento, _pedido_por_escolher, declarou_pagamento
from .textos import FRASE_DO_AVISO

#: A referencia de uma encomenda no texto do cliente.
_REFERENCIA: Final = re.compile(r"\b([A-Za-z]{1,4}-?\d{1,12})\b")


def _perguntamos_a_referencia(estado: Mapping[str, Any]) -> bool:
    """Se a ultima resposta nossa pediu a referencia, ou disse que a dada nao serve."""
    ultima = _ultima_resposta(estado)
    return any(
        FRASE_DO_AVISO[aviso] in ultima for aviso in (REFERENCIA_EM_FALTA, PEDIDO_NAO_ENCONTRADO)
    )


def da_o_numero_do_pedido(estado: Mapping[str, Any], texto: str, intencao: str | None) -> bool:
    """Se a mensagem da o numero de um pedido, sozinho ou com cortesia a volta.

    Sem a nossa pergunta, so onde as regras nao viram outra coisa: «quero o WH1000XM» e um
    produto.
    """
    perguntado = _perguntamos_a_referencia(estado)
    return (perguntado or intencao != "produto") and numero_do_pedido(
        texto, perguntado=perguntado
    ) is not None


def order_status(deps: Dependencias):
    """Linha 27: o estado de uma encomenda do **proprio** contacto (§6.2).

    KAM-318: um «paguei» declara primeiro o pagamento manual
    (`_declarar_pagamento`), e so sem cobranca manual segue a consulta.
    """

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        delta = await _estado_ou_declaracao(estado)
        if estado.get("pedido_por_escolher") and "pedido_por_escolher" not in delta:
            # A pergunta vale um turno: o que nao a respondeu larga-a.
            delta = dict(delta, pedido_por_escolher=None)
        if estado.get("input_kind") != "interactive" and _separar_o_pedido_da_compra(
            _separar_o_cancelamento(estado)[1]
        )[0]:
            delta = dict(
                delta,
                avisos=_avisos_com(
                    {"avisos": delta.get("avisos") or estado.get("avisos")}, COMPRA_POR_REPETIR
                ),
            )
        return delta

    async def _estado_ou_declaracao(estado: dict[str, Any]) -> dict[str, Any]:
        texto = _texto_a_tratar(estado)
        declarou = declarou_pagamento(texto)
        respondeu = not declarou and _pedido_por_escolher(deps, estado, texto) is not None
        if (declarou or respondeu) and "declarar_pagamento" in tuple(deps.tools_permitidas):
            declarado = await _declarar_pagamento(deps, estado, texto, so_o_pedido=respondeu)
            if declarado is not None:
                return declarado
        # KAM-426: primeiro o numero publico, que e o que o cliente tem na mensagem do
        # pagamento. O COM aceita-o no lugar do `order_id`.
        referencia = numero_do_pedido(texto, perguntado=_perguntamos_a_referencia(estado))
        if referencia is None:
            achado = _REFERENCIA.search(texto)
            referencia = achado.group(1) if achado is not None else None
        if referencia is None:
            # **«Nao me disse qual» nao e «nao existe»**, e a primeira versao
            # confundia os dois: devolvia `NOT_FOUND`, e o `compose` dizia «Nao
            # encontrei esse **artigo** no **catalogo** da loja» a quem pediu o
            # estado de um pedido. A revisao adversarial mediu a consequencia
            # (achado C2): com o menu do modo deterministico, o texto do turno de
            # um toque **e** o identificador do botao — que nao tem referencia
            # nenhuma —, pelo que a capacidade «estado do pedido» do criterio 2
            # era inalcancavel pelo menu, e sem saida.
            #
            # A correccao e um aviso proprio, e vale nos **dois** modos: o
            # cliente ouve a pergunta em vez de uma frase de catalogo.
            return {"avisos": _avisos_com(estado, REFERENCIA_EM_FALTA)}
        resultado = await _com_retry(
            lambda: _invocar(
                deps, estado, "get_order_status", {"order_id": referencia}
            )
        )
        if not resultado.ok:
            aviso = _aviso_do_erro(resultado)
            if aviso in (NOT_FOUND, VALIDATION_ERROR):
                # O `NOT_FOUND` fala de um artigo, e isto e um pedido; uma referencia sem a
                # forma de nenhum e, para o cliente, a mesma coisa.
                aviso = PEDIDO_NAO_ENCONTRADO
            return {"avisos": _avisos_com(estado, aviso)}
        return {"draft": {"dados": dict(resultado.data)}}

    return no
