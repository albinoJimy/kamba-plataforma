"""Etapa **entrega**: levantar ou receber, a zona, e a morada (KAM-395), atras de flag.

```text
sem modalidade   -> «Como quer receber?»       modo:levantamento | modo:entrega
entrega sem zona -> a lista, com os precos     zona:{id} | zona:mais | zona:outra | escrito
zona com bairros -> a lista, ou por escrito    bairro:{resumo} | bairro:outro | escrito
sem referencia   -> rua e ponto de referencia  escrito | a localizacao do WhatsApp
```

O que o cliente escolheu vive em `cart["entrega"]`, e quem diz o que a loja oferece e o COM, em
cada proposta. Mudar os artigos nao mexe na escolha; mudar de zona comeca outra morada.

**A morada escrita nunca chega a um modelo, nem ao *checkpoint*.** O `turno.py` tira da janela o que
o `separar_a_morada` diz que o pode ser, antes de o grafo gravar a entrada: fica `[MORADA]`, e o
texto vai no `MORADAS_POR_GUARDAR`. O `ler_a_resposta`, no `guard_in`, entrega-o ao COM, que o cifra.
O destino escrito («Viana») tem o mesmo tratamento. Se afinal era outra conversa, o texto volta a
janela. Do `guard_in` em diante o turno so sabe que houve resposta (`feito_em`), e o `cart_build`
mostra o passo seguinte.

shortcut: o que um audio disser entra pela transcricao, e nao passa pelo `separar_a_morada`; revê-se
quando se ligar a transcricao de voz, com a do `identificacao.py`.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any, Final

from ...dados_do_cliente import MARCA_DOS_DADOS
from ...guardas import regras
from ...guardas.entrada import mascara_na_janela, textos_na_janela
from ...moradas_de_entrega import MARCA_DA_MORADA, MAXIMO_DO_BAIRRO, MORADAS_POR_GUARDAR, MoradaPorGuardar
from ...saida import (
    BAIRRO_OUTRO,
    MODO_DE_ENTREGA,
    MODO_DE_LEVANTAMENTO,
    MODO_POR_MUDAR,
    PREFIXO_DO_BAIRRO,
    PREFIXO_DO_MODO,
    PREFIXO_DA_ZONA,
    ZONA_MAIS,
    ZONA_OUTRA,
)
from ...tls import entrega as tls
from .apoio import Dependencias
from .arestas import (
    BAIRRO_DE_OUTRA_ZONA,
    ENTREGA_POR_LER,
    FORA_DAS_ZONAS,
    LISTA_ANTIGA,
    PIN_ANTES_DA_ZONA,
    PIN_POR_LER,
    SEM_ENTREGA,
    ZONA_INDISPONIVEL,
    ZONA_POR_ESCOLHER,
)
from .guardado import pede_o_carrinho
from .leitura import (
    _CORTESIA,
    e_saudacao,
    intencao_por_regras,
    nao_quer_cancelar,
    pediu_cancelamento,
    sem_acento_minusculo,
)

#: O que falta para o carrinho se poder confirmar, por esta ordem.
MODALIDADE, ZONA, BAIRRO, REFERENCIA = FALTAS = ("modalidade", "zona", "bairro", "referencia")
#: A zona esta escolhida e o COM nao guardou o principio da morada.
POR_GUARDAR: Final = "por_guardar"

#: As linhas da lista da Meta sao dez, e «Outra zona» ou «Outro bairro» e uma delas.
ZONAS_POR_PAGINA: Final = 9
BAIRROS_NA_LISTA: Final = 9

_QUER_ENTREGA: Final = re.compile(
    r"\b(?:entreg\w*|domicilio|(?:em|na minha|a minha) casa|receber|envi\w+|mand\w+|trag\w+|traz\w*)\b"
)
_QUER_LEVANTAR: Final = re.compile(r"\b(?:levant\w*|buscar|busco|(?:na|a|ir a) loja|passo ai|vou ai)\b")
_NOUTRO_SITIO: Final = re.compile(
    r"\b(?:noutr[oa]|em outr[oa]|outr[oa]) (?:sitio|lugar|lado|zona|local|municipio|provincia)\b"
    r"|\bnao (?:e|fica|moro|vivo|estou) (?:ai|nessa zona|nesse sitio|la)\b"
)
#: O que so se diz de um sitio. E o que distingue a morada de outra conversa quando a pergunta ja
#: nao foi a ultima coisa que se disse, ou quando as regras leem outra intencao na frase.
_DE_MORADA: Final = re.compile(
    r"\b(?:rua|avenida|av|travessa|largo|beco|estrada|quarteirao|bairro|casa|predio|edificio|bloco|"
    r"apartamento|apto|andar|porta|portao|muro|esquina|rotunda|paragem|condominio|perto|proximo|"
    r"junto|ao lado|em frente|atras|a seguir|depois d[aoe]s?|antes d[aoe]s?|ao pe)\b"
)

#: «quero 2 perfumes para a minha casa» nao diz onde ela fica.
_SEM_SITIO: Final = re.compile(r"\b(?:minha|nossa|em|de) casa\b")

#: Um «ok» depois da pergunta da morada nao e uma morada.
_SO_ACUSA: Final = re.compile(
    r"^\W*(?:ok\w*|sim|nao|certo|esta bem|ta bom|combinado|pode ser|claro|perfeito|um momento|ja digo)\W*$"
)


def _hash(zona_id: str, bairro: str) -> str:
    return hashlib.sha256(f"{zona_id}\x1f{bairro}".encode()).hexdigest()[:16]


def id_do_bairro(zona_id: str, bairro: str) -> str:
    """O id de um bairro na lista. Resumo e nao indice: a loja pode mudar os bairros da zona."""
    return f"{PREFIXO_DO_BAIRRO}{_hash(zona_id, bairro)}"


def toque_na_entrega(botao: str) -> str | None:
    """O proprio `botao` se e um id desta etapa, ou `None`. Valida a forma."""
    if botao in (
        MODO_DE_LEVANTAMENTO,
        MODO_DE_ENTREGA,
        MODO_POR_MUDAR,
        ZONA_MAIS,
        ZONA_OUTRA,
        BAIRRO_OUTRO,
    ):
        return botao
    if botao.startswith(PREFIXO_DA_ZONA) and tls.zona_valida(botao.removeprefix(PREFIXO_DA_ZONA)):
        return botao
    return botao if re.fullmatch(rf"{PREFIXO_DO_BAIRRO}[0-9a-f]{{16}}", botao) else None


def escolha_de(estado: Mapping[str, Any]) -> dict[str, Any]:
    carrinho = estado.get("cart")
    return dict((carrinho.get("entrega") if isinstance(carrinho, Mapping) else None) or {})


def em_falta(escolha: Mapping[str, Any] | None) -> str | None:
    """O que ainda se pergunta, ou `None` se a escolha esta completa. Sem `escolha`, nada."""
    if escolha is None:
        return None
    if escolha.get("modo") is None:
        return MODALIDADE
    if escolha["modo"] == tls.LEVANTAMENTO:
        return None
    if not escolha.get("zona_id"):
        return ZONA
    return escolha.get("falta") if escolha.get("morada_id") else POR_GUARDAR


def entrega_em_falta(deps: Dependencias, carrinho: Any) -> str | None:
    return em_falta(carrinho.get("entrega")) if deps.entrega and isinstance(carrinho, Mapping) else None


def identidade(carrinho: Mapping[str, Any]) -> tuple[Any, ...]:
    """O que faz de um carrinho outro carrinho: a modalidade, a zona e a morada."""
    escolha = carrinho.get("entrega") or {}
    return tuple(escolha.get(c) for c in ("modo", "zona_id", "morada_id"))


def do_rascunho(escolha: Mapping[str, Any] | None) -> dict[str, Any]:
    """A modalidade e a zona como vao ao COM. Por escolher vale levantamento, que nao tem taxa."""
    if not escolha or escolha.get("modo") != tls.ENTREGA:
        return {"entrega_modo": tls.LEVANTAMENTO}
    zona = escolha.get("zona_id")
    return {"entrega_modo": tls.ENTREGA, **({"entrega_zona_id": zona} if zona else {})}


def _sem_zona(**mais: Any) -> dict[str, Any]:
    return {"modo": tls.ENTREGA, **mais}


def _seguinte(
    escolha: Mapping[str, Any], lida: Mapping[str, Any]
) -> tuple[dict[str, Any], tuple[str, ...]]:
    """A `escolha` depois de se saber o que a loja oferece: o que so tem uma resposta nao se pergunta."""
    modalidades, zonas = lida["modalidades"], lida["zonas"]
    nova = dict(escolha)
    avisos: tuple[str, ...] = ()
    if nova.get("modo") is not None and nova["modo"] not in modalidades:
        if nova["modo"] == tls.ENTREGA:
            avisos = (SEM_ENTREGA,)
        nova = {"modo": None}
    if nova.get("modo") is None and len(modalidades) == 1:
        nova = {**nova, "modo": modalidades[0]}
    if nova.get("modo") != tls.ENTREGA:
        return nova, avisos
    zona = next((z for z in zonas if z["id"] == nova.get("zona_id")), None)
    if nova.get("zona_id") and zona is None:
        nova, avisos = _sem_zona(), (*avisos, ZONA_INDISPONIVEL)
    if zona is None and len(zonas) == 1 and not nova.get("recusou"):
        # Uma so zona nao se pergunta: diz-se, com o preco, e o cliente pode dizer que e noutra.
        zona = zonas[0]
        nova["zona_id"] = zona["id"]
    if zona is not None:
        nova["bairros"] = zona["bairros"]
    return nova, avisos


async def propor(
    deps: Dependencias,
    estado: Mapping[str, Any],
    escolha: Mapping[str, Any],
    chamar: Callable[[Mapping[str, Any]], Awaitable[tuple[Any, dict[str, Any]]]],
) -> tuple[Any, dict[str, Any], dict[str, Any], tuple[str, ...]]:
    """`(proposta, rascunho, escolha, avisos)`: propoe ate a escolha e a proposta concordarem.

    A primeira volta diz o que a loja oferece; a segunda ja leva a zona unica, ou a modalidade
    unica. Com a zona escolhida, a morada comeca aqui: e a partir dai que o COM junta o pin.
    """
    avisos: tuple[str, ...] = ()
    nova = dict(escolha)
    for _ in range(3):
        proposta, rascunho = await chamar(nova)
        lida = proposta.data.get("entrega") if proposta.ok else None
        if lida is None:
            if proposta.ok:
                # O COM ainda nao trata de moradas, ou tem a flag desligada: e o levantamento.
                nova = {"modo": tls.LEVANTAMENTO}
            return proposta, rascunho, nova, avisos
        antes = do_rascunho(nova), nova.get("morada_id")
        nova, ditos = _seguinte(nova, lida)
        avisos = (*avisos, *ditos)
        if nova.get("zona_id") and not nova.get("morada_id") and POR_GUARDAR not in nova:
            nova, ditos = await _guardar(deps, estado, nova)
            avisos = (*avisos, *ditos)
            if ditos:
                nova[POR_GUARDAR] = True  # uma vez por turno
        nova["pode_mudar"] = tls.ENTREGA in lida["modalidades"]
        if (do_rascunho(nova), nova.get("morada_id")) == antes:
            break
    nova.pop(POR_GUARDAR, None)
    return proposta, rascunho, nova, tuple(dict.fromkeys(avisos))


async def _guardar(
    deps: Dependencias,
    estado: Mapping[str, Any],
    escolha: Mapping[str, Any],
    *,
    bairro: str | None = None,
    referencia: str | None = None,
) -> tuple[dict[str, Any], tuple[str, ...]]:
    """Junta o que o cliente disse a morada, ou comeca-a. Se falha, a escolha fica como estava."""
    quem = {c: str(estado[c]) for c in ("tenant_id", "turn_id")}
    textos = {"bairro": bairro, "referencia": referencia}
    zona_id, morada_id = str(escolha["zona_id"]), escolha.get("morada_id")
    nova, avisos = dict(escolha), ()
    for _ in range(3):
        try:
            lida = await asyncio.to_thread(
                deps.moradas.guardar,
                **quem,
                contact_id=str(estado["contact_id"]),
                zona_id=zona_id,
                morada_id=morada_id,
                **textos,
            )
        except MoradaPorGuardar as erro:
            if morada_id is not None and (erro.codigo == "NOT_FOUND" or erro.motivo == tls.MORADA_EM_FALTA):
                # Passou o prazo dela, ou e de outra zona: comeca-se outra com o que ele disse agora.
                morada_id = None
                continue
            if erro.motivo == tls.ZONA_INDISPONIVEL:
                return _sem_zona(), (ZONA_INDISPONIVEL,)
            if erro.motivo == tls.BAIRRO_DE_OUTRA_ZONA and bairro is not None:
                resultado, outra = await _zona_do_destino(deps, estado, bairro)
                if resultado == "uma" and outra != zona_id:
                    # O preco e o da zona certa, e o cliente ve-o antes de confirmar.
                    zona_id, morada_id, avisos = str(outra), None, (BAIRRO_DE_OUTRA_ZONA,)
                    nova = _sem_zona(zona_id=zona_id)
                    continue
                return _sem_zona(recusou=True), (ZONA_POR_ESCOLHER,)
            break
        return {
            **nova,
            "morada_id": lida.morada_id,
            "falta": lida.falta,
            "referencia": lida.tem_referencia,
            "pin": lida.tem_pin,
        }, avisos
    return dict(escolha), (ENTREGA_POR_LER,)


async def _zona_do_destino(
    deps: Dependencias, estado: Mapping[str, Any], destino: str
) -> tuple[str, str | None]:
    """Levanta `MoradaPorGuardar` se o COM nao responde."""
    return await asyncio.to_thread(
        deps.moradas.zona_do_destino,
        tenant_id=str(estado["tenant_id"]),
        turn_id=str(estado["turn_id"]),
        destino=destino,
    )


# --------------------------------------------------------------- os toques


async def escolher_por_toque(
    deps: Dependencias, estado: Mapping[str, Any], toque: str
) -> tuple[dict[str, Any], tuple[str, ...], dict[str, Any]]:
    """`(escolha, avisos, como se pergunta)` depois de um toque.

    Vale tambem numa mensagem antiga: e como o cliente muda de ideias, e quem diz se a zona ainda
    serve e o COM, na proposta a seguir.
    """
    actual = escolha_de(estado)
    if toque == MODO_DE_LEVANTAMENTO:
        # A morada que ja estivesse a meio fica sem encomenda, e a retencao apaga-a.
        return {"modo": tls.LEVANTAMENTO}, (), {}
    if toque == MODO_POR_MUDAR:
        return {"modo": None, "recusou": True}, (), {}
    if toque == MODO_DE_ENTREGA:
        # O «Mudar entrega» vem de quem ja viu a zona unica, e quer ver a lista.
        recusou = {"recusou": True} if actual.get("recusou") else {}
        return (actual if actual.get("modo") == tls.ENTREGA else _sem_zona(**recusou)), (), {}
    if toque == ZONA_MAIS:
        return _sem_zona(recusou=True), (), {"pagina": 1}
    if toque == ZONA_OUTRA:
        return _sem_zona(recusou=True), (FORA_DAS_ZONAS,), {}
    if toque.startswith(PREFIXO_DA_ZONA):
        zona_id = toque.removeprefix(PREFIXO_DA_ZONA)
        if actual.get("zona_id") == zona_id and actual.get("morada_id"):
            return actual, (), {}
        return _sem_zona(zona_id=zona_id), (), {}
    if toque == BAIRRO_OUTRO and em_falta(actual) == BAIRRO:
        return actual, (), {"por_texto": True}
    escolhido = next(
        (b for b in actual.get("bairros") or () if id_do_bairro(str(actual.get("zona_id")), b) == toque), None
    )
    if escolhido is None or not actual.get("morada_id"):
        return actual, (LISTA_ANTIGA,), {}
    nova, avisos = await _guardar(deps, estado, actual, bairro=escolhido)
    return nova, avisos, {}


# -------------------------------------------------- o que o cliente escreve ou manda


def ja_respondeu(estado: Mapping[str, Any]) -> bool:
    """Se o `guard_in` **deste** turno leu uma resposta a esta etapa."""
    return bool(estado.get("turn_id")) and escolha_de(estado).get("feito_em") == estado["turn_id"]


def _do_cliente_neste_turno(estado: Mapping[str, Any]) -> list[tuple[str, str]]:
    """`(id, texto)` das mensagens do cliente depois da ultima resposta, por ordem."""
    lidas: list[tuple[str, str]] = []
    ids = set(estado.get("mensagens_do_turno") or ())
    for item in reversed(list(estado.get("messages") or ())):
        e_mapa = isinstance(item, Mapping)
        papel = item.get("role") if e_mapa else getattr(item, "type", None)
        if papel in ("assistant", "ai"):
            break
        texto = item.get("content") if e_mapa else getattr(item, "content", "")
        quem = item.get("id") if e_mapa else getattr(item, "id", None)
        if papel in ("user", "human") and isinstance(texto, str) and texto.strip():
            if (ids and quem not in ids) or texto == MARCA_DOS_DADOS:
                continue
            lidas.append((str(quem or ""), texto))
    return lidas[::-1]


def _mascarar(estado: Mapping[str, Any]) -> list[Any]:
    return mascara_na_janela([quem for quem, _ in _do_cliente_neste_turno(estado)], MARCA_DA_MORADA)


def _e_de_morada(texto: str) -> bool:
    return _DE_MORADA.search(_SEM_SITIO.sub(" ", sem_acento_minusculo(texto))) is not None


def _e_outro_assunto(texto: str) -> bool:
    """Se a frase e uma pergunta, ou pede o que tem regras proprias: essas mandam."""
    return (
        "?" in texto
        or pediu_cancelamento(texto)
        or nao_quer_cancelar(texto)
        or pede_o_carrinho(texto)
        or (intencao_por_regras(texto) == "humano" and not _e_de_morada(texto))
    )


def _uteis(textos: Sequence[str]) -> list[str]:
    return [
        t
        for t in textos
        if not e_saudacao(t)
        and not any(vazia.match(sem_acento_minusculo(t)) for vazia in (_CORTESIA, _SO_ACUSA))
    ]


def _pode_ser_morada(escolha: Mapping[str, Any], textos: Sequence[str], logo_a_seguir: bool) -> bool:
    """Se algum dos textos pode dizer para onde vai a encomenda. Peca por excesso: o
    `com_o_que_se_tirou` repoe o que afinal nao era.
    """
    uteis = _uteis(textos)
    if not uteis or any(_e_outro_assunto(t) for t in uteis):
        return False
    texto = "\n".join(uteis)
    if _e_de_morada(texto):
        return escolha.get("modo") != tls.LEVANTAMENTO
    if not logo_a_seguir or escolha.get("modo") != tls.ENTREGA:
        return False
    return em_falta(escolha) is not None or _NOUTRO_SITIO.search(sem_acento_minusculo(texto)) is not None


def separar_a_morada(guardado: Mapping[str, Any], turn_id: str, textos: Sequence[str]) -> tuple[bool, ...]:
    """Quais dos textos de um lote sao a morada ou o destino. O `turno.py` tira-os da janela.

    `guardado` sao os valores do *checkpoint*, antes de o turno correr. O que as guardas travam
    fica: segue o caminho delas.
    """
    escolha = escolha_de(guardado)
    sem_nada = (False,) * len(textos)
    if not escolha:
        return sem_nada
    repetido = escolha.get("feito_em") == turn_id
    logo_a_seguir = int(guardado.get("turn_seq") or 0) == int(escolha.get("turno") or 0)
    if not repetido and not _pode_ser_morada(escolha, textos, logo_a_seguir):
        return sem_nada
    return tuple(regras.veredicto_por_regras(t) in (None, "ok") for t in textos)


def com_o_que_se_tirou(
    deps: Dependencias, estado: dict[str, Any]
) -> tuple[dict[str, Any], list[Any]]:
    """`(estado, mensagens)`: o estado do turno com os textos que o `turno.py` tirou, e eles."""
    tirados = MORADAS_POR_GUARDAR.get() if deps.entrega else {}
    ids = set(estado.get("mensagens_do_turno") or ())
    por_id = {m.id: m for m in textos_na_janela({i: t for i, t in tirados.items() if i in ids})}
    if not por_id:
        return estado, []
    janela = [
        por_id.get(m.get("id") if isinstance(m, Mapping) else getattr(m, "id", None), m)
        for m in estado.get("messages") or ()
    ]
    return dict(estado, messages=janela), list(por_id.values())


async def ler_a_resposta(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any] | None:
    """O delta do `guard_in` quando a mensagem responde a esta etapa, ou `None`.

    Corre depois das regras de entrada (cartao, injeccao, assunto sensivel) e **antes** do modelo.
    Um carrinho que passou do prazo enquanto o cliente escrevia a morada renova-se: os precos
    voltam do COM na proposta a seguir.
    """
    from .linhas import carrinho_vivo

    escolha = escolha_de(estado)
    tipo = estado.get("input_kind")
    if not deps.entrega or not escolha or tipo not in ("text", "audio", "location"):
        return None
    if ja_respondeu(estado):
        return {"messages": _mascarar(estado)}  # o *job* repetido: ja esta guardado
    renovado = dict(estado["cart"], expira_at=deps.relogio() + deps.ttl_do_carrinho_s)
    if carrinho_vivo(deps, dict(estado, cart=renovado)) is None:
        return None
    logo_a_seguir = int(estado.get("turn_seq") or 0) - int(escolha.get("turno") or 0) == 1
    textos = [t for _, t in _do_cliente_neste_turno(estado)]
    if textos:
        lido = await _pelo_texto(deps, estado, escolha, textos, logo_a_seguir)
    elif tipo == "location":
        lido = await _pelo_pin(deps, estado, escolha, logo_a_seguir)
    else:
        lido = None
    if lido is None:
        return None
    nova, avisos = lido
    nova = {**nova, "feito_em": estado["turn_id"], "avisos": avisos}
    return {"cart": dict(renovado, entrega=nova), **({"messages": _mascarar(estado)} if textos else {})}


async def _pelo_pin(
    deps: Dependencias, estado: Mapping[str, Any], escolha: Mapping[str, Any], logo_a_seguir: bool
) -> tuple[dict[str, Any], tuple[str, ...]] | None:
    """A localizacao. Quem a guardou foi a entrada do canal, se havia morada a que a juntar."""
    if escolha.get("morada_id"):
        nova, avisos = await _guardar(deps, estado, escolha)
        return nova, avisos if avisos or nova.get("pin") else (PIN_POR_LER,)
    if logo_a_seguir and em_falta(escolha) is not None:
        return dict(escolha), (PIN_ANTES_DA_ZONA,)
    return None


async def _pelo_texto(
    deps: Dependencias,
    estado: Mapping[str, Any],
    escolha: Mapping[str, Any],
    textos: list[str],
    logo_a_seguir: bool,
) -> tuple[dict[str, Any], tuple[str, ...]] | None:
    from .frases_do_carrinho import pedido_escrito

    uteis = _uteis(textos)
    if not uteis or any(_e_outro_assunto(t) for t in uteis):
        return None
    if deps.varias_linhas and pedido_escrito(deps, estado) is not None:
        return None  # «tira a camisa», «ver carrinho»
    texto = "\n".join(uteis)
    dito = sem_acento_minusculo(texto)
    falta = em_falta(escolha)
    # Uma frase em que as regras leem outra intencao so e resposta se fala de um sitio.
    sem_outra_intencao = _e_de_morada(texto) or intencao_por_regras(texto) in (None, "outro")
    if not logo_a_seguir:
        if falta in (BAIRRO, REFERENCIA) and _e_de_morada(texto) and intencao_por_regras(texto) is None:
            return await _juntar(deps, estado, escolha, falta, texto)
        return None
    if falta == MODALIDADE:
        quer, levanta = _QUER_ENTREGA.search(dito), _QUER_LEVANTAR.search(dito)
        if bool(quer) == bool(levanta) or re.search(r"\bnao\b", dito):
            return None
        if levanta:
            return {"modo": tls.LEVANTAMENTO}, ()
        return _sem_zona(**({"recusou": True} if escolha.get("recusou") else {})), ()
    noutro_sitio = escolha.get("modo") == tls.ENTREGA and _NOUTRO_SITIO.search(dito) is not None
    if falta == ZONA or noutro_sitio:
        try:
            resultado, zona_id = await _zona_do_destino(deps, estado, texto)
        except MoradaPorGuardar:
            return dict(escolha), (ENTREGA_POR_LER,)
        if resultado == "uma":
            return _sem_zona(zona_id=zona_id), ()
        if resultado == "varias":
            return _sem_zona(recusou=True), (ZONA_POR_ESCOLHER,)
        if not noutro_sitio and not sem_outra_intencao:
            return None
        return _sem_zona(recusou=True), (FORA_DAS_ZONAS,)
    if falta in (BAIRRO, REFERENCIA):
        return await _juntar(deps, estado, escolha, falta, texto) if sem_outra_intencao else None
    if (
        falta is None
        and escolha.get("modo") == tls.ENTREGA
        and not escolha.get("referencia")
        and _e_de_morada(texto)
    ):
        # O pin chegou primeiro e completou a morada: o texto a seguir e da mesma.
        return await _juntar(deps, estado, escolha, REFERENCIA, texto)
    return None


async def _juntar(
    deps: Dependencias, estado: Mapping[str, Any], escolha: Mapping[str, Any], falta: str, texto: str
) -> tuple[dict[str, Any], tuple[str, ...]]:
    if falta == REFERENCIA:
        return await _guardar(deps, estado, escolha, referencia=texto)
    # «Cassenda, rua 5, casa azul»: o primeiro pedaco e o bairro, e o resto tambem serve.
    bairro, separador, resto = texto.partition(",") if "," in texto else texto.partition("\n")
    return await _guardar(
        deps,
        estado,
        escolha,
        bairro=bairro.strip()[:MAXIMO_DO_BAIRRO],
        referencia=resto.strip() if separador and _e_de_morada(resto) else None,
    )


__all__ = [
    "BAIRRO",
    "BAIRROS_NA_LISTA",
    "MODALIDADE",
    "POR_GUARDAR",
    "REFERENCIA",
    "ZONA",
    "ZONAS_POR_PAGINA",
    "do_rascunho",
    "em_falta",
    "entrega_em_falta",
    "escolha_de",
    "escolher_por_toque",
    "id_do_bairro",
    "identidade",
    "ja_respondeu",
    "ler_a_resposta",
    "com_o_que_se_tirou",
    "separar_a_morada",
    "propor",
    "toque_na_entrega",
]
