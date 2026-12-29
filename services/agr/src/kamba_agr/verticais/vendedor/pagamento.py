"""Etapa **pagamento**: o cliente diz que ja pagou."""

from __future__ import annotations

import datetime
import re
from collections.abc import Mapping, Sequence
from typing import Any, Final

from ...encomendas_abertas import EncomendaAberta
from ...tls.erros import ENTITLEMENT_DENIED, NOT_FOUND, TOOL_NOT_ALLOWED, Fact
from ...tls.pagamento_manual import DECLARADO, FORA_DO_PRAZO, JA_DECLARADO, JA_PAGO, QUAL_PEDIDO
from .apoio import (
    Dependencias,
    _NUMERO_DO_PEDIDO,
    _aviso_do_erro,
    _avisos_com,
    _com_retry,
    _invocar,
    _ultima_resposta,
    chave_do_turno,
    numero_do_pedido,
)
from .arestas import (
    PAGAMENTO_DECLARADO,
    PAGAMENTO_JA_PAGO,
    PAGAMENTO_QUAL_PEDIDO,
    PEDE_COMPROVATIVO,
    PEDIDO_DECLARADO,
)
from .encomendas import POR_PAGAR, ler_abertas, lista, uma
from .textos import TEXTOS_DA_CONSULTA

#: O «paguei» do cliente (KAM-318), sobre o texto sem acentos. **Curto de
#: proposito**: e a forma da declaracao, e e a base que decide se ha cobranca
#: manual a declarar. «Como faco o pagamento?» nao e declaracao.
_DECLARACAO: Final = re.compile(
    r"\b(?:paguei|transferi|transferimos|depositei|"
    r"fiz (?:a|o|uma|um) (?:transferencia|pagamento|deposito))\b"
)
_NAO_E_AGORA: Final = re.compile(r"\b(?:quando|amanha|vou|vamos)\b")

#: Uma oracao com o sinal que a fecha, para o «?» ser so dela.
_ORACOES: Final = re.compile(r"[^.,;!?\n]+[.,;!?]*")
_NAO_DECLARACAO: Final = re.compile(r"\bnao\s+(?:\w+\s+)?(?:paguei|pagamos|transferi|depositei|fiz)\b")

#: Uma frase sobre pagar (emenda ao KAM-318, achado 3): o que distingue «quero
#: pagar o X» de «quero o X» quando as regras dao `produto` a ambas.
_FALA_DE_PAGAR: Final = re.compile(r"\bpag")


def fala_de_pagar(texto: str) -> bool:
    from ...validador.normalizacao import sem_acento

    return _FALA_DE_PAGAR.search(sem_acento(texto.lower())) is not None


def declarou_pagamento(texto: str) -> bool:
    """Se o cliente disse que pagou, por palavras (KAM-318)."""
    from ...validador.normalizacao import sem_acento

    normalizado = sem_acento(texto.lower())
    # Achado 4 da revisao adversarial: uma pergunta («ja paguei?», «quando fiz o
    # pagamento?») nao e declaracao, nem o que ainda se vai fazer. Decide-se por
    # oracao: «ja paguei, pode confirmar?» declara.
    return any(
        _DECLARACAO.search(oracao)
        and not oracao.endswith("?")
        and not _NAO_E_AGORA.search(oracao)
        and not _NAO_DECLARACAO.search(oracao)
        for oracao in _ORACOES.findall(normalizado)
    )


def _pedido_por_escolher(deps: Dependencias, estado: Mapping[str, Any], texto: str) -> str | None:
    """O numero que responde a um «qual pedido?» do turno anterior, ou `None`.

    So com a flag, so com a pergunta guardada no prazo do carrinho, e so com um
    `numero_publico` no texto. O numero nao escolhe nada por si: o `declarar`
    so o usa se casar uma cobranca manual **do proprio contacto**.
    """
    if not deps.paguei_escolhe_o_pedido:
        return None
    pergunta = estado.get("pedido_por_escolher")
    if not isinstance(pergunta, Mapping):
        return None
    if deps.relogio() - float(pergunta.get("em") or 0) > deps.ttl_do_carrinho_s:
        return None
    if _nao_diz_que_foi_esse(texto):
        return None
    achado = _NUMERO_DO_PEDIDO.search(texto.upper())
    return achado.group(1) if achado is not None else None


