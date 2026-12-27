"""Etapa **pos-venda**: o estado de uma encomenda ja feita (`order_status`)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Final

from ...encomenda_expirada import EXPIRADA
from ...tls.erros import NOT_FOUND, VALIDATION_ERROR
from ...validador.render import PREFIXO_DE_PAGO
from .apoio import (
    Dependencias,
    _aviso_do_erro,
    _avisos_com,
    _com_retry,
    _invocar,
    _ultima_resposta,
    numero_do_pedido,
)
from .arestas import (
    COMPRA_POR_REPETIR,
    PAGAMENTO_QUAL_PEDIDO,
    PEDIDO_NAO_ENCONTRADO,
    REFERENCIA_EM_FALTA,
    SEM_PEDIDOS_POR_CONCLUIR,
)
from .encomendas import POR_PAGAR, ler_abertas, lista, toque_da_encomenda, ultima_com_comprovativo, uma
from .leitura import _separar_o_cancelamento, _separar_o_pedido_da_compra, _texto_a_tratar, pede_o_comprovativo
from .pagamento import _declarar_pagamento, _pedido_por_escolher, declarou_pagamento
from .textos import FRASE_DO_AVISO, TEXTOS_DA_CONSULTA

#: A referencia de uma encomenda no texto do cliente.
_REFERENCIA: Final = re.compile(r"\b([A-Za-z]{1,4}-?\d{1,12})\b")


def _perguntamos_a_referencia(estado: Mapping[str, Any], texto: str) -> bool:
    """Se a ultima resposta nossa pediu a referencia, ou disse que a dada nao serve."""
    ultima = _ultima_resposta(estado)
    pedem = (
        FRASE_DO_AVISO[REFERENCIA_EM_FALTA],
        FRASE_DO_AVISO[PEDIDO_NAO_ENCONTRADO],
        *(TEXTOS_DA_CONSULTA[t] for t in ("ha_mais_pedidos", "qual_pagou", "um_de_cada_vez")),
    )
    if texto.isupper():
        # O «nao tem nenhum» fecha o assunto: a seguir, «gravatas» e uma pesquisa, e so o que
        # vem em maiusculas, como na mensagem do pedido, e uma referencia.
        pedem += (TEXTOS_DA_CONSULTA["sem_pedidos"],)
    return any(frase in ultima for frase in pedem)


def da_o_numero_do_pedido(estado: Mapping[str, Any], texto: str, intencao: str | None) -> bool:
    """Se a mensagem da o numero de um pedido, sozinho ou com cortesia a volta.

    Sem a nossa pergunta, so onde as regras nao viram outra coisa: «quero o WH1000XM» e um
    produto.
    """
    perguntado = _perguntamos_a_referencia(estado, texto)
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
        toque = toque_da_encomenda(estado)
        if toque is not None:
            return await _pelo_toque(estado, *toque)
        # Um toque («O meu pedido») nao traz texto: o da janela e de outro turno, e um «paguei»
        # antigo declarava-se outra vez.
        a_consultar = deps.consulta_da_encomenda and estado.get("input_kind") == "interactive"
        texto = "" if a_consultar else _texto_a_tratar(estado)
        declarou = declarou_pagamento(texto)
        respondeu = not declarou and _pedido_por_escolher(deps, estado, texto) is not None
        if (declarou or respondeu) and "declarar_pagamento" in tuple(deps.tools_permitidas):
            declarado = await _declarar_pagamento(deps, estado, texto, so_o_pedido=respondeu)
            if declarado is not None:
                return await _qual_pagou(estado, declarado)
        # KAM-426: primeiro o numero publico, que e o que o cliente tem na mensagem do
        # pagamento. O COM aceita-o no lugar do `order_id`.
        referencia = numero_do_pedido(texto, perguntado=_perguntamos_a_referencia(estado, texto))
        abertas = await ler_abertas(deps, estado) if deps.consulta_da_encomenda else None
        # Com as encomendas a vista, so o numero publico e referencia: «a encomenda da PS5».
        if referencia is None and abertas is None:
            achado = _REFERENCIA.search(texto)
            referencia = achado.group(1) if achado is not None else None
        if referencia is None and abertas is not None:
            if not abertas:
                if deps.comprovativo and pede_o_comprovativo(texto):
                    paga = await ultima_com_comprovativo(deps, estado)
                    if paga is not None:
                        return await uma(deps, estado, paga)
                return {"avisos": _avisos_com(estado, SEM_PEDIDOS_POR_CONCLUIR)}
            if len(abertas) == 1:
                return await uma(deps, estado, abertas[0], pagou=declarou)
            return lista(deps, abertas)
        for encomenda in abertas or ():
            if referencia is not None and encomenda.numero_publico == referencia.upper():
                return await uma(deps, estado, encomenda, pagou=declarou or respondeu)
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
        return await _pela_referencia(estado, referencia)

    async def _pelo_toque(estado: dict[str, Any], prefixo: str, numero: str) -> dict[str, Any]:
        """Uma linha tocada: ver o pedido, ou dizer que foi esse que se pagou (KAM-409).

        O numero volta do canal: so se declara o pagamento de um que esteja entre as encomendas
        deste contacto. Os outros seguem para a consulta, que recusa o de outra pessoa.
        """
        abertas = await ler_abertas(deps, estado)
        encomenda = next((e for e in abertas or () if e.numero_publico == numero), None)
        # Com o COM em baixo declara-se na mesma, como com a referencia escrita: o `declarar`
        # corre na base do AGR e so casa um pedido deste contacto (com a flag que o faz usar o
        # numero).
        as_cegas = abertas is None and prefixo == PREFIXO_DE_PAGO and deps.paguei_escolhe_o_pedido
        if encomenda is None and not as_cegas:
            consultada = await _pela_referencia(estado, numero)
            dados = (consultada.get("draft") or {}).get("dados") or {}
            if (
                prefixo != PREFIXO_DE_PAGO
                or dados.get("estado") != EXPIRADA
                or "declarar_pagamento" not in tuple(deps.tools_permitidas)
            ):
                return consultada
            # KAM-403: e deste contacto, porque a consulta o deu, e expirou. Quem pagou ouve que o
            # prazo passou e fala com um colega, em vez de um «Refazer pedido».
            tardio = await _declarar_pagamento(deps, estado, "", so_o_pedido=True, tocado=numero)
            return consultada if tardio is None else tardio
        if prefixo == PREFIXO_DE_PAGO and "declarar_pagamento" in tuple(deps.tools_permitidas):
            declarado = await _declarar_pagamento(
                deps, estado, "", so_o_pedido=True, tocado=numero
            )
            if declarado is not None:
                return _com_a_pergunta(estado, declarado) if as_cegas else declarado
        if encomenda is None:
            return _com_a_pergunta(estado, await _pela_referencia(estado, numero))
        return await uma(deps, estado, encomenda, pagou=prefixo == PREFIXO_DE_PAGO)

    def _com_a_pergunta(estado: dict[str, Any], delta: dict[str, Any]) -> dict[str, Any]:
        """Uma avaria nao gasta o «qual deles pagou?»: a referencia escrita ainda responde."""
        return {"pedido_por_escolher": estado.get("pedido_por_escolher"), **delta}

    async def _qual_pagou(estado: dict[str, Any], declarado: dict[str, Any]) -> dict[str, Any]:
        """A lista no lugar do «diga-me a referencia», quando ha mais do que um por pagar.

        O `pedido_por_escolher` fica: a referencia escrita continua a responder.
        """
        if not deps.consulta_da_encomenda or PAGAMENTO_QUAL_PEDIDO not in declarado.get("avisos", ()):
            return declarado
        abertas = await ler_abertas(deps, estado) or ()
        por_pagar = [e for e in abertas if e.estado == POR_PAGAR]
        if len(por_pagar) < 2:
            # KAM-535: o outro ainda esta a nascer. Quando o cliente tocar, ja espera o pagamento.
            por_pagar += [e for e in abertas if e.estado == "criada"]
        if len(por_pagar) < 2:
            return declarado
        sem_a_pergunta = {k: v for k, v in declarado.items() if k != "avisos"}
        # A mesma lista outra vez sem explicacao («paguei os dois») parecia avaria.
        ultima = _ultima_resposta(estado)
        repetida = any(TEXTOS_DA_CONSULTA[t] in ultima for t in ("qual_pagou", "um_de_cada_vez"))
        return {**sem_a_pergunta, **lista(deps, por_pagar, pagou=True, repetida=repetida)}

    async def _pela_referencia(estado: dict[str, Any], referencia: str) -> dict[str, Any]:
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
