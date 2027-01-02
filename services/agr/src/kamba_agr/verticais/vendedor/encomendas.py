"""Consultar as encomendas por concluir e retomar o pagamento de uma (KAM-409).

O cliente ve os pedidos dele nesta loja, escolhe um numa lista e recebe os botoes que o estado
permite. **So accoes que existem**: retomar o pagamento de um pedido por pagar, escolher o que fazer
com um artigo em falta (KAM-406), e ver o comprovativo de um pago (KAM-407). Cancelar pede-se por
«cancelar» (`cancelar_encomenda.py`).

Os ids levam o numero publico, e nao o `order_id`: e o que o cliente ja ve. Um numero que volta
no toque procura-se sempre entre as encomendas **deste contacto nesta loja**; o de outra pessoa
da a mesma frase que um que nao existe (§6.2).
"""

from __future__ import annotations

import asyncio
import datetime
from collections.abc import Mapping, Sequence
from typing import Any, Final

from ...aprovacao_da_loja import ROTULO as ROTULO_DA_APROVACAO, TEXTOS_AO_CLIENTE as TEXTOS_DA_APROVACAO, ler_ate
from ...encomendas_abertas import EncomendaAberta
from ...eventos.ao_dono import POR_PAGAR as ESTADOS_POR_PAGAR
from ...encomenda_expirada import EXPIRADA
from ...pagamento_por_concluir import A_TENTAR, EM_VERIFICACAO, ROTULOS_POR_CONCLUIR, SEM_RESPOSTA, PagamentoPorConcluir, TEXTOS_EM_CURSO, botoes
from ...saida import (
    PREFIXO_DA_CORRECCAO,
    PREFIXO_DA_FALTA,
    PREFIXO_DA_FORMA,
    PREFIXO_DE_DESISTIR,
    PREFIXO_DE_OUTRO_MEIO,
    PREFIXO_DE_REFAZER,
    PREFIXO_DE_RETOMAR,
    PREFIXO_DO_COMPROVATIVO,
    PREFIXO_DO_NOVO_DIA,
    PREFIXO_DO_RECEBEU,
    meio_e_referencia,
)
from ...tls.comprovativo import ESTADOS_COM_COMPROVATIVO
from ...tls.correccao import (
    TEXTOS_DA_CORRECCAO,
    Correccao,
    correccao_do_toque,
    opcoes_da_correccao,
    texto_da_resposta,
)
from ...tls.erros import NOT_FOUND, VALIDATION_ERROR, Fact
from ...tls.saida_da_encomenda import (
    EM_TRANSITO,
    ENTREGUE,
    FALHADA,
    TEXTOS_DA_ENTREGA_FEITA,
    LeituraDaEntrega,
    frase_da_falha,
    linha_do_dia,
    novo_dia_do_toque,
    opcoes_do_novo_dia,
    opcoes_do_recebeu,
    texto_do_novo_dia,
    texto_do_recebi,
)
from ...tls.levantamento import factos_das_linhas
from ...tls.preparacao import (
    PRONTA,
    TEXTOS_DA_PREPARACAO,
    ainda_prepara,
    frase_da_preparacao,
    linhas_do_levantamento,
    nota_do_numerario,
    opcoes_da_falta,
    saida_do_toque,
    texto_da_escolha,
)
from ...validador.render import PREFIXO_DE_ENCOMENDA, PREFIXO_DE_PAGO
from .apoio import (
    Dependencias,
    _aviso_do_erro,
    _botao_do_turno,
    _com_retry,
    _invocar,
    _opcao_do_turno,
    _resposta_estatica,
)
from .arestas import PEDIDO_NAO_ENCONTRADO
from .meios import como_se_paga, encomenda_do_toque, ha_outro_meio, mudar_de_meio
from .pedido_visto import viu
from .textos import (
    BOTAO_HUMANO,
    FRASE_DO_AVISO,
    FRASE_DO_ESTADO,
    MSG_PEDIDO_REGISTADO,
    ROTULO_DO_ESTADO,
    ROTULO_POR_CONFIRMAR,
    ROTULO_DO_PRAZO_TERMINADO,
    TEXTOS_DA_CONSULTA,
    TEXTOS_DA_ENTRADA,
    TEXTOS_DOS_MEIOS,
)

#: Quantas encomendas a lista mostra (criterio do ticket).
MAXIMO_NA_LISTA: Final = 5
#: O unico estado em que ha pagamento a retomar.
POR_PAGAR: Final = "aguarda_pagamento"


#: A entrega na lista, a frente do pagamento (KAM-408).
_ROTULO_DA_ENTREGA: Final = {
    EM_TRANSITO: "A caminho",
    FALHADA: "Entrega por resolver",
    ENTREGUE: "Entregue",
}


def frase_da_entrega(entrega: str) -> str | None:
    """A mesma frase aprovada do estado, para uma encomenda que saiu por pagar."""
    do_estado = {EM_TRANSITO: "em_entrega", FALHADA: "entrega_falhada", ENTREGUE: "entregue"}
    return FRASE_DO_ESTADO.get(do_estado.get(entrega, ""))


def toque_da_encomenda(estado: Mapping[str, Any]) -> tuple[str, str] | None:
    """`(prefixo, numero publico)` de um toque numa encomenda, ou `None`."""
    tocada = _opcao_do_turno(estado)
    da_encomenda = (PREFIXO_DE_ENCOMENDA, PREFIXO_DE_PAGO, PREFIXO_DE_RETOMAR)
    return tocada if tocada is not None and tocada[0] in da_encomenda else None