#: O que, na oracao do numero, diz que nao foi esse ou que ainda nao foi (KAM-563).
_NEGA_OU_ADIA: Final = re.compile(r"\b(?:nao|nem|sem ser|menos)\b")


def _nao_diz_que_foi_esse(texto: str) -> bool:
    """«Nao foi o X», «o X ainda nao», «vou pagar o X amanha» ou «o X ja saiu?» nao respondem a pergunta.

    Declarar por elas avisava o dono de um pagamento que o cliente negou. O turno segue para a consulta
    desse pedido. «O X, pode confirmar?» responde.
    """
    from ...validador.normalizacao import sem_acento

    oracoes = _ORACOES.findall(sem_acento(texto.lower()))
    return any(
        (o.endswith("?") and "confirm" not in o)
        or (_NUMERO_DO_PEDIDO.search(o.upper()) and (_NEGA_OU_ADIA.search(o) or _NAO_E_AGORA.search(o)))
        for o in oracoes
    )


async def _qual_pagou(
    deps: Dependencias,
    estado: Mapping[str, Any],
    a_nascer: Sequence[str],
    fora_do_prazo: Sequence[Mapping[str, str]] = (),
    *,
    escolheu_o_que_nasce: bool,
) -> dict[str, Any]:
    """«Qual deles pagou?», com a lista quando ha mais do que um, ou com a pergunta escrita.

    O `pedido_por_escolher` fica: a referencia escrita continua a responder. Os que estao `a_nascer`
    (KAM-535) vem na lista: quem os escolhe antes de tempo ouve a mesma pergunta outra vez. Os que
    fecharam por prazo (KAM-584) vem primeiro, porque foi o aviso deles que mandou escrever «já paguei».
    """
    guarda = {"pedido_por_escolher": {"em": deps.relogio()}} if deps.paguei_escolhe_o_pedido else {}
    if deps.consulta_da_encomenda:
        fechados = [_fechado(f) for f in fora_do_prazo]
        numeros = {e.numero_publico for e in fechados}
        por_pagar = fechados + [
            e for e in await ler_abertas(deps, estado) or ()
            if (e.estado == POR_PAGAR or e.numero_publico in a_nascer) and e.numero_publico not in numeros
        ]
        if len(por_pagar) > 1:
            # A mesma lista outra vez sem explicacao («paguei os dois») parecia avaria. A quem escolheu
            # um so, o «um de cada vez» mandava-o escolher o outro.
            ultima = _ultima_resposta(estado)
            repetida = not escolheu_o_que_nasce and any(
                TEXTOS_DA_CONSULTA[t] in ultima for t in ("qual_pagou", "um_de_cada_vez")
            )
            return {**guarda, **lista(deps, por_pagar, pagou=True, repetida=repetida)}
    return {"avisos": _avisos_com(estado, PAGAMENTO_QUAL_PEDIDO), **guarda}


def _fechado(dados: Mapping[str, Any], **mais: Any) -> EncomendaAberta:
    """O pedido que fechou por prazo, com o que a `declarar_pagamento` leu dele."""
    return EncomendaAberta(
        str(dados["order_id"]), str(dados["numero_publico"]), POR_PAGAR, cobranca_vencida=True, **mais
    )


