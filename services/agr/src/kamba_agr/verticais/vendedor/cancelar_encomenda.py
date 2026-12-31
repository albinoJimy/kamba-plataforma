"""Cancelar uma encomenda registada: escolher qual, confirmar, e dizer o que aconteceu (KAM-399).

O «cancelar» escrito ou tocado le as encomendas (`cancelamento.py`). Se o COM diz que alguma se
cancela, sai a pergunta daqui:

    uma                 «Sim, cancelar» e «Manter pedido», com a referencia e o total
    varias              uma lista, e a escolhida volta a essa pergunta
    havia um carrinho   diz-se que se esvaziou, e so um toque abre a pergunta: quem tocou no
                        «Cancelar» do resumo nao falava de uma encomenda antiga

**So o «Sim, cancelar» cancela**, tocado ou escrito por outras palavras em resposta a essa
pergunta. O modelo nao entra: nenhum destes ids lhe chega (`escolhas.SO_POR_TOQUE`), e «cancelar»
escrito outra vez volta a perguntar.

Sem o `cancelamento` do COM (a `COM_CANCELAMENTO` desligada) nada disto sai, e ficam os textos do
KAM-460.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Mapping, Sequence
from typing import Any, Final

from ...encomendas_abertas import EncomendaAberta
from ...escolhas import Opcao, frase_limpa, traduzir
from ...saida import PREFIXO_DE_DESISTIR, PREFIXO_DE_MANTER_ENCOMENDA, PREFIXO_DO_SIM, titulo_do_botao
from ...tls.saida_da_encomenda import EM_TRANSITO, ENTREGUE
from ...validador.normalizacao import kz_display
from .apoio import (
    REPETICOES_DE_UPSTREAM,
    Dependencias,
    _mensagens_deste_turno,
    _resposta_estatica,
    _ultima_resposta,
)
from .encomendas import _com_colega, ler_abertas, rotulo_da_encomenda
from .perguntas import PERGUNTAS
from .textos import BOTAO_HUMANO, TEXTOS_DO_CANCELAMENTO
from .textos import TEXTOS_DE_CANCELAR_A_ENCOMENDA as TEXTOS

#: Quem a cancela, na leitura do COM: o cliente sozinho, ou a loja a pedido dele.
CLIENTE, LOJA, JA_PEDIDO = ("cliente", "loja", "pedido")

#: O estado de uma paga que ja se cancelou, e que a leitura das abertas ainda traz.
EM_REEMBOLSO: Final = "reembolso_pendente"

#: Quantas cabem na lista, com o colega. As outras, pela referencia escrita.
MAXIMO_NA_LISTA: Final = 9

#: O fim das duas perguntas de confirmacao, e a encomenda de que falam. Um ensaio confronta-o com
#: os textos.
_CONFIRMACAO: Final = re.compile(
    r"Quer (?:cancelar|pedir à loja que cancele) o pedido ([0-9A-Z]{8})\?$"
)

#: As respostas escritas, ja sem acentos nem pontuacao, e **inteiras**. «cancelar» sozinho nao
#: confirma: quem o escreve duas vezes pode ainda nao ter lido a pergunta.
_SIM: Final = re.compile(
    # «sim, quero o pedido» e «confirmo a encomenda» querem o contrario: o pedido so se nomeia
    # depois de «cancelar».
    r"(?:(?:sim|claro|confirmo)(?: (?:sim|claro|quero|confirmo|isso|mesmo))*(?: (?:pode|podem|quero))?"
    r"|pode|podem)(?: (?:cancelar|cancela|cancele|cancelem)(?: mesmo)?(?: (?:o|a|pedido|encomenda))*)"
    r"|(?:sim|claro|confirmo)(?: (?:sim|claro|quero|confirmo|isso|mesmo|pode|podem))*"
    r"|quero(?: sim| mesmo)*|pode ser|(?:pode|podem) pedir"
)
_NAO: Final = re.compile(
    # «nao quero o pedido» nao esta aqui: quem o diz quer cancelar.
    r"nao(?: quero)?|nao(?: quero)? (?:cancelar|cancele|cancelem|cancela)(?: (?:o|a|pedido|encomenda))*"
    r"|(?:nao |quero )?(?:manter|mantem|mantenha|mantenham|fica|deixa estar|deixe estar)"
    r"(?: (?:o|a|como|esta|pedido|encomenda))*"
)
_CORTESIA: Final = re.compile(
    r"(?: |^)(?:por favor|pfv?|se faz favor|(?:muito )?obrigad[oa]|ola|bom dia|boa tarde|boa noite)(?= |$)"
)


#: O fim das respostas que deixam escolher o que cancelar.
_ESCOLHER: Final = tuple(
    TEXTOS[chave].rpartition("}")[2] for chave in ("qual_cancelar", "qual_tambem", "continua_outro")
)


def pedido_da_pergunta(texto: str) -> str | None:
    """A encomenda da pergunta de confirmacao com que o `texto` acaba, ou `None`."""
    achado = _CONFIRMACAO.search(texto.rstrip())
    return achado[1] if achado else None


def _ditas(estado: Mapping[str, Any]) -> list[str]:
    """As mensagens do turno sem as cortesias, ou nenhuma se o cliente pergunta alguma coisa."""
    textos = _mensagens_deste_turno(estado)
    if any("?" in t for t in textos):
        return []
    return [d for t in textos if (d := " ".join(_CORTESIA.sub("", frase_limpa(t)).split()))]


def resposta_escrita(estado: Mapping[str, Any]) -> str | None:
    """O id do botao que a mensagem escolhe, em resposta a pergunta que **acabou de sair**, ou `None`."""
    perguntado = pedido_da_pergunta(_ultima_resposta(estado))
    if perguntado is None:
        return None
    ditas = _ditas(estado)
    # «sim» e «afinal nao» no mesmo lote nao decidem nada: a pergunta volta a sair.
    for forma, prefixo in ((_NAO, PREFIXO_DE_MANTER_ENCOMENDA), (_SIM, PREFIXO_DO_SIM)):
        if ditas and all(forma.fullmatch(d) for d in ditas):
            return f"{prefixo}{perguntado}"
    return None


async def resposta_confirmada(deps: Dependencias, estado: Mapping[str, Any]) -> str | None:
    """A `resposta_escrita`, se a pergunta ainda e a ultima mensagem que o cliente recebeu.

    O *checkpoint* so sabe dos turnos. Entre a pergunta e o «sim» pode ter chegado um aviso de evento
    ou a mensagem de um colega, e o «sim» e a esse. Nesse caso, ou sem se conseguir ler, o «sim» volta
    a abrir a pergunta, e o «não» segue como outra mensagem qualquer.
    """
    escrito = resposta_escrita(estado)
    if escrito is None:
        return None
    try:
        botoes = await asyncio.to_thread(deps.ultima_resposta, dict(estado))
    except Exception:  # noqa: BLE001 — sem saber, pergunta-se outra vez; manter nao muda nada
        botoes = (escrito,) if escrito.startswith(PREFIXO_DE_MANTER_ENCOMENDA) else ()
    numero = escrito.rpartition(":")[2]
    if f"{PREFIXO_DO_SIM}{numero}" in botoes or escrito in botoes:
        return escrito
    return f"{PREFIXO_DE_DESISTIR}{numero}" if escrito.startswith(PREFIXO_DO_SIM) else None


def larga_a_lista(estado: Mapping[str, Any]) -> bool:
    """«não quero», «deixa estar» a «Qual quer cancelar?»: fica tudo como esta."""
    if not _ultima_resposta(estado).rstrip().endswith(_ESCOLHER):
        return False
    ditas = _ditas(estado)
    return bool(ditas) and all(_NAO.fullmatch(d) for d in ditas)


def recusa_da_entrega(encomenda: EncomendaAberta) -> str | None:
    """O texto de uma que saiu ou se entregou, mesmo por pagar (KAM-408), ou `None`."""
    if encomenda.entrega == ENTREGUE:
        return "recusa_entregue"
    saiu = encomenda.entrega == EM_TRANSITO or encomenda.estado == "em_entrega"
    return "recusa_em_entrega" if saiu else None


def resumo(encomenda: EncomendaAberta) -> dict[str, Any]:
    """O que a pergunta precisa de uma encomenda, em valores simples: vai no *checkpoint*."""
    return {
        "numero": encomenda.numero_publico,
        "total_minor": encomenda.total_minor,
        "quem": encomenda.cancelamento,
        "estado": rotulo_da_encomenda(encomenda),
        "por_aceitar": encomenda.aprovacao_ate is not None,
    }


def pergunta_ao_cancelar(pedido: Mapping[str, Any]) -> dict[str, Any] | None:
    """`{texto, botoes, lista}` do que se leu ao «cancelar», ou `None` se nenhuma se cancela por aqui."""
    lidas: Sequence[Mapping[str, Any]] = tuple(pedido.get("por_cancelar") or ())
    cancelaveis = [e for e in lidas if e["quem"] in (CLIENTE, LOJA)]
    largou = bool(pedido.get("carrinho"))
    if not cancelaveis and pedido.get("ja_saiu"):
        texto = TEXTOS[pedido["ja_saiu"]].format(pedido=pedido["pedidos"][0])
        return _pergunta(_com_o_carrinho(largou, texto), (BOTAO_HUMANO,))
    if not cancelaveis:
        ja = next((e for e in lidas if e["quem"] == JA_PEDIDO), None)
        # Com outra que nao se cancela por aqui, vale o texto que as diz a todas.
        if ja is None or len(pedido.get("pedidos") or ()) > 1:
            return None
        return _pergunta(_com_o_carrinho(largou, TEXTOS["ja_pedido"].format(pedido=ja["numero"])), (BOTAO_HUMANO,))
    if len(cancelaveis) > 1:
        texto = TEXTOS["qual_tambem" if largou else "qual_cancelar"]
        opcoes = tuple(
            Opcao(f"{PREFIXO_DE_DESISTIR}{e['numero']}", f"Pedido {e['numero']}", _detalhe(e))
            for e in cancelaveis[:MAXIMO_NA_LISTA]
        )
        colega = (Opcao(BOTAO_HUMANO, titulo_do_botao(BOTAO_HUMANO)),)
        _, lista = traduzir(PERGUNTAS["qual_cancelar"], opcoes, colega)
        return {"texto": texto, "botoes": (), "lista": lista}
    uma = cancelaveis[0]
    if largou:
        texto = TEXTOS["continua_outro"].format(pedido=uma["numero"])
        return _pergunta(texto, (f"{PREFIXO_DE_DESISTIR}{uma['numero']}",))
    return confirmar(uma)


def confirmar(encomenda: Mapping[str, Any]) -> dict[str, Any]:
    """A pergunta com a referencia e o total. Sem o total em kwanzas do COM, sem ele."""
    total = encomenda["total_minor"]
    chave = "confirmar_paga" if encomenda["quem"] == LOJA else "confirmar"
    if chave == "confirmar" and encomenda.get("por_aceitar"):  # um turno guardado antes do KAM-586 nao a traz
        chave = "confirmar_por_aceitar"
    texto = TEXTOS[chave].format(
        pedido=encomenda["numero"], valor="" if total is None else f", no valor de {kz_display(total)},"
    )
    numero = encomenda["numero"]
    return _pergunta(texto, (f"{PREFIXO_DO_SIM}{numero}", f"{PREFIXO_DE_MANTER_ENCOMENDA}{numero}"))


def _pergunta(texto: str, ids: tuple[str, ...]) -> dict[str, Any]:
    return {"texto": texto, "botoes": ids, "lista": ()}


def _com_o_carrinho(largou: bool, texto: str) -> str:
    return f"{TEXTOS_DO_CANCELAMENTO['carrinho_largado']} {texto}" if largou else texto


def _detalhe(encomenda: Mapping[str, Any]) -> str:
    total = encomenda["total_minor"]
    return encomenda["estado"] if total is None else f"{encomenda['estado']}, {kz_display(total)}"


def numero_do_toque(botao: str) -> str | None:
    """A encomenda de um dos tres ids, ou `None` se nao e nenhum deles."""
    return botao.rpartition(":")[2] if botao.startswith(PREFIXO_DE_DESISTIR) else None


async def desistir(deps: Dependencias, estado: Mapping[str, Any], botao: str, fechada: Any) -> dict[str, Any]:
    """O toque num dos tres ids. `fechada` diz o estado de uma que ja nao esta por concluir."""
    numero = numero_do_toque(botao) or ""
    encomenda, leu = await _a_encomenda(deps, estado, numero)
    if botao.startswith(PREFIXO_DE_MANTER_ENCOMENDA):
        if not leu:
            return _com_colega(TEXTOS["mantida_por_ler"].format(pedido=numero))
        if encomenda is None or encomenda.estado == EM_REEMBOLSO:
            return await fechada(numero)  # ja se cancelou: dizer «não cancelei nada» era falso
        if encomenda.cancelamento == JA_PEDIDO:
            return _com_colega(TEXTOS["ja_pedido"].format(pedido=numero))
        return {**_resposta_estatica(TEXTOS["mantida"].format(pedido=numero)), "cancelamento_pedido": None}
    if not leu:
        return _por_confirmar(estado, deps, numero, botao)
    if encomenda is None:
        return await fechada(numero)
    if botao.startswith(PREFIXO_DO_SIM):
        return await _cancelar(deps, estado, encomenda, botao)
    if encomenda.cancelamento in (CLIENTE, LOJA):
        pergunta = confirmar(resumo(encomenda))
        resposta = _resposta_estatica(pergunta["texto"])
        resposta["draft"]["botoes"] = pergunta["botoes"]
        return {**resposta, **_quis_cancelar(estado, deps, numero)}
    chave = "ja_pedido" if encomenda.cancelamento == JA_PEDIDO else "recusa_outra"
    return {**_com_colega(TEXTOS[chave].format(pedido=numero)), **_quis_cancelar(estado, deps, numero)}


async def _cancelar(
    deps: Dependencias, estado: Mapping[str, Any], encomenda: EncomendaAberta, botao: str
) -> dict[str, Any]:
    numero = encomenda.numero_publico
    for _ in range(1 + REPETICOES_DE_UPSTREAM):
        try:
            feito = await asyncio.to_thread(
                deps.cancelamentos.cancelar,
                tenant_id=str(estado["tenant_id"]),
                contact_id=str(estado["contact_id"]),
                order_id=encomenda.order_id,
                turn_id=str(estado["turn_id"]),
            )
            break
        except Exception:  # noqa: BLE001 — repetir nao cancela duas vezes; e sem resposta diz-se isso
            continue
    else:
        return _por_confirmar(estado, deps, numero, botao)
    if feito.desfecho == "cancelada":
        # O colega que receba a conversa ja nao tem de a cancelar.
        return {**_resposta_estatica(TEXTOS["cancelada"].format(pedido=numero)), "cancelamento_pedido": None, **await _acabou(deps, estado)}
    if feito.desfecho == "reembolso":
        return {**_com_colega(TEXTOS["reembolso"].format(pedido=numero)), "cancelamento_pedido": None, **await _acabou(deps, estado)}
    if feito.desfecho == "pedido":
        return {**_com_colega(TEXTOS["pedido"].format(pedido=numero)), **_quis_cancelar(estado, deps, numero)}
    texto = TEXTOS[f"recusa_{feito.desfecho}"].format(pedido=numero)
    return {**_com_colega(texto), **_quis_cancelar(estado, deps, numero)}


async def _acabou(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, str]:
    """KAM-597. Cancelado o pedido, a conversa so continua a espera se houver outro por pagar."""
    from .encomendas import acerto_do_estagio  # o `encomendas.py` importa este ficheiro

    return await acerto_do_estagio(deps, estado)


async def _a_encomenda(
    deps: Dependencias, estado: Mapping[str, Any], numero: str
) -> tuple[EncomendaAberta | None, bool]:
    """A encomenda deste contacto, e se se conseguiu ler."""
    for _ in range(1 + REPETICOES_DE_UPSTREAM):
        abertas = await ler_abertas(deps, estado)
        if abertas is not None:
            return next((e for e in abertas if e.numero_publico == numero), None), True
    return None, False


def _por_confirmar(
    estado: Mapping[str, Any], deps: Dependencias, numero: str, botao: str
) -> dict[str, Any]:
    """Sem resposta do COM **nao se diz que cancelou**: o mesmo botao outra vez, e o colega."""
    sim = botao.startswith(PREFIXO_DO_SIM)
    texto = TEXTOS["cancelar_por_confirmar" if sim else "cancelar_por_ler"].format(pedido=numero)
    resposta = _resposta_estatica(texto)
    resposta["draft"]["botoes"] = (botao, BOTAO_HUMANO)
    return {**resposta, **_quis_cancelar(estado, deps, numero)}


def _quis_cancelar(estado: Mapping[str, Any], deps: Dependencias, numero: str) -> dict[str, Any]:
    """O que o colega le no resumo da passagem: esta encomenda, e nao todas as que se leram."""
    return {
        "cancelamento_pedido": {
            "pedidos": (numero,),
            "quer": True,
            "em": deps.relogio(),
            "turn_id": estado["turn_id"],
        }
    }


__all__ = [
    "MAXIMO_NA_LISTA",
    "confirmar",
    "desistir",
    "larga_a_lista",
    "numero_do_toque",
    "pedido_da_pergunta",
    "pergunta_ao_cancelar",
    "recusa_da_entrega",
    "resposta_confirmada",
    "resposta_escrita",
    "resumo",
]