async def ler_abertas(
    deps: Dependencias, estado: Mapping[str, Any]
) -> tuple[EncomendaAberta, ...] | None:
    """As por concluir, com as que ainda se pagam primeiro, ou `None` se a leitura falhou."""
    if deps.encomendas_abertas is None:
        return None
    try:
        return await ler_as_abertas(deps, estado)
    except Exception:  # noqa: BLE001 — sem a leitura, segue a pergunta da referencia
        return None


#: Quanto uma resposta espera por saber se ainda ha o que pagar (*proposta*, a da retoma do menu).
PRAZO_DO_ESTAGIO_S: Final = 1.5


async def ler_as_abertas(
    deps: Dependencias, estado: Mapping[str, Any]
) -> tuple[EncomendaAberta, ...]:
    """O mesmo que a `ler_abertas`, a quem quer saber porque falhou: levanta."""
    lidas = await asyncio.to_thread(
        deps.encomendas_abertas.ler,
        tenant_id=str(estado["tenant_id"]),
        contact_id=str(estado["contact_id"]),
        turn_id=str(estado["turn_id"]),
    )
    # Um COM anterior ao filtro ignora-o e devolve tambem as concluidas: um estado sem rotulo
    # aqui e um que ja fechou.
    abertas = [e for e in lidas if e.estado in ROTULO_DO_ESTADO]
    return tuple(sorted(abertas, key=lambda e: (e.estado != POR_PAGAR, prazo_terminado(e))))


async def _ler_todas(deps: Dependencias, estado: Mapping[str, Any]) -> tuple[EncomendaAberta, ...]:
    """As ultimas do contacto, tambem as fechadas. Levanta."""
    return await asyncio.to_thread(
        deps.encomendas_abertas.ler,
        tenant_id=str(estado["tenant_id"]),
        contact_id=str(estado["contact_id"]),
        turn_id=str(estado["turn_id"]),
        com_concluidas=True,
    )


async def ultima_com_comprovativo(
    deps: Dependencias, estado: Mapping[str, Any]
) -> EncomendaAberta | None:
    """KAM-407: a encomenda paga mais recente do contacto, tambem ja entregue. `None` se nao se leu."""
    try:
        lidas = await _ler_todas(deps, estado)
    except Exception:  # noqa: BLE001 — sem a leitura, a conversa pede o numero do pedido
        return None
    return next((e for e in lidas if e.estado in ESTADOS_COM_COMPROVATIVO), None)


#: Os estados que ja fecharam, para a nota da passagem (KAM-509): a lista do cliente nao os mostra.
_ROTULO_DO_FECHADO: Final = {
    "expirada": "Expirado",
    "entregue": "Entregue",
    "reembolsada": "Reembolsado",
    "cancelada": "Cancelado",
}
#: Quantos pedidos a nota diz. *Proposta*.
PEDIDOS_NA_NOTA: Final = 3
#: Quanto a passagem espera por essa leitura, ao todo. *Proposta*.
PRAZO_DA_NOTA_S: Final = 2.0


async def pedidos_para_o_colega(deps: Dependencias, estado: Mapping[str, Any]) -> tuple[str, ...]:
    """O numero e o ponto de cada pedido por concluir, ou do ultimo se nao ha nenhum (KAM-509).

    Le-se no COM, e nao no estado da conversa, que nao sabe do que a loja fez entretanto. Uma falha
    nunca trava a passagem: a nota diz que nao se leu.
    """
    if deps.encomendas_abertas is None:
        return ()

    async def ler() -> tuple[tuple[EncomendaAberta, ...], tuple[EncomendaAberta, ...]]:
        # As por concluir primeiro: atras de vinte fechadas, uma pagina so com todas escondia-as.
        if abertas := await ler_as_abertas(deps, estado):
            return abertas, ()
        return (), await _ler_todas(deps, estado)

    try:
        por_concluir, lidas = await asyncio.wait_for(ler(), PRAZO_DA_NOTA_S)
    except Exception:  # noqa: BLE001 — com o COM em baixo ou lento, a conversa passa na mesma
        return ("O assistente não conseguiu ver os pedidos deste cliente. Veja-os no painel.",)
    linhas = [f"Pedido {e.numero_publico}: {rotulo_da_encomenda(e).lower()}." for e in por_concluir[:PEDIDOS_NA_NOTA]]
    if len(por_concluir) > PEDIDOS_NA_NOTA:
        linhas.append("Tem mais pedidos por concluir. Veja-os no painel.")
    if por_concluir:
        return tuple(linhas)
    fechada = next((e for e in lidas if e.estado in _ROTULO_DO_FECHADO), None)
    if fechada is None:
        return () if lidas else ("Ainda não tem pedidos nesta loja.",)
    return (f"Último pedido, {fechada.numero_publico}: {_ROTULO_DO_FECHADO[fechada.estado].lower()}.",)


def prazo_terminado(encomenda: EncomendaAberta) -> bool:
    """Por pagar, com o prazo da cobranca ja passado: ja nao ha pagamento a oferecer (KAM-471)."""
    return encomenda.estado == POR_PAGAR and encomenda.cobranca_vencida


def ainda_se_paga(encomenda: EncomendaAberta) -> bool:
    """Se ha dados de pagamento a dar: o que ja passou, o que a loja ainda nao aceitou e o que esta a confirmar, nao.

    Nem aquele de que a loja disse alguma coisa: quem recusou ou recebeu uma parte le-se no pedido, com o «não pague outra vez».
    """
    return (
        encomenda.estado == POR_PAGAR
        and not prazo_terminado(encomenda)
        and encomenda.aprovacao_ate is None
        and encomenda.entrega != ENTREGUE
        and (encomenda.pagamento is None or encomenda.pagamento.situacao not in (EM_VERIFICACAO, *A_TENTAR))
    )