async def _declarar_pagamento(
    deps: Dependencias, estado: Mapping[str, Any], texto: str, *, so_o_pedido: bool = False, tocado: str | None = None
) -> dict[str, Any] | None:
    """O «paguei» a `declarar_pagamento`, ou `None` se o turno segue o fluxo de sempre.

    Com `so_o_pedido` o turno e a resposta a um «qual pedido?», sem «paguei»: um
    `qual_pedido` outra vez quer dizer que a referencia nao e de nenhum pedido do
    contacto a espera, e o turno segue o fluxo de sempre em vez de perguntar de
    novo, menos se for de um que ainda esta a nascer (KAM-535). Com `tocado` o numero e o da linha que o cliente escolheu na lista (KAM-409).

    **Por regra, e nao pelo modelo**, como o «aceito» do orcamento: a declaracao
    e um acto de pagamento, e as palavras que a dizem ja trazem o turno ao
    `order_status` pelas regras do `classify` (`pagamento_estado`, ou
    `encomenda` com a referencia). Sem cobranca manual (`NOT_FOUND`) ou sem a
    tool ligada, segue a consulta de sempre: um «paguei» por referencia
    Multicaixa nao e deste caminho.
    """
    argumentos: dict[str, Any] = {}
    pedido = tocado or numero_do_pedido(texto, perguntado=so_o_pedido)
    if pedido is None:
        achado = _NUMERO_DO_PEDIDO.search(texto.upper())
        pedido = achado.group(1) if achado is not None else None
    if pedido is not None:
        argumentos["pedido"] = pedido
    resultado = await _com_retry(
        lambda: _invocar(deps, estado, "declarar_pagamento", argumentos, chave=chave_do_turno(estado))
    )
    if resultado.ok:
        desfecho = resultado.data.get("desfecho")
        a_nascer = tuple(resultado.data.get("a_nascer") or ())
        escolheu_o_que_nasce = pedido is not None and pedido.upper() in a_nascer
        if desfecho == QUAL_PEDIDO and (escolheu_o_que_nasce or not so_o_pedido):
            return await _qual_pagou(
                deps, estado, a_nascer, tuple(resultado.data.get("fora_do_prazo") or ()),
                escolheu_o_que_nasce=escolheu_o_que_nasce,
            )
        if desfecho == JA_PAGO:
            # So nasce com a flag (`declarar`), e fecha a pergunta como o declarado.
            # O estado que a tool leu vai no `draft.dados`: e o que a guarda de
            # saida aceita como evento para a frase dizer «pago».
            return {
                "avisos": _avisos_com(estado, PAGAMENTO_JA_PAGO),
                "pedido_por_escolher": None,
                "draft": {"dados": {"estado": resultado.data.get("estado")}},
            }
        if desfecho == FORA_DO_PRAZO:
            # KAM-401: o pedido, que o prazo passou, e o botao do colega.
            abertas = await ler_abertas(deps, estado) or ()
            fechado = _fechado(
                resultado.data,
                # KAM-510: a parte que a loja ja recebeu diz-se tambem aqui. Sem a leitura, fica so o prazo.
                pagamento=next((e.pagamento for e in abertas if e.order_id == str(resultado.data["order_id"])), None),
            )
            return {**await uma(deps, estado, fechado), "pedido_por_escolher": None}
        if desfecho in (DECLARADO, JA_DECLARADO):
            pede = (PEDE_COMPROVATIVO,) if resultado.data.get("pede_comprovativo") else ()
            declarado: dict[str, Any] = {"avisos": _avisos_com(estado, PAGAMENTO_DECLARADO, *pede)}
            if numero := resultado.data.get("numero_publico"):
                # KAM-584: diz-se de que pedido e, para o cliente ver se foi esse.
                lido_em = datetime.datetime.fromtimestamp(deps.relogio(), datetime.UTC).isoformat()
                declarado["facts"] = (Fact(PEDIDO_DECLARADO, "order_number", str(numero), lido_em),)
            if deps.paguei_escolhe_o_pedido:
                declarado["pedido_por_escolher"] = None
            return declarado
        return None
    if getattr(resultado.error, "codigo", "") in (NOT_FOUND, TOOL_NOT_ALLOWED, ENTITLEMENT_DENIED):
        return None
    return {"avisos": _avisos_com(estado, _aviso_do_erro(resultado))}
