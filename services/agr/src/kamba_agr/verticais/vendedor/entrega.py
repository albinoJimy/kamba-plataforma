"""Etapa **entrega**: levantar ou receber, a zona, e a morada (KAM-395), atras de flag.

```text
sem modalidade   -> «Como quer receber?»       modo:levantamento | modo:entrega
entrega sem zona -> a lista, com os precos     zona:{id} | zona:mais | zona:outra | escrito
zona com bairros -> a lista, ou por escrito    bairro:{resumo} | bairro:outro | escrito
sem referencia   -> rua e ponto de referencia  escrito | a localizacao do WhatsApp
nao se sabe se e -> «É esta a morada?»         morada:certa | morada:outra | escrita outra vez
```

O que o cliente escolheu vive em `cart["entrega"]`, e quem diz o que a loja oferece e o COM, em
cada proposta. Mudar os artigos nao mexe na escolha; mudar de zona comeca outra morada.

O que cada mensagem diz le-o o `leitura_da_entrega.py`; o que se faz com ela, pela pergunta que esta
aberta, decide-se aqui.

**A morada escrita nunca chega a um modelo, nem ao *checkpoint*.** O `turno.py` tira da janela o que
o `separar_a_morada` diz que o pode ser, antes de o grafo gravar a entrada: fica `[MORADA]`, e o
texto vai no `MORADAS_POR_GUARDAR`. O `ler_a_resposta`, no `guard_in`, entrega-o ao COM, que o cifra.
O destino escrito («Viana») tem o mesmo tratamento. Se afinal era outra conversa, o texto volta a
janela, menos a morada que veio ao lado de outra mensagem. Do `guard_in` em diante o turno so sabe que houve resposta (`feito_em`), e o `cart_build`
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
from ...escolhas import Aberta, diz_uma_posicao, frase_limpa, resolver
from ...guardas import aprendido, regras
from ...guardas.entrada import mascara_na_janela, textos_na_janela
from ...moradas_de_entrega import MARCA_DA_MORADA, MAXIMO_DO_BAIRRO, MORADAS_POR_GUARDAR, MoradaPorGuardar
from ...saida import (
    BAIRRO_OUTRO,
    MODO_DE_ENTREGA,
    MODO_DE_LEVANTAMENTO,
    MODO_POR_MUDAR,
    MORADA_CERTA,
    MORADA_OUTRA,
    PREFIXO_DO_BAIRRO,
    PREFIXO_DO_MODO,
    PREFIXO_DA_ZONA,
    ZONA_MAIS,
    ZONA_ATRAS,
    ZONA_OUTRA,
)
from ...tls import entrega as tls
from .apoio import Dependencias
from .arestas import (
    BAIRRO_DE_OUTRA_ZONA,
    ENTREGA_OUTRA_MENSAGEM,
    ENTREGA_POR_LER,
    FORA_DAS_ZONAS,
    DIA_COM_A_LOJA,
    FORA_DESTAS_ZONAS,
    LISTA_ANTIGA,
    MORADA_ANTES_DA_ZONA,
    PIN_ANTES_DA_ZONA,
    PIN_POR_LER,
    QUAL_DAS_OPCOES,
    SEM_ENTREGA,
    SEM_LEVANTAMENTO,
    ZONA_INDISPONIVEL,
    ZONA_POR_ESCOLHER,
)
from .leitura import recua, sem_acento_minusculo
from .leitura_da_entrega import (
    ENGANO,
    ENTREGAR,
    ESPERA,
    FORA,
    FRACO,
    LEVANTAR,
    MORADA,
    MUDAR,
    NADA,
    NOUTRO_SITIO,
    ORDEM,
    OUTRA_MORADA,
    PRECO,
    SERVE,
    Dito,
    bairro_e_resto,
    diz_onde,
    fala_de_quando,
    juntas,
    ler,
    pode_nao_ser_um_sitio,
    sitio_de,
)
from .perguntas import opcoes_abertas, ultimas_opcoes

#: O que falta para o carrinho se poder confirmar, por esta ordem.
MODALIDADE, ZONA, BAIRRO, REFERENCIA = FALTAS = ("modalidade", "zona", "bairro", "referencia")
#: A zona esta escolhida e o COM nao guardou o principio da morada.
POR_GUARDAR: Final = "por_guardar"
#: KAM-598. A morada esta guardada, e as regras nao sabem se o que o cliente escreveu o era.
A_CONFIRMAR: Final = "a_confirmar"

#: As linhas da lista da Meta sao dez, e «Outra zona» ou «Outro bairro» e uma delas.
ZONAS_POR_PAGINA: Final = 9
BAIRROS_NA_LISTA: Final = 9
#: O nome de um sitio, com o que se diz a volta dele. *Proposta*.
PALAVRAS_DE_UM_SITIO: Final = 4

#: Durante quanto tempo um texto que so a pergunta explica («Cassenda», «casinha do Mateus») ainda lhe
#: responde. *Proposta*, o prazo das perguntas do `identificacao.py`.
PRAZO_DA_PERGUNTA_S: Final = 3_600
#: E ate quando o que so se diz de um sitio ainda e a morada desta compra. *Proposta*: o prazo da
#: morada por usar no COM (`HORAS_DA_MORADA_POR_USAR`).
PRAZO_DA_MORADA_S: Final = 86_400

#: O que pode levar um sitio, e por isso sai da conversa.
_COM_UM_SITIO: Final = (MORADA, FRACO, NOUTRO_SITIO, SERVE)


def _leva_um_sitio(dito: Dito) -> bool:
    return dito.tipo in _COM_UM_SITIO or (dito.tipo == ENGANO and bool(dito.novo))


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
        ZONA_ATRAS,
        BAIRRO_OUTRO,
        MORADA_CERTA,
        MORADA_OUTRA,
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
    if not escolha.get("morada_id"):
        return POR_GUARDAR
    return escolha.get("falta") or (A_CONFIRMAR if escolha.get("duvida") else None)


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


def _a_levantar(actual: Mapping[str, Any]) -> dict[str, Any]:
    """Levantar na loja. A entrega que ja estava completa fica ao lado, sem ir ao COM (KAM-646): quem volta atras nao
    escreve a morada outra vez. So os ids; a morada esta no COM, e a retencao de la apaga-a se ninguem a usar."""
    return {"modo": tls.LEVANTAMENTO, **_de_antes(actual)}


def _a_mudar(actual: Mapping[str, Any]) -> dict[str, Any]:
    """Volta-se a perguntar como quer receber. `voltou`: a pergunta vem de quem estava a levantar."""
    antes = _de_antes(actual)
    voltou = {"voltou": True} if antes and actual.get("modo") == tls.LEVANTAMENTO else {}
    return {"modo": None, "recusou": True, **antes, **voltou}


def _de_antes(actual: Mapping[str, Any]) -> dict[str, Any]:
    if actual.get("modo") == tls.ENTREGA and actual.get("morada_id") and em_falta(actual) in (None, A_CONFIRMAR):
        return {"antes": {c: v for c, v in actual.items() if c not in ("antes", "voltou", "feito_em", "pergunta")}}
    return {"antes": actual["antes"]} if actual.get("antes") else {}


async def _a_receber(
    deps: Dependencias, estado: Mapping[str, Any], actual: Mapping[str, Any], sitio: str = ""
) -> tuple[dict[str, Any], tuple[str, ...]]:
    """Entrega. Quem ja tinha dado a morada nesta compra, e passou por levantar, le-a e diz se serve (KAM-646).

    Quem muda a entrega sem ter passado por levantar quer outra zona ou outra morada, e comeca do principio; e quem
    diz um `sitio` na mesma frase tambem, para nao ler a morada de outro.
    """
    antes = actual.get("antes")
    if not antes or sitio or not (actual.get("voltou") or actual.get("modo") == tls.LEVANTAMENTO):
        return _sem_zona(**({"recusou": True} if actual.get("recusou") else {})), ()
    nova, avisos = await _guardar(deps, estado, {**antes, "duvida": True, "reposta": True})
    if nova.get("morada_id") != antes["morada_id"]:
        nova = {c: v for c, v in nova.items() if c not in ("duvida", "reposta")}  # a de antes ja nao existe, e comeca-se outra
    return nova, avisos


def _por_escrever(escolha: Mapping[str, Any]) -> dict[str, Any]:
    """A mesma zona, com a morada por escrever outra vez. A que la estava larga-se inteira, com o bairro."""
    return {c: v for c, v in escolha.items() if c in ("modo", "zona_id", "bairros", "zonas_da_loja", "recusou", "pode_mudar")}


def _seguinte(
    escolha: Mapping[str, Any], lida: Mapping[str, Any]
) -> tuple[dict[str, Any], tuple[str, ...]]:
    """A `escolha` depois de se saber o que a loja oferece: o que so tem uma resposta nao se pergunta."""
    modalidades, zonas = lida["modalidades"], lida["zonas"]
    nova = dict(escolha, zonas_da_loja=len(zonas))
    avisos: tuple[str, ...] = ()
    if nova.get("modo") is not None and nova["modo"] not in modalidades:
        avisos = (SEM_ENTREGA if nova["modo"] == tls.ENTREGA else SEM_LEVANTAMENTO,)
        nova = {"modo": None, "zonas_da_loja": len(zonas)}
    if nova.get("modo") is None and len(modalidades) == 1:
        nova = {**nova, "modo": modalidades[0]}
    if nova.get("modo") != tls.ENTREGA:
        return nova, avisos
    zona = next((z for z in zonas if z["id"] == nova.get("zona_id")), None)
    if nova.get("zona_id") and zona is None:
        nova, avisos = _sem_zona(zonas_da_loja=len(zonas)), (*avisos, ZONA_INDISPONIVEL)
    if zona is None and len(zonas) == 1 and not nova.get("recusou"):
        # Uma so zona nao se pergunta: diz-se, com o preco, e o cliente pode dizer que e noutra.
        zona = zonas[0]
        nova["zona_id"] = zona["id"]
    if zona is not None:
        nova["bairros"] = zona["bairros"]
    return nova, avisos


def _pedido(escolha: Mapping[str, Any]) -> tuple[Any, ...]:
    """O que muda a resposta do COM. Por escolher nao e levantar: so quem levanta tem ponto."""
    return do_rascunho(escolha), escolha.get("modo") is None, escolha.get("morada_id")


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
                antes, nova = _pedido(nova), {"modo": tls.LEVANTAMENTO}
                if _pedido(nova) != antes:
                    continue  # outra volta, que so quem levanta tem ponto
            return proposta, rascunho, nova, avisos
        antes = _pedido(nova)
        nova, ditos = _seguinte(nova, lida)
        avisos = (*avisos, *ditos)
        if nova.get("zona_id") and not nova.get("morada_id") and POR_GUARDAR not in nova:
            nova, ditos = await _guardar(deps, estado, nova)
            avisos = (*avisos, *ditos)
            if ditos:
                nova[POR_GUARDAR] = True  # uma vez por turno
        nova["pode_mudar"] = tls.ENTREGA in lida["modalidades"]
        nova["so_uma"] = len(lida["modalidades"]) == 1
        if _pedido(nova) == antes:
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
                _, outra = await _zona_do_destino(deps, estado, bairro)
                if outra is not None and outra["id"] != zona_id:
                    # O preco e o da zona certa, e o cliente ve-o antes de confirmar.
                    zona_id, morada_id, avisos = outra["id"], None, (BAIRRO_DE_OUTRA_ZONA,)
                    nova = _sem_zona(zona_id=zona_id, bairros=outra["bairros"])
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
) -> tuple[str, dict[str, Any] | None]:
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
        return _a_levantar(actual), (), {}
    if toque == MODO_POR_MUDAR:
        return _a_mudar(actual), (), {}
    if toque == MODO_DE_ENTREGA:
        # O «Mudar entrega» vem de quem ja viu a zona unica, e quer ver a lista.
        if actual.get("modo") == tls.ENTREGA:
            return actual, (), {}
        return *await _a_receber(deps, estado, actual), {}
    if toque == ZONA_MAIS:
        return _sem_zona(recusou=True), (), {"pagina": 1}
    if toque == ZONA_ATRAS:
        if actual.get("reposta"):
            return {**_a_mudar(actual), "voltou": True}, (), {}  # a morada de antes (KAM-646) fica a mao
        return _sem_zona(recusou=True), (), {}
    if toque == ZONA_OUTRA:
        return _sem_zona(recusou=True), (FORA_DAS_ZONAS,), {}
    if toque.startswith(PREFIXO_DA_ZONA):
        zona_id = toque.removeprefix(PREFIXO_DA_ZONA)
        if actual.get("zona_id") == zona_id and actual.get("morada_id"):
            return actual, (), {}
        return _sem_zona(zona_id=zona_id), (), {}
    if toque == MORADA_CERTA:
        return {c: v for c, v in actual.items() if c not in ("duvida", "reposta")}, (), {}
    if toque == MORADA_OUTRA:
        # Num botao antigo, com a morada ja certa, nao se larga nada.
        return _por_escrever(actual) if em_falta(actual) == A_CONFIRMAR else actual, (), {}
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


def _mascarar(quais: Sequence[str]) -> list[Any]:
    return mascara_na_janela(list(quais), MARCA_DA_MORADA)


def _pode_ter_um_sitio(escolha: Mapping[str, Any], ditos: Sequence[Dito], logo_a_seguir: bool) -> tuple[bool, ...]:
    """Quais das mensagens dizem, ou podem dizer, para onde vai a encomenda. Peca por excesso: o
    `ler_a_resposta` repoe na janela o que afinal era outra conversa.
    """
    if escolha.get("modo") == tls.LEVANTAMENTO:
        return (False,) * len(ditos)
    falta = em_falta(escolha)
    fraco = (logo_a_seguir and falta is not None) or falta in (ZONA, BAIRRO)
    return tuple(
        d.tipo == MORADA or (_leva_um_sitio(d) and (fraco or d.tipo in (NOUTRO_SITIO, ENGANO))) for d in ditos
    )


def separar_a_morada(guardado: Mapping[str, Any], turn_id: str, textos: Sequence[str]) -> tuple[bool, ...]:
    """Quais dos textos de um lote sao a morada ou o destino. O `turno.py` tira-os da janela.

    `guardado` sao os valores do *checkpoint*, antes de o turno correr. O que as guardas travam
    fica: segue o caminho delas.
    """
    escolha = escolha_de(guardado)
    if not escolha:
        return (False,) * len(textos)
    ditos = [ler(t) for t in textos]
    if escolha.get("feito_em") == turn_id:
        sao = tuple(_leva_um_sitio(d) for d in ditos)
    else:
        logo_a_seguir = int(guardado.get("turn_seq") or 0) == int(escolha.get("turno") or 0)
        sao = _pode_ter_um_sitio(escolha, ditos, logo_a_seguir)
    return tuple(
        e and regras.veredicto_por_regras(t) in (None, "ok") and not aprendido.perigo_a_vista(t)
        for e, t in zip(sao, textos, strict=True)
    )


def com_o_que_se_tirou(
    deps: Dependencias, estado: dict[str, Any]
) -> tuple[dict[str, Any], list[Any]]:
    """`(estado, mensagens)`: o estado do turno com os textos que o `turno.py` tirou, e os que voltam a
    janela se afinal eram outra conversa.

    **Uma morada nao volta** quando o lote traz outra mensagem para tratar: «cancela» depois da rua
    larga o carrinho, e a rua continua fora da conversa.
    """
    tirados = MORADAS_POR_GUARDAR.get() if deps.entrega else {}
    do_turno = estado.get("mensagens_do_turno") or ()
    por_id = {m.id: m for m in textos_na_janela({i: t for i, t in tirados.items() if i in set(do_turno)})}
    if not por_id:
        return estado, []
    janela = [
        por_id.get(m.get("id") if isinstance(m, Mapping) else getattr(m, "id", None), m)
        for m in estado.get("messages") or ()
    ]
    completo = dict(estado, messages=janela)
    moradas = {quem for quem, t in _do_cliente_neste_turno(completo) if ler(t).tipo == MORADA}
    ha_mais = any(
        quem not in moradas and ler(t).tipo != NADA for quem, t in _do_cliente_neste_turno(completo)
    )
    return completo, [m for i, m in por_id.items() if not (ha_mais and i in moradas)]


def _dentro_do_prazo(deps: Dependencias, estado: Mapping[str, Any], escolha: Mapping[str, Any]) -> bool:
    """Se a etapa ainda aceita uma resposta: a morada no prazo, e um carrinho por renovar."""
    from .linhas import carrinho_vivo

    agora = deps.relogio()
    if agora - float(escolha.get("em") or 0) > PRAZO_DA_MORADA_S:
        return False
    renovado = dict(estado["cart"], expira_at=agora + deps.ttl_do_carrinho_s)
    return carrinho_vivo(deps, dict(estado, cart=renovado)) is not None


def _logo_a_seguir(deps: Dependencias, escolha: Mapping[str, Any], turno: int) -> bool:
    ha = deps.relogio() - float(escolha.get("em") or 0)
    return turno - int(escolha.get("turno") or 0) == 1 and ha <= PRAZO_DA_PERGUNTA_S


def espera_localizacao(deps: Dependencias, estado: Mapping[str, Any], turno: int) -> bool:
    """Se uma localizacao **neste** turno responde a entrega. Fora dela nao ha quem a leia (KAM-481)."""
    escolha = escolha_de(estado)
    if not deps.entrega or not escolha:
        return False
    if ja_respondeu(estado):
        return True
    return _dentro_do_prazo(deps, estado, escolha) and _aceita_o_pin(
        escolha, _logo_a_seguir(deps, escolha, turno)
    )


def _aceita_o_pin(escolha: Mapping[str, Any], logo_a_seguir: bool) -> bool:
    return bool(escolha.get("morada_id")) or (logo_a_seguir and em_falta(escolha) is not None)


def com_a_pergunta_de_pe(estado: Mapping[str, Any]) -> dict[str, Any]:
    """O delta que deixa a pergunta da entrega valer mais um turno, ou nada.

    Um turno que so pede que se escreva nao responde a pergunta nem a retira: sem isto «é no
    Benfica», escrito depois de uma imagem, ja nao era lido como resposta (KAM-481).
    """
    escolha = escolha_de(estado)
    turno = int(estado.get("turn_seq") or 0)
    if not escolha or turno - int(escolha.get("turno") or 0) != 1:
        return {}
    return {"cart": dict(estado["cart"], entrega=dict(escolha, turno=turno))}


async def ler_a_resposta(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any] | None:
    """O delta do `guard_in` quando a mensagem responde a esta etapa, ou `None`.

    Corre depois das regras de entrada (cartao, injeccao, assunto sensivel) e **antes** do modelo.
    Um carrinho que passou do prazo enquanto o cliente escrevia a morada renova-se: os precos
    voltam do COM na proposta a seguir.
    """
    escolha = escolha_de(estado)
    tipo = estado.get("input_kind")
    if not deps.entrega or not escolha or tipo not in ("text", "audio", "location"):
        return None
    lidas = [(quem, t, ler(t)) for quem, t in _do_cliente_neste_turno(estado)]
    if ja_respondeu(estado):  # o *job* repetido: ja esta guardado
        return {"messages": _mascarar([quem for quem, _, d in lidas if _leva_um_sitio(d)])}
    if not _dentro_do_prazo(deps, estado, escolha):
        return None
    agora = deps.relogio()
    renovado = dict(estado["cart"], expira_at=agora + deps.ttl_do_carrinho_s)
    turno = int(estado.get("turn_seq") or 0)
    logo_a_seguir = _logo_a_seguir(deps, escolha, turno)
    consumidas: tuple[str, ...] = ()
    if lidas:
        if logo_a_seguir and await _responde_a_sugestao(deps, estado):
            return None
        lido = await _pelo_texto(deps, estado, escolha, lidas, logo_a_seguir)
        if lido is None:
            return None
        nova, avisos, consumidas = lido
    elif tipo == "location":
        do_pin = await _pelo_pin(deps, estado, escolha, logo_a_seguir)
        if do_pin is None:
            return None
        nova, avisos = do_pin
    else:
        return None
    # O `turno` e o `em` ja aqui: se a proposta a seguir falhar, a resposta seguinte ainda se le.
    nova = {**nova, "feito_em": estado["turn_id"], "avisos": avisos, "turno": turno, "em": agora}
    return {
        "cart": dict(renovado, entrega=nova),
        **({"messages": _mascarar(consumidas)} if consumidas else {}),
    }


async def _responde_a_sugestao(deps: Dependencias, estado: Mapping[str, Any]) -> bool:
    """Se a mensagem escolhe um produto sugerido, ou recusa todos (KAM-413): «a saia» nao e um bairro."""
    from .escolha import opcoes_que_o_texto_escolhe
    from .leitura import _texto_do_turno
    from .leitura_da_sugestao import o_que_a_resposta_escolhe, seguir_no_ecra

    aberta = await opcoes_abertas(deps, estado) if deps.sugestoes else None
    if aberta is None or seguir_no_ecra(deps, estado, aberta) is None:
        return False
    return bool(
        o_que_a_resposta_escolhe(deps, estado, aberta)
        or opcoes_que_o_texto_escolhe(deps, estado, _texto_do_turno(estado), aberta)
    )


async def _pelo_pin(
    deps: Dependencias, estado: Mapping[str, Any], escolha: Mapping[str, Any], logo_a_seguir: bool
) -> tuple[dict[str, Any], tuple[str, ...]] | None:
    """A localizacao. Quem a guardou foi a entrada do canal, se havia morada a que a juntar."""
    if escolha.get("morada_id"):
        nova, avisos = await _guardar(deps, estado, escolha)
        return nova, avisos if avisos or nova.get("pin") else (PIN_POR_LER,)
    if _aceita_o_pin(escolha, logo_a_seguir):
        return dict(escolha), (PIN_ANTES_DA_ZONA,)
    return None


Lido = tuple[dict[str, Any], tuple[str, ...]]


async def _pelo_texto(
    deps: Dependencias,
    estado: Mapping[str, Any],
    escolha: Mapping[str, Any],
    lidas: Sequence[tuple[str, str, Dito]],
    logo_a_seguir: bool,
) -> tuple[dict[str, Any], tuple[str, ...], tuple[str, ...]] | None:
    """`(escolha, avisos, ids das mensagens tratadas)`, ou `None` se o turno e doutro no."""
    from .frases_do_carrinho import pedido_escrito

    responde: tuple[str, ...] = ()
    if em_falta(escolha) == A_CONFIRMAR and logo_a_seguir and lidas:
        quem, texto, _ = lidas[0]
        # So o «sim» e o «não» inteiros: «sim, mas é na Rua 9» segue como outra frase qualquer.
        dito = sem_acento_minusculo(texto)
        toque = MORADA_OUTRA if _NAO_E_ESTA.match(dito) else MORADA_CERTA if _E_ESTA.match(dito) else None
        if toque is not None:
            escolha, responde, lidas = (await escolher_por_toque(deps, estado, toque))[0], (quem,), lidas[1:]
            if all(d.tipo == NADA for _, _, d in lidas):
                return escolha, (), (*responde, *(q for q, _, _ in lidas))
    uteis = [(quem, t, d) for quem, t, d in lidas if d.tipo != NADA]
    if em_falta(escolha) == A_CONFIRMAR and escolha.get("reposta") and any(d.tipo in (MORADA, FRACO) for _, _, d in uteis):
        # «não, é na Rua Nova»: a reposta (KAM-646) estava inteira, e juntar-lhe outra rua dava duas a quem entrega.
        escolha = _por_escrever(escolha)
    tipos = {d.tipo for _, _, d in uteis}
    if not uteis or ORDEM in tipos or all(recua(t) for _, t, _ in uteis):  # KAM-671: o passo anterior di-lo o `voltar.py`
        return None
    if len(uteis) == 1 and em_falta(escolha) is not None and _so_pela_posicao(uteis[0][1]):
        velha = await ultimas_opcoes(deps, estado)
        if velha is not None and ja_respondida(estado, velha):
            # KAM-598. «o segundo» ou «2» numa lista ja respondida: nem troca o bairro, nem passa a duas unidades.
            return dict(escolha), (), (uteis[0][0],)
    if logo_a_seguir and em_falta(escolha) is not None and len(uteis) == 1 and uteis[0][2].tipo != MORADA and fala_de_quando(uteis[0][1], True):
        # KAM-642. «amanhã» a qualquer pergunta da entrega: diz-se de quem e o dia, e a pergunta repete-se.
        return dict(escolha), (DIA_COM_A_LOJA,), (uteis[0][0],)
    if logo_a_seguir and len(uteis) == 1:
        quem, texto, _ = uteis[0]
        escolhida = await _pela_lista(deps, estado, texto)
        if escolhida is not None:
            nova, avisos = escolhida
            return nova, avisos, (quem,)
    if MORADA not in tipos and (
        FORA in tipos or (deps.varias_linhas and pedido_escrito(deps, estado) is not None)
    ):
        return None  # «tira a camisa», «quanto custa?»: a pergunta da entrega volta a seguir
    nova, avisos, tratadas = dict(escolha), (), []
    ficou = False
    for ids, dito in juntas([(quem, d) for quem, _, d in uteis]):
        lido = None if dito.tipo == FORA else await _aplicar(deps, estado, nova, dito, logo_a_seguir)
        if lido is None:
            ficou = True
            continue
        nova, ditos = lido
        avisos, ficou = (*avisos, *ditos), ficou or dito.resto
        tratadas.extend(ids)
    if not tratadas:
        return None
    if ficou:
        avisos = (*avisos, ENTREGA_OUTRA_MENSAGEM)
    return nova, tuple(dict.fromkeys(avisos)), (*responde, *tratadas)


#: «Sim», «é essa mesmo» e «não», depois de «É esta a morada?».
_E_ESTA: Final = re.compile(
    r"^(?!\W*(?:esta|essa|a|e)?\W*morada\W*$)\W*(?:(?:sim|s|y+a+h?|yes|claro|ok\w*|cert\w+|exact\w+|exat\w+|corre\w+|confirm\w+|isso|isto|mesmo|"
    r"ess[ae]|esta|ta|e|a|bem|morada|da entrega|por favor|obrigad[oa]|pode ser)\b\W*)+$"
)
_NAO_E_ESTA: Final = re.compile(
    r"^\W*(?:(?:nao|n|nop|errad[oa]|(?:es)?ta (?:errad[oa]|mal)|outra)\b\W*)(?:(?:nao|e|esta|essa|isso|certa|correcta|a|morada|obrigad[oa])\b\W*)*$"
)


def _so_pela_posicao(texto: str) -> bool:
    frase = frase_limpa(texto)
    return diz_uma_posicao(frase) or re.fullmatch(r"\W*\d{1,2}\W*", frase) is not None


def ja_respondida(estado: Mapping[str, Any], aberta: Aberta) -> bool:
    """Se as opcoes sao de um passo da entrega que o cliente ja deu."""
    # O «Mudar a entrega» vem nas opcoes do carrinho, e nao e resposta a pergunta nenhuma.
    da_entrega = [o.id for o in aberta.opcoes if o.id != MODO_POR_MUDAR and toque_na_entrega(o.id) is not None]
    escolha = escolha_de(estado)
    return bool(da_entrega and escolha) and not any(
        _responde_ao_que_falta(i, em_falta(escolha)) for i in da_entrega
    )


def _responde_ao_que_falta(toque: str, falta: str | None) -> bool:
    """Se a opcao e da pergunta que esta por responder."""
    if toque.startswith(PREFIXO_DO_MODO):
        return falta in (MODALIDADE, ZONA)  # fora das zonas, a pergunta tambem oferece «Levantar na loja»
    if toque.startswith(PREFIXO_DA_ZONA):
        return falta == ZONA
    return falta == (BAIRRO if toque.startswith(PREFIXO_DO_BAIRRO) else A_CONFIRMAR)


async def _pela_lista(deps: Dependencias, estado: Mapping[str, Any], texto: str) -> Lido | None:
    """O que a frase escolhe das opcoes **desta** etapa que estao no ecra: «Levantar na loja», «o segundo».

    Aqui um numero solto e a posicao, mesmo com um artigo a vista: a pergunta no ecra e a zona.
    """
    aberta = await ultimas_opcoes(deps, estado)
    if aberta is None or not any(toque_na_entrega(o.id) for o in aberta.opcoes):
        return None
    ditas = [o.id for o in resolver(texto, aberta, numero_e_posicao=True)]
    if not ditas or not all(toque_na_entrega(i) for i in ditas):
        return None
    if len(ditas) > 1:
        return escolha_de(estado), (QUAL_DAS_OPCOES,)
    nova, avisos, pergunta = await escolher_por_toque(deps, estado, ditas[0])
    return {**nova, "pergunta": pergunta}, avisos


async def _aplicar(
    deps: Dependencias, estado: Mapping[str, Any], escolha: dict[str, Any], dito: Dito, logo_a_seguir: bool
) -> Lido | None:
    """A `escolha` depois de **uma** mensagem, ou `None` se ela nao e desta etapa."""
    falta, tipo = em_falta(escolha), dito.tipo
    a_entregar = escolha.get("modo") == tls.ENTREGA
    if tipo == LEVANTAR:
        return _a_levantar(escolha), ()
    if tipo == MUDAR:
        if dito.texto and falta is None:
            return None  # «mudei de ideias» com o carrinho completo pode ser sobre os artigos
        return _a_mudar(escolha), ()
    if tipo == ENTREGAR:
        if a_entregar:
            return (escolha, ()) if logo_a_seguir else None
        if falta is None and not logo_a_seguir:
            return None
        return await _a_receber(deps, estado, escolha, dito.texto)
    if tipo == ESPERA:
        return (escolha, ()) if falta is not None and logo_a_seguir else None
    if tipo == PRECO:
        if falta == MODALIDADE:
            return _sem_zona(), ()  # a lista das zonas e a resposta: leva o preco de cada uma
        return (escolha, ()) if a_entregar and (falta is not None or logo_a_seguir) else None
    if tipo == SERVE:
        return await _pelo_destino(deps, estado, escolha, dito.texto) if falta in (MODALIDADE, ZONA) else None
    if tipo == OUTRA_MORADA:
        # Sem o `recusou`: a zona unica da loja continua a servir, e so se volta a pedir a rua.
        return (_sem_zona(), ()) if a_entregar else None
    if tipo == ENGANO:
        if a_entregar:
            return await _pelo_engano(deps, estado, escolha, dito, logo_a_seguir)
        return await _aplicar(deps, estado, escolha, ler(dito.novo), logo_a_seguir) if dito.novo else None
    if tipo == NOUTRO_SITIO:
        if not a_entregar:
            return None
        if dito.texto:
            return await _pelo_destino(deps, estado, escolha, dito.texto)
        ja_viu_todas = falta == ZONA or escolha.get("zonas_da_loja") == 1
        return _sem_zona(recusou=True), (FORA_DAS_ZONAS,) if ja_viu_todas else ()
    if tipo == MORADA:
        return await _pela_morada(deps, estado, escolha, dito, logo_a_seguir)
    return await _pelo_texto_fraco(deps, estado, escolha, dito.texto, logo_a_seguir)


async def _pelo_engano(
    deps: Dependencias, estado: Mapping[str, Any], escolha: dict[str, Any], dito: Dito, logo_a_seguir: bool
) -> Lido | None:
    """«enganei-me no bairro»: volta-se a essa pergunta, e nada disto e a morada (KAM-598).

    Sem dizer em que, e a ultima coisa que respondeu: quem esta na rua escolhe o bairro outra vez.
    """
    falta, em = em_falta(escolha), dito.texto
    if not em and (falta is None or not logo_a_seguir):
        if not dito.novo or ler(dito.novo).tipo != MORADA:
            return None  # com tudo dado, «enganei-me» pode ser no artigo
        em = "morada"
    if not em and falta != A_CONFIRMAR:
        em = "bairro" if falta == REFERENCIA and len(escolha.get("bairros") or ()) > 1 else "zona"
    if em in ("zona", "sitio"):
        nova = _sem_zona(recusou=True)
    elif escolha.get("zona_id"):
        nova = _por_escrever(escolha)
    else:
        return dict(escolha), ()
    if not dito.novo:
        return nova, ()
    if nova.get("zona_id"):
        nova, avisos = await _guardar(deps, estado, nova)  # a morada nova comeca aqui, para se lhe juntar o bairro
        if avisos:
            return nova, avisos
    lido = await _aplicar(deps, estado, nova, ler(dito.novo), logo_a_seguir=True) if nova.get("zona_id") else (
        await _pelo_destino(deps, estado, nova, *bairro_e_resto(dito.novo, ()))
    )
    return lido if lido is not None else (nova, ())


#: Quem corrige di-lo: «afinal é…», «não é a Rua 5», «é na Rua 9». «É perto do banco» e «casa 3» so acrescentam.
_CORRIGE_A_MORADA: Final = re.compile(
    r"^\W*(?:(?:desculp\w+|enganei-me|errei|ola)\W+)*(?:afinal|alias|corrijo|corrigindo|quer dizer|nao e\b"
    r"|(?:a (?:minha )?morada )?e (?:n?[ao] )?(?:rua|r\.|avenida|av\.?|travessa|largo|quarteirao)\b)"
)


async def _pela_morada(
    deps: Dependencias, estado: Mapping[str, Any], escolha: dict[str, Any], dito: Dito, logo_a_seguir: bool
) -> Lido | None:
    """O que so se diz de um sitio. Escrita em bocados ou corrigida depois, a referencia acrescenta-se."""
    falta, texto = em_falta(escolha), dito.texto
    if escolha.get("modo") == tls.LEVANTAMENTO or (falta == MODALIDADE and not logo_a_seguir):
        return None
    if falta == BAIRRO:
        return await _o_bairro(deps, estado, escolha, texto)
    sitio, resto = bairro_e_resto(texto, ())
    if falta in (MODALIDADE, ZONA):
        if not sitio:
            return _sem_zona(**({"recusou": True} if escolha.get("recusou") else {})), (MORADA_ANTES_DA_ZONA,)
        return await _pelo_destino(deps, estado, escolha, sitio, resto)
    if sitio and diz_onde(texto):
        outra = await _outra_zona(deps, estado, escolha, sitio, resto)
        if outra is not None:
            return outra
    if deps.estado_da_conversa and falta is None and _CORRIGE_A_MORADA.match(sem_acento_minusculo(texto)):
        # KAM-587. A morada ja estava completa: «é Rua 9» toma o lugar da Rua 5, e nao se lhe junta.
        escolha = {**escolha, "morada_id": None}
    return await _a_referencia(deps, estado, escolha, texto, certo=dito.certo)


async def _a_referencia(
    deps: Dependencias, estado: Mapping[str, Any], escolha: Mapping[str, Any], texto: str, *, certo: bool
) -> Lido:
    """Guarda o que o cliente escreveu, e na duvida pergunta-lhe se e a morada (KAM-598).

    Guarda-se antes de perguntar, porque a morada nunca fica na conversa (KAM-395): e o COM que a tem, e o
    botao so diz se serve. Com a pergunta aberta, o que se escreve junta-se e a pergunta volta com a morada
    inteira: trocar calado perdia a que estava certa.
    """
    aberta = em_falta(escolha) == A_CONFIRMAR
    if aberta and not certo and pode_nao_ser_um_sitio(texto):
        return dict(escolha), ()
    if aberta and _CORRIGE_A_MORADA.match(sem_acento_minusculo(texto)):
        escolha, aberta = _por_escrever(escolha), False
    nova, avisos = await _guardar(deps, estado, escolha, referencia=texto)
    if avisos and ENTREGA_POR_LER in avisos:
        return nova, avisos
    if not certo or aberta or escolha.get("duvida"):
        nova["duvida"] = True
    return nova, avisos


async def _pelo_texto_fraco(
    deps: Dependencias, estado: Mapping[str, Any], escolha: dict[str, Any], texto: str, logo_a_seguir: bool
) -> Lido | None:
    """Um texto que so responde por a pergunta ter sido agora: «Cassenda», «é no Benfica»."""
    falta, onde = em_falta(escolha), diz_onde(texto)
    if not logo_a_seguir:
        # Depois de outra conversa so conta o nome certo de uma zona ou de um bairro.
        if falta == ZONA and len(texto.split()) <= PALAVRAS_DE_UM_SITIO:
            nova, avisos = await _pelo_destino(deps, estado, escolha, sitio_de(texto))
            return (nova, avisos) if nova.get("zona_id") else None
        bairros = tuple(escolha.get("bairros") or ())
        bairro, resto = bairro_e_resto(texto, bairros)
        if bairro in bairros and (falta == BAIRRO or (falta in (REFERENCIA, A_CONFIRMAR) and not resto)):
            return await _o_bairro(deps, estado, escolha, texto)
        return None
    if falta == BAIRRO:
        return await _o_bairro(deps, estado, escolha, texto)
    if falta == ZONA or (falta == MODALIDADE and onde):
        sitio, resto = bairro_e_resto(texto, ())
        return await _pelo_destino(deps, estado, escolha, sitio, resto)
    if falta == MODALIDADE and len(texto.split()) <= PALAVRAS_DE_UM_SITIO:
        # KAM-642. So o nome, em vez de «receber»: vale se for mesmo de uma zona da loja.
        nova, avisos = await _pelo_destino(deps, estado, escolha, *bairro_e_resto(texto, ()))
        return (nova, avisos) if nova.get("zona_id") else None
    if falta not in (REFERENCIA, A_CONFIRMAR):
        return None
    if onde or len(texto.split()) <= PALAVRAS_DE_UM_SITIO:
        outra = await _outra_zona(deps, estado, escolha, *bairro_e_resto(texto, ()))
        if outra is not None:
            return outra
        if onde and escolha.get("zonas_da_loja") == 1:
            # A zona foi a unica da loja, e nao uma escolha dele: «é no Benfica» diz que e noutro sitio.
            return _sem_zona(recusou=True), (FORA_DAS_ZONAS,)
    return await _a_referencia(deps, estado, escolha, texto, certo=False)


async def _pelo_destino(
    deps: Dependencias, estado: Mapping[str, Any], escolha: Mapping[str, Any], sitio: str, resto: str = ""
) -> Lido:
    """A zona do sitio escrito, e o que veio com ele: «Cassenda, rua 5» da a zona, o bairro e a rua."""
    try:
        resultado, zona = await _zona_do_destino(deps, estado, sitio)
    except MoradaPorGuardar:
        return dict(escolha), (ENTREGA_POR_LER,)
    if resultado == "varias":
        return _sem_zona(recusou=True), (ZONA_POR_ESCOLHER,)
    if zona is None:
        # KAM-642: a quem ainda so viu «levantar ou receber», mostra-se onde a loja entrega.
        ja_viu_as_zonas = escolha.get("modo") is not None
        return _sem_zona(recusou=True), (FORA_DAS_ZONAS if ja_viu_as_zonas else FORA_DESTAS_ZONAS,)
    bairro = _o_mesmo(sitio, zona["bairros"])
    nova = _sem_zona(zona_id=zona["id"], bairros=zona["bairros"])
    if bairro is None and not resto:
        return nova, ()
    return await _guardar(deps, estado, nova, bairro=bairro, referencia=resto or None)


async def _outra_zona(
    deps: Dependencias, estado: Mapping[str, Any], escolha: Mapping[str, Any], sitio: str, resto: str
) -> Lido | None:
    """Se o sitio e de **outra** zona da loja, muda-se para ela e diz-se. O da mesma so repete a pergunta."""
    try:
        resultado, zona = await _zona_do_destino(deps, estado, sitio)
    except MoradaPorGuardar:
        return dict(escolha), (ENTREGA_POR_LER,)
    if resultado != "uma" or zona is None:
        return None
    if zona["id"] == escolha.get("zona_id"):
        return await _guardar(deps, estado, escolha, referencia=resto) if resto else (dict(escolha), ())
    nova, avisos = await _pelo_destino(deps, estado, escolha, sitio, resto)
    return nova, (BAIRRO_DE_OUTRA_ZONA, *avisos)


def _o_mesmo(dito: str, nomes: Sequence[str]) -> str | None:
    igual = sem_acento_minusculo(dito)
    return next((n for n in nomes if sem_acento_minusculo(n) == igual), None)


async def _o_bairro(
    deps: Dependencias, estado: Mapping[str, Any], escolha: Mapping[str, Any], texto: str
) -> Lido:
    """O bairro, e a rua se veio com ele. So a rua guarda-se, e o bairro continua por dizer."""
    conhecidos = tuple(escolha.get("bairros") or ())
    bairro, resto = bairro_e_resto(texto, conhecidos)
    if bairro not in conhecidos and pode_nao_ser_um_sitio(bairro):
        return dict(escolha), ()  # «vou ao banco» nao e um bairro: a pergunta volta (KAM-598)
    lido = ler(resto) if resto else None
    if lido is not None and (lido.tipo in (NADA, ESPERA, FORA) or (not bairro and pode_nao_ser_um_sitio(resto))):
        resto = ""  # «Cassenda, vou ao banco»
    if not bairro and not resto:
        return dict(escolha), ()
    nova, avisos = await _guardar(
        deps, estado, escolha, bairro=bairro[:MAXIMO_DO_BAIRRO] or None, referencia=resto or None
    )
    if resto and lido is not None and pode_nao_ser_um_sitio(resto) and nova.get("morada_id"):
        nova["duvida"] = True
    return nova, avisos


__all__ = [
    "A_CONFIRMAR",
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