async def acerto_do_estagio(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, str]:
    """O que muda no `stage` quando a encomenda por pagar ja nao o esta (KAM-508). `{}` se nada.

    Quem a paga, entrega ou expira e o COM, fora da conversa, e ninguem o diz ao *checkpoint*. So se
    pergunta nesse estagio, e **nunca levanta**: sem a leitura fica como estava, porque o texto de quem
    tem um pedido por pagar serve tambem a quem ja o pagou.
    """
    return {"stage": "done"} if await tem_por_pagar(deps, estado) is False else {}


async def tem_por_pagar(deps: Dependencias, estado: Mapping[str, Any]) -> bool | None:
    """Se ha uma encomenda por pagar, perguntado ao COM so no `awaiting_payment`. `None` e nao se saber."""
    if estado.get("stage") != "awaiting_payment" or deps.encomendas_abertas is None:
        return None
    try:
        lidas = await asyncio.wait_for(ler_as_abertas(deps, estado), PRAZO_DO_ESTAGIO_S)
    except Exception:  # noqa: BLE001 — o COM em baixo ou lento
        return None
    # A vencida conta: quem pagou no fim do prazo ainda tem de poder dizer «já paguei».
    # Com a entrega em curso e numerario (KAM-408), e paga-se a porta.
    return any(e.estado in ESTADOS_POR_PAGAR and e.entrega is None for e in lidas)


#: KAM-411, *proposta*.
ROTULO_DA_MUDANCA: Final = "Mudança por responder"


def rotulo_da_encomenda(encomenda: EncomendaAberta) -> str:
    """O estado de uma linha da lista, com a preparacao a frente quando ja comecou (KAM-406)."""
    if prazo_terminado(encomenda):
        return ROTULO_DO_PRAZO_TERMINADO
    if encomenda.correccao:  # KAM-411: e o que espera por ele, e so se pergunta dentro das 24 h
        return ROTULO_DA_MUDANCA
    if encomenda.aprovacao_ate is not None:
        return ROTULO_DA_APROVACAO
    if encomenda.por_confirmar and encomenda.estado not in ROTULO_DO_ESTADO:
        return ROTULO_POR_CONFIRMAR  # KAM-675: as fechadas so estao na lista por isto
    rotulo = ROTULO_DO_ESTADO[encomenda.estado]
    if encomenda.estado == POR_PAGAR and encomenda.pagamento is not None:
        rotulo = ROTULOS_POR_CONCLUIR.get(encomenda.pagamento.situacao, rotulo)
    if not ainda_prepara(encomenda.estado):
        return rotulo
    if encomenda.entrega in _ROTULO_DA_ENTREGA:  # KAM-408: saiu por pagar
        return f"{_ROTULO_DA_ENTREGA[encomenda.entrega]}, {rotulo[0].lower()}{rotulo[1:]}"
    if encomenda.preparacao is None:
        return rotulo
    passo = "Pronto" if encomenda.preparacao == PRONTA else "Em preparação"
    return f"{passo}, {rotulo[0].lower()}{rotulo[1:]}"


def frase_do_estado(estado_da_encomenda: str) -> str | None:
    """A frase aprovada do estado. A `criada` diz-se com a do registo."""
    if estado_da_encomenda == "criada":
        return MSG_PEDIDO_REGISTADO
    return FRASE_DO_ESTADO.get(estado_da_encomenda)


def tem_comprovativo(deps: Dependencias, estado_da_encomenda: str) -> bool:
    """Se a consulta de um pedido neste estado oferece o comprovativo da venda (KAM-407)."""
    return deps.comprovativo and estado_da_encomenda in ESTADOS_COM_COMPROVATIVO


def _agora(deps: Dependencias) -> datetime.datetime:
    return datetime.datetime.fromtimestamp(deps.relogio(), datetime.UTC)


async def _preparacao(
    deps: Dependencias, estado: Mapping[str, Any], encomenda: EncomendaAberta, *, pagou: bool = False
) -> tuple[dict[str, Any], tuple[Fact, ...]]:
    """O que a consulta diz da preparacao (KAM-406), da entrega (KAM-408) ou da mudanca (KAM-411), e os *facts* das linhas.

    A quem acabou de dizer que pagou nao se pergunta pela mudanca: aceita-la cancelava o que ele pagou.

    Vazio se nao comecou, se a encomenda ja nao se prepara nem saiu, ou se a leitura falhou: a consulta
    responde na mesma com o estado do pagamento.
    """
    nada: tuple[dict[str, Any], tuple[Fact, ...]] = {}, ()
    prepara = encomenda.preparacao is not None and ainda_prepara(encomenda.estado)
    if not (prepara or encomenda.correccao or encomenda.entrega is not None) or deps.encomenda_a_pagar is None:
        return nada
    try:
        lida = await asyncio.to_thread(
            deps.encomenda_a_pagar.ler,
            tenant_id=str(estado["tenant_id"]),
            order_id=encomenda.order_id,
            event_id=str(estado["turn_id"]),
        )
    except Exception:  # noqa: BLE001 — o COM em baixo, ou uma resposta fora da forma
        return nada
    if lida.contact_id.lower() != str(estado["contact_id"]).lower():
        return nada
    pergunta = "artigo_em_falta"
    if lida.correccao is not None and not pagou:
        # A mudanca primeiro: aceite, o pedido passa a ser outro.
        pergunta = "correccao_da_encomenda"
        frases, linhas, depois, ids = _da_correccao(lida.correccao)
    elif lida.saida is not None:
        pergunta = "recebeu" if lida.saida.por_confirmar else "nova_entrega"
        frases, linhas, depois, ids = _da_entrega(encomenda, lida.estado, lida.saida)
    elif lida.preparacao is None or not ainda_prepara(lida.estado):
        return nada
    else:
        frases, linhas, depois, ids = _da_loja(lida)
    numeros = iter(range(len(linhas)))
    lido_em = datetime.datetime.fromtimestamp(deps.relogio(), datetime.UTC).isoformat()
    facts = factos_das_linhas(linhas, lambda: f"{encomenda.order_id}:{next(numeros)}", lido_em)
    return {
        "frases": frases,
        "linhas": tuple(f.fact_id for f in facts),
        "depois": depois,
        "ids": ids,
        "pergunta": pergunta,
    }, facts


_Dito = tuple[tuple[str, ...], tuple[str, ...], str | None, tuple[str, ...]]


def _da_entrega(encomenda: EncomendaAberta, estado: str, lida: LeituraDaEntrega) -> _Dito:
    """`(frases, linhas, depois, ids)` da entrega (KAM-408).

    A encomenda paga ja diz «a caminho» pelo estado dela; a que saiu por pagar di-lo aqui.
    """
    textos = TEXTOS_DA_ENTREGA_FEITA
    por_pagar = estado in ("aguarda_pagamento", "pendente_confirmacao")
    frase = frase_da_entrega(lida.estado) if por_pagar else None
    if lida.estado == ENTREGUE:
        # A frase do estado e a da entrega (`_blocos_da_consulta`): «a espera do pagamento» era falso.
        frases = (textos["falta_confirmar"],) if estado == POR_PAGAR else ()
        if lida.por_confirmar:  # KAM-675
            return frases, (), textos["recebeu"], tuple(o.id for o in opcoes_do_recebeu(encomenda.numero_publico))
        return frases, (), None, ()
    if lida.estado == EM_TRANSITO:
        return (() if frase is None else (frase,)), (), None, ()
    frases = (frase_da_falha(lida.motivo),)
    if lida.escolha is not None:
        return (*frases, textos["por_entregar_outra_vez"]), (linha_do_dia(lida.escolha),), textos["para_mudar"], ()
    if not lida.opcoes:
        return frases, (), textos["fale_com_o_colega"], ()
    ids = tuple(o.id for o in opcoes_do_novo_dia(encomenda.numero_publico, lida.opcoes))
    return frases, (), textos["que_dia"], ids


def _da_correccao(correccao: Correccao) -> _Dito:
    """`(frases, linhas, depois, ids)` da mudanca que a loja propos (KAM-411)."""
    ids = tuple(o.id for o in opcoes_da_correccao(correccao))
    return (TEXTOS_DA_CORRECCAO["proposta"],), correccao.linhas, TEXTOS_DA_CORRECCAO["pergunta"], ids


def _da_loja(lida: Any) -> _Dito:
    """`(frases, linhas, depois, ids)` da preparacao (KAM-406)."""
    falta = lida.preparacao.falta
    if falta is not None and falta.pede_reembolso:
        frases, linhas, depois, ids = (TEXTOS_DA_PREPARACAO["reembolso_pedido"],), (), None, ()
    elif falta is not None:
        frases = (TEXTOS_DA_PREPARACAO["falta"],)
        linhas = falta.linhas
        depois = TEXTOS_DA_PREPARACAO["falta_escolher" if falta.saidas else "falta_em_curso"]
        ids = tuple(o.id for o in opcoes_da_falta(falta)) if falta.saidas else ()
    else:
        linhas = linhas_do_levantamento(lida.preparacao)
        frases = (
            frase_da_preparacao(
                lida.preparacao.estado, lida.preparacao.entrega_modo, com_ponto=bool(linhas)
            ),
        )
        pronta = lida.preparacao.estado == PRONTA
        depois = nota_do_numerario(lida.estado, lida.meio_pagamento) if pronta else None
        ids = ()
    return frases, linhas, depois, ids


def _facts(deps: Dependencias, encomendas: Sequence[EncomendaAberta]) -> tuple[Fact, ...]:
    """O numero e o total de cada uma, com o mesmo `fact_id`: e o que os liga."""
    lido_em = _agora(deps).isoformat()
    facts: list[Fact] = []
    for e in encomendas:
        facts.append(Fact(e.order_id, "order_number", e.numero_publico, lido_em))
        if e.total_minor is not None:
            facts.append(Fact(e.order_id, "total", e.total_minor, lido_em))
        if e.pagamento is not None and e.pagamento.recebido_minor > 0:
            # Dois valores da mesma encomenda: cada um com o seu `fact_id`, para nao se trocarem.
            facts.append(Fact(f"{e.order_id}#recebido", "total", e.pagamento.recebido_minor, lido_em))
            facts.append(Fact(f"{e.order_id}#falta", "total", e.pagamento.falta_minor, lido_em))
    return tuple(facts)


def _parte_recebida(encomenda: EncomendaAberta, *, pagou: bool, terminado: bool) -> dict[str, Any]:
    """KAM-510: o que a loja ja recebeu, diga o pagamento o que disser do resto.

    `rotulo_do_resto` e o do que falta: a quem ja disse que o pagou nao se diz que falta, mesmo que a
    loja nao tenha respondido, e com o prazo passado ja nao se paga, e fica so o recebido.
    """
    pagamento = encomenda.pagamento
    if pagamento is None or pagamento.recebido_minor <= 0:
        return {"com_parte": False}
    por_confirmar = pagou or pagamento.situacao in (EM_VERIFICACAO, SEM_RESPOSTA)
    resto = None if terminado else "Valor por confirmar" if por_confirmar else "Valor em falta"
    return {"com_parte": True, "rotulo_do_resto": resto}


async def uma(
    deps: Dependencias, estado: Mapping[str, Any], encomenda: EncomendaAberta, *, pagou: bool = False,
    so_o_comprovativo: bool = False,
) -> dict[str, Any]:
    """O detalhe de uma encomenda: o `compose` escreve-o de `draft.dados`.

    A quem acabou de dizer que pagou (`pagou`) nao se oferece pagar outra vez: a confirmacao de
    uma referencia Multicaixa pode ainda vir a caminho.
    """
    terminado = prazo_terminado(encomenda) and not pagou
    pagamento = None if terminado or pagou else encomenda.pagamento
    # A espera da loja nao ha como pagar: o texto diz que nao precisa de pagar outra vez.
    na_loja = pagamento is not None and pagamento.situacao == EM_VERIFICACAO
    # Entregue e por pagar: o dinheiro ja mudou de maos, e falta a loja confirma-lo (KAM-408).
    entregue = encomenda.entrega == ENTREGUE
    por_pagar = encomenda.estado == POR_PAGAR and not (pagou or terminado or na_loja or entregue)
    outro_meio = por_pagar and encomenda.entrega != EM_TRANSITO and await ha_outro_meio(deps, estado, encomenda.order_id)
    por_concluir = por_pagar and pagamento is not None and pagamento.por_tentar(_agora(deps))
    consulta = {
        "encomenda": encomenda.order_id,
        "numero": encomenda.numero_publico,
        "com_total": encomenda.total_minor is not None,
        "por_pagar": por_pagar,
        "entregue": entregue,
        "prazo_terminado": terminado,
        "muda_de_meio": outro_meio,
        # KAM-403. So com a flag: sem ela a leitura do COM nao traz o pagamento.
        "situacao": pagamento.situacao if pagamento is not None else None,
        **_parte_recebida(encomenda, pagou=pagou, terminado=terminado),
        "botoes": botoes(pagamento, encomenda.numero_publico, outro_meio=outro_meio)
        if por_concluir
        else (),
    }
    if tem_comprovativo(deps, encomenda.estado):
        consulta["comprovativo"] = True
    preparacao, da_loja = await _preparacao(deps, estado, encomenda, pagou=pagou)
    if so_o_comprovativo and preparacao.get("pergunta") == "recebeu":
        preparacao = {}  # pediu o comprovativo: uma mensagem leva uma so pergunta, e e essa
    ate = ler_ate(encomenda.aprovacao_ate)
    if ate is not None:
        # KAM-432: por aceitar nao ha preparacao, entrega nem mudanca. A linha diz-se no lugar delas.
        consulta["espera_pela_loja"] = True
        lido_em = _agora(deps).isoformat()
        linha = TEXTOS_DA_APROVACAO["ate"].format(ate=ate)
        da_loja = factos_das_linhas((linha,), lambda: f"{encomenda.order_id}:ate", lido_em)
        preparacao = {"linhas": tuple(f.fact_id for f in da_loja)}
    elif por_pagar and encomenda.entrega is None and not preparacao and (prazo := _ate_quando(deps, pagamento)) is not None:
        # KAM-674: quem pergunta pelo pedido por pagar le ate quando.
        da_loja = factos_das_linhas((prazo,), lambda: f"{encomenda.order_id}:prazo", _agora(deps).isoformat())
        preparacao = {"linhas": tuple(f.fact_id for f in da_loja)}
    if preparacao:
        consulta["preparacao"] = preparacao
    return {
        "facts": (*_facts(deps, (encomenda,)), *da_loja),
        "draft": {"dados": {"estado": encomenda.estado, "consulta": consulta}},
        # KAM-587. E deste que se fala a seguir.
        **(viu(deps, encomenda.numero_publico) if deps.estado_da_conversa else {}),
    }


def _ate_quando(deps: Dependencias, pagamento: PagamentoPorConcluir | None) -> str | None:
    """«Pode pagar até: …», com o prazo que o COM le da cobranca, ou `None` sem ele ou com ele passado."""
    if pagamento is None or datetime.datetime.fromisoformat(pagamento.tentar_ate.replace("Z", "+00:00")) <= _agora(deps):
        return None
    ate = ler_ate(pagamento.tentar_ate)
    return None if ate is None else TEXTOS_DA_CONSULTA["pode_pagar_ate"].format(ate=ate)


def lista(
    deps: Dependencias, encomendas: Sequence[EncomendaAberta], *, pagou: bool = False, repetida: bool = False
) -> dict[str, Any]:
    """A lista para escolher: ver o pedido, ou (`pagou`) dizer qual se pagou."""
    mostradas = tuple(encomendas[:MAXIMO_NA_LISTA])
    if pagou:
        texto = "um_de_cada_vez" if repetida else "qual_pagou"
    else:
        texto = "escolha_o_pedido" if len(mostradas) == len(encomendas) else "ha_mais_pedidos"
    consulta = {
        "texto": texto,
        "pergunta": "pedido_pago" if pagou else "pedidos",
        "linhas": tuple(
            {"fact_id": e.order_id, "estado": rotulo_da_encomenda(e)} for e in mostradas
        ),
    }
    return {"facts": _facts(deps, mostradas), "draft": {"dados": {"consulta": consulta}}}


def payment_resume(deps: Dependencias):
    """O toque em «Ver como pagar», «Tentar outra vez» ou «Pagar o que falta»: as instrucoes da cobranca que ja existe.

    Sai direito ao `send`, como as outras respostas fixas: nao ha texto de modelo, a referencia
    passa as duas camadas dentro do `texto_da_referencia`, e as instrucoes da conta manual levam
    um IBAN que o `guard_out` recusava. **Nao cria cobranca nenhuma**: volta a mostrar a que o
    PAY emitiu, com o valor e o prazo dela.
    """

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        delta = await _resposta(estado)
        if estado.get("pedido_por_escolher"):
            delta["pedido_por_escolher"] = None
        return delta

    async def _resposta(estado: dict[str, Any]) -> dict[str, Any]:
        por_escrito = (estado.get("escolha_do_turno") or {}).get("pagar")
        if por_escrito == "":
            return await como_se_paga(deps, estado)
        tocada = (PREFIXO_DE_RETOMAR, por_escrito) if por_escrito else _opcao_do_turno(estado)
        if tocada is None or tocada[0] in (PREFIXO_DA_FORMA, PREFIXO_DE_OUTRO_MEIO):
            return await _outro_meio(estado)
        if tocada[0] == PREFIXO_DA_FALTA:
            return await _falta(estado, tocada[1])
        if tocada[0] == PREFIXO_DA_CORRECCAO:
            return await _correccao(estado, tocada[1])
        if tocada[0] == PREFIXO_DO_NOVO_DIA:
            return await _novo_dia(estado, tocada[1])
        if tocada[0] == PREFIXO_DO_RECEBEU:
            return await _recebi(estado, tocada[1].rpartition(":")[2])
        if tocada[0] == PREFIXO_DE_DESISTIR:
            from .cancelar_encomenda import desistir  # le a lista deste ficheiro

            return await desistir(deps, estado, f"{tocada[0]}{tocada[1]}", lambda n: _fechada(estado, n))
        if tocada[0] == PREFIXO_DO_COMPROVATIVO:
            return await _comprovativo(estado, tocada[1])
        numero = tocada[1]
        abertas = await ler_abertas(deps, estado)
        if abertas is None:
            return _com_colega(TEXTOS_DA_CONSULTA["pagamento_indisponivel"])
        encomenda = next((e for e in abertas if e.numero_publico == numero), None)
        if encomenda is None:
            return await _fechada(estado, numero)
        if encomenda.aprovacao_ate is not None:  # KAM-432: um botao antigo, ou o ecra de outro pedido
            return _com_colega(TEXTOS_DA_APROVACAO["a_espera"])
        if encomenda.estado != POR_PAGAR:
            return _com_colega(frase_do_estado(encomenda.estado) or "")
        resposta = await _instrucoes(estado, encomenda)
        return await _com_saidas(estado, encomenda, resposta, abertas) if por_escrito else resposta

    async def _com_saidas(
        estado: dict[str, Any], encomenda: EncomendaAberta, resposta: dict[str, Any], abertas: Sequence[EncomendaAberta]
    ) -> dict[str, Any]:
        """KAM-681. Quem escreveu nao viu o pedido: as saidas dele vao com os dados, e diz-se se ha outro por pagar."""
        rascunho = resposta["draft"]
        falhou = rascunho["texto"] == TEXTOS_DA_CONSULTA["pagamento_indisponivel"]
        antes = (f"{PREFIXO_DE_RETOMAR}{encomenda.numero_publico}",) if falhou else tuple(b for b in rascunho["botoes"] if b != BOTAO_HUMANO)
        outro = encomenda.entrega != EM_TRANSITO and await ha_outro_meio(deps, estado, encomenda.order_id)
        rascunho["botoes"] = (*antes, *((f"{PREFIXO_DA_FORMA}{encomenda.numero_publico}",) if outro else ()), BOTAO_HUMANO)
        if any(ainda_se_paga(e) for e in abertas if e.order_id != encomenda.order_id):
            rascunho["texto"] += f"\n\n{TEXTOS_DA_ENTRADA['outros_por_pagar']}"
        return resposta

    async def _outro_meio(estado: dict[str, Any]) -> dict[str, Any]:
        """KAM-400: um `forma:` (ou o `outro:` do KAM-403) de um pedido, ou o `meio:` do carrinho que o criou."""
        if not deps.meios:  # desligada depois de o botao sair
            return _com_colega(TEXTOS_DOS_MEIOS["ja_nao_muda"])
        botao = _botao_do_turno(estado)
        criada = encomenda_do_toque(deps, estado)
        if criada is not None:
            return await mudar_de_meio(deps, estado, criada, botao.split(":")[1])
        escolhido = meio_e_referencia(PREFIXO_DA_FORMA, botao)
        meio, numero = escolhido or (None, botao.rpartition(":")[2])
        abertas = await ler_abertas(deps, estado)
        if abertas is None:
            return _com_colega(TEXTOS_DOS_MEIOS["por_mudar"])
        encomenda = next((e for e in abertas if e.numero_publico == numero), None)
        if encomenda is None:
            return await _fechada(estado, numero)
        return await mudar_de_meio(deps, estado, encomenda.order_id, meio)

    async def _falta(estado: dict[str, Any], valor: str) -> dict[str, Any]:
        """KAM-406: o que o cliente escolheu num artigo em falta. Repetir o toque nao muda nada."""
        saida, falta_id = saida_do_toque(valor)
        try:
            motivo, numero = await asyncio.to_thread(
                deps.encomenda_a_pagar.escolher_saida,
                tenant_id=str(estado["tenant_id"]),
                contact_id=str(estado["contact_id"]),
                falta_id=falta_id,
                saida=saida,
                turn_id=str(estado["turn_id"]),
            )
        except Exception:  # noqa: BLE001 — o COM em baixo ou a flag desligada, ou a porta por ligar
            return _com_colega(TEXTOS_DA_PREPARACAO["por_registar"])
        if motivo is None:
            feito = "segue_sem_ele" if saida == "seguir_sem_ele" else "reembolso_pedido"
            return _com_colega(texto_da_escolha(TEXTOS_DA_PREPARACAO[feito], falta_id, numero))
        # Uma falta de outra pessoa responde como uma que ja nao se oferece.
        recusa = "ja_resolvida" if motivo == "falta_ja_resolvida" else "saida_indisponivel"
        return _com_colega(texto_da_escolha(TEXTOS_DA_PREPARACAO[recusa], falta_id, numero))

    async def _correccao(estado: dict[str, Any], valor: str) -> dict[str, Any]:
        """KAM-411: a resposta a mudanca que a loja propos. Repetir o toque responde o mesmo."""
        aceite, correccao_id = correccao_do_toque(valor)
        try:
            resposta = await asyncio.to_thread(
                deps.encomenda_a_pagar.responder_correccao,
                tenant_id=str(estado["tenant_id"]),
                contact_id=str(estado["contact_id"]),
                correccao_id=correccao_id,
                aceite=aceite,
                turn_id=str(estado["turn_id"]),
            )
            if resposta is None:
                return _com_colega(TEXTOS_DA_CORRECCAO["ja_nao_vale"])
            dito = _com_colega(texto_da_resposta(resposta, _agora(deps).isoformat()))
            if resposta.motivo is None and not resposta.aceite:
                # Recusou, e o pedido de antes continua por pagar.
                dito["draft"]["botoes"] = (f"{PREFIXO_DE_RETOMAR}{resposta.numero_publico}", BOTAO_HUMANO)
            return dito
        except Exception:  # noqa: BLE001 — o COM em baixo ou a flag desligada, ou a porta por ligar
            return _com_colega(TEXTOS_DA_CORRECCAO["por_registar"])

    async def _comprovativo(estado: dict[str, Any], numero: str) -> dict[str, Any]:
        """KAM-407: o comprovativo outra vez, de um pedido aberto ou ja fechado deste contacto.

        Procura-se pelo `get_order_status`, que so ve os pedidos do proprio contacto: o de outra
        pessoa da a mesma frase que um que nao existe.
        """
        indisponivel = TEXTOS_DA_CONSULTA["comprovativo_indisponivel"]
        lido = await _com_retry(
            lambda: _invocar(deps, estado, "get_order_status", {"order_id": numero})
        )
        if not lido.ok:
            inexistente = _aviso_do_erro(lido) in (NOT_FOUND, VALIDATION_ERROR)
            return _com_colega(FRASE_DO_AVISO[PEDIDO_NAO_ENCONTRADO] if inexistente else indisponivel)
        try:
            leitura = await asyncio.to_thread(
                deps.encomenda_a_pagar.ler,
                tenant_id=str(estado["tenant_id"]),
                order_id=str(lido.data["order_id"]),
                event_id=str(estado["turn_id"]),
            )
        except Exception:  # noqa: BLE001 — o COM em baixo, ou a porta por ligar
            return _com_colega(indisponivel)
        if leitura.contact_id.lower() != str(estado["contact_id"]).lower():
            return _com_colega(FRASE_DO_AVISO[PEDIDO_NAO_ENCONTRADO])
        if leitura.estado not in ESTADOS_COM_COMPROVATIVO:  # reembolsou-se depois de o botao sair
            return _com_colega(frase_do_estado(leitura.estado) or indisponivel)
        if leitura.comprovativo is None:
            return _com_colega(indisponivel)
        return _resposta_estatica(leitura.comprovativo)

    async def _novo_dia(estado: dict[str, Any], valor: str) -> dict[str, Any]:
        """KAM-408: o dia que o cliente escolheu. Repetir o toque nao muda nada, e so vale o primeiro."""
        numero, dia, periodo = novo_dia_do_toque(valor)
        abertas = await ler_abertas(deps, estado)
        if abertas is None:
            return _com_colega(TEXTOS_DA_PREPARACAO["por_registar"])
        encomenda = next((e for e in abertas if e.numero_publico == numero), None)
        if encomenda is None:
            return await _fechada(estado, numero)
        try:
            resposta = await asyncio.to_thread(
                deps.encomenda_a_pagar.escolher_dia,
                tenant_id=str(estado["tenant_id"]),
                contact_id=str(estado["contact_id"]),
                order_id=encomenda.order_id,
                dia=dia,
                periodo=periodo,
                turn_id=str(estado["turn_id"]),
            )
            return _com_colega(texto_do_novo_dia(resposta, _agora(deps).isoformat()))
        except Exception:  # noqa: BLE001 — o COM em baixo ou a flag desligada, ou a porta por ligar
            return _com_colega(TEXTOS_DA_PREPARACAO["por_registar"])

    async def _recebi(estado: dict[str, Any], numero: str) -> dict[str, Any]:
        """KAM-675: o «Sim, recebi». O «Não recebi» regista-o o `handoff_prepare`, que passa a conversa."""
        feito = await registar_se_recebeu(deps, estado, numero, True)
        if not isinstance(feito, bool):
            return _com_colega(TEXTOS_DA_PREPARACAO["por_registar"])
        return _com_colega(texto_do_recebi(numero, feito, _agora(deps).isoformat()))

    async def _fechada(estado: dict[str, Any], numero: str) -> dict[str, Any]:
        """Um botao antigo de um pedido que ja fechou, ou o numero de outra pessoa."""
        lido = await _com_retry(
            lambda: _invocar(deps, estado, "get_order_status", {"order_id": numero})
        )
        if lido.ok:
            frase = frase_do_estado(str(lido.data.get("estado") or ""))
        elif _aviso_do_erro(lido) in (NOT_FOUND, VALIDATION_ERROR):
            frase = FRASE_DO_AVISO[PEDIDO_NAO_ENCONTRADO]
        else:
            frase = None
        resposta = _com_colega(frase or TEXTOS_DA_CONSULTA["pagamento_indisponivel"])
        if deps.revisao and deps.encomendas_expiradas is not None and lido.ok and lido.data.get("estado") == EXPIRADA:
            # KAM-398: o pagamento ja nao se retoma, mas o pedido refaz-se.
            resposta["draft"]["botoes"] = (f"{PREFIXO_DE_REFAZER}{numero}", BOTAO_HUMANO)
        return resposta

    async def _instrucoes(estado: dict[str, Any], encomenda: EncomendaAberta) -> dict[str, Any]:
        # O `eventos` importa os grafos: o *import* fica no corpo.
        from ...eventos.handlers import (
            ESTADO_A_PAGAR,
            _ainda_paga,
            botao_de_paguei,
            texto_da_referencia,
            texto_das_instrucoes,
        )

        indisponivel = TEXTOS_DA_CONSULTA["pagamento_indisponivel"]
        if deps.encomenda_a_pagar is None:
            return _com_colega(indisponivel)
        try:
            leitura = await asyncio.to_thread(
                deps.encomenda_a_pagar.ler,
                tenant_id=str(estado["tenant_id"]),
                order_id=encomenda.order_id,
                event_id=str(estado["turn_id"]),
            )
            if leitura.contact_id.lower() != str(estado["contact_id"]).lower():
                return _com_colega(FRASE_DO_AVISO[PEDIDO_NAO_ENCONTRADO])
            if leitura.estado != ESTADO_A_PAGAR:  # pagou-se entre as duas leituras
                return _com_colega(frase_do_estado(leitura.estado) or indisponivel)
            if leitura.pagamento is not None and leitura.pagamento.situacao == EM_VERIFICACAO:
                return _com_colega(TEXTOS_EM_CURSO[EM_VERIFICACAO])
            if leitura.cobranca is None:
                return _com_colega(indisponivel)
            if not leitura.cobranca_do_meio:  # KAM-400: a do meio novo ainda vem a caminho
                return _com_colega(indisponivel)
            if not _ainda_paga(leitura.cobranca, leitura.lido_em):
                return _com_colega(TEXTOS_DA_CONSULTA["prazo_passou"])
            if leitura.cobranca.manual:
                texto = texto_das_instrucoes(
                    leitura.cobranca, leitura.numero_publico, leitura.meio_pagamento
                )
            else:
                texto, _ = texto_da_referencia(leitura.cobranca, leitura.lido_em)
        except Exception:  # noqa: BLE001 — o COM em baixo, ou uma cobranca que nao se escreve
            return _com_colega(indisponivel)
        resposta = _resposta_estatica(texto)
        if deps.comprovativo_de_transferencia:
            resposta["draft"]["botoes"] = botao_de_paguei(leitura.cobranca)
        return resposta

    return no


async def registar_se_recebeu(
    deps: Dependencias, estado: Mapping[str, Any], numero: str, recebeu: bool
) -> bool | str | None:
    """Grava no COM o que o cliente respondeu (KAM-675). `None` se nao ficou registado.

    `False`: a loja ja nao da o pedido por entregue. `NOT_FOUND`: o pedido nao e deste cliente. O numero volta do
    canal, e por isso procura-se entre os pedidos do proprio contacto; o COM confere-o outra vez.
    """
    try:
        lido = await _com_retry(lambda: _invocar(deps, estado, "get_order_status", {"order_id": numero}))
        if not lido.ok:
            return NOT_FOUND if lido.error is not None and lido.error.codigo == NOT_FOUND else None
        return await asyncio.to_thread(
            deps.encomenda_a_pagar.responder_se_recebeu,
            tenant_id=str(estado["tenant_id"]),
            contact_id=str(estado["contact_id"]),
            order_id=str(lido.data["order_id"]),
            recebeu=recebeu,
            turn_id=str(estado["turn_id"]),
        )
    except Exception:  # noqa: BLE001 — o COM em baixo ou a flag desligada, ou a porta por ligar
        return None


async def por_confirmar(deps: Dependencias, estado: Mapping[str, Any]) -> tuple[EncomendaAberta, ...]:
    """KAM-675: as que a loja deu por entregues e o cliente ainda nao disse que recebeu, da mais recente para a mais antiga.

    As fechadas nao estao entre as que se consultam, e quem escreve «não recebi» no dia seguinte ouvia que nao tinha
    pedidos. Vazio com a pergunta do COM desligada.
    """
    if deps.encomendas_abertas is None:
        return ()
    try:
        return tuple(e for e in await _ler_todas(deps, estado) if e.por_confirmar)
    except Exception:  # noqa: BLE001 — sem a leitura, segue a consulta de sempre
        return ()


def _com_colega(texto: str) -> dict[str, Any]:
    resposta = _resposta_estatica(texto)
    resposta["draft"]["botoes"] = (BOTAO_HUMANO,)
    return resposta


__all__ = [
    "MAXIMO_NA_LISTA",
    "POR_PAGAR",
    "frase_da_entrega",
    "frase_do_estado",
    "ainda_se_paga",
    "ler_abertas",
    "acerto_do_estagio",
    "tem_por_pagar",
    "ler_as_abertas",
    "lista",
    "payment_resume",
    "por_confirmar",
    "prazo_terminado",
    "registar_se_recebeu",
    "rotulo_da_encomenda",
    "tem_comprovativo",
    "toque_da_encomenda",
    "ultima_com_comprovativo",
    "uma",
]
