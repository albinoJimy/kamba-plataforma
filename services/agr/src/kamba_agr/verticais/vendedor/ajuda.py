"""Etapa **ajuda**: o que se oferece quando a pesquisa nao da nada, ou so da artigos esgotados (KAM-387).

So com a `KAMBA_AJUDA_NA_PESQUISA`. Uma lista, cuja ultima linha e sempre o colega:

```text
nada encontrado          ate tres categorias da loja
artigo sem stock         ate tres alternativas da mesma categoria, ou as categorias se nao as ha
nem uma coisa nem outra  o de sempre
«o que vendem?»          todas as categorias da loja; com uma so, os artigos dela (KAM-670). Um artigo a
                         que a loja escreveu o tipo conta por ele, e nao pela categoria (KAM-668)
```

O que se oferece viaja no `draft["ajuda"]`, que e so deste turno. **Uma leitura que falha nao tira a
resposta**: sai a de sempre.
"""

from __future__ import annotations

import re
import time
from collections.abc import Mapping, Sequence
from typing import Any, Final

from kamba_core.idx.ajuda import (
    CODIGO_MARCADO,
    codigos_de_barras,
    marcar_codigos,
    referencias,
    so_uma_referencia,
    tipo_da_loja,
)

from ... import guardas
from ...saida import PREFIXO_DE_DETALHES, PREFIXO_DE_MAIS, TITULOS, id_da_categoria, titulo_da_categoria
from ...tls.erros import NOT_FOUND, OUT_OF_STOCK
from ...tls.idx import FILTRO_DA_REFERENCIA, FILTRO_DAS_ALTERNATIVAS, FILTRO_DAS_CATEGORIAS, TODAS_AS_CATEGORIAS
from ...validador.render import Oferta, sku_cabe_no_id
from .apoio import Dependencias, _botao_do_turno, _invocar, _oferta_crua, com_codigos
from .arestas import ARTIGO_RETIRADO_SEM_STOCK, TERMO_DESCONHECIDO
from .ficha import tocou_em
from .leitura import _SEM_ARTIGO, _texto_a_tratar, _texto_do_turno, nomeia_artigo, sem_acento_minusculo
from .pagamento import declarou_pagamento, fala_de_pagar
from .perguntas import perguntar
from .quantidade import ler_quantidade
from .textos import BOTAO_HUMANO, TEXTOS_DA_AJUDA

#: Passado isto a procurar alternativas, ja nao se le o preco delas: sai a resposta de sempre. *Proposta*.
PRAZO_DA_AJUDA_S: Final = 1.5

#: Um tipo com o nome de uma saida («Falar com um colega») lia-se como ela.
_DAS_SAIDAS: Final = frozenset(t.casefold() for t in TITULOS.values())

#: O que quer dizer «a loja nao tem isso». Uma falha nossa, ou uma pergunta por responder, nao e.
_NAO_HA: frozenset[str] = frozenset((NOT_FOUND, TERMO_DESCONHECIDO))


async def escreveu_uma_referencia(
    deps: Dependencias, estado: Mapping[str, Any], texto: str, intencao: str | None = None
) -> bool:
    """Se a mensagem da a referencia de um artigo **que a loja tem**.

    So a forma nao chega: um codigo de pagamento, uma hora e um telefone tambem a tem, e o cliente ouvia
    que «esse artigo» nao existe. `pagamento_estado` e o que as regras leem na palavra «referência»: cede
    se o cliente nao falar de pagar.
    """
    if not deps.ajuda_na_pesquisa or estado.get("input_kind") == "interactive":
        return False
    pela_palavra = intencao == "pagamento_estado" and not declarou_pagamento(texto) and not fala_de_pagar(texto)
    # «2 5601234567892» e uma compra, e segue para ela.
    codigo = deps.codigo_do_artigo and quantas_do_codigo(texto) == 1
    sozinha = intencao is None and (so_uma_referencia(texto) or codigo)
    if not (referencias(texto) or codigo if pela_palavra else sozinha):
        return False
    lido = await _invocar(
        deps, estado, "search_catalog", {"query": _query(texto), "filtros": {FILTRO_DA_REFERENCIA: "texto"}}
    )
    return lido.ok and bool(lido.data.get("candidatos"))


#: O que se escreve a volta de um codigo para o procurar, alem do `_SEM_ARTIGO`.
_A_VOLTA_DO_CODIGO: Final = frozenset("tem teem ha codigo codigos barras ref referencia ean numero procuro ver boa bom dia tarde noite ola".split())


def quantas_do_codigo(texto: str) -> int | None:
    """Quantas unidades pede uma mensagem que so traz um codigo de barras; `None` se conta outra coisa.

    «o … veio rasgado» conta outra coisa. Sem quantidade, ou com uma por perguntar, e uma: mostra-se.
    """
    lido = marcar_codigos(texto)
    so_ele = bool(codigos_de_barras(texto)) and all(
        p.isdigit() or re.fullmatch(r"x\d+|\d+x", p) or p.startswith(CODIGO_MARCADO) or p in _SEM_ARTIGO | _A_VOLTA_DO_CODIGO
        for p in re.findall(r"\w+", sem_acento_minusculo(lido))
    )
    return (ler_quantidade(lido).valor or 1) if so_ele else None


def _query(texto: str) -> str:
    from .pesquisa import _query_de

    return _query_de(texto)


def _so_nao_ha(estado: Mapping[str, Any], delta: Mapping[str, Any]) -> bool:
    """Se a pesquisa deste no correu bem e nao achou nada."""
    if delta.get("ofertas"):
        return False
    novos = set(delta.get("avisos") or ()) - set(estado.get("avisos") or ())
    return novos <= _NAO_HA


async def _categorias(deps: Dependencias, estado: Mapping[str, Any]) -> tuple[str, ...]:
    lido = await _invocar(
        deps,
        estado,
        "search_catalog",
        {"query": _query(_texto_a_tratar(estado)), "filtros": {FILTRO_DAS_CATEGORIAS: "loja"}},
    )
    return _conhecidas(deps, lido)


async def categorias_a_venda(deps: Dependencias, estado: Mapping[str, Any]) -> tuple[str, ...]:
    """Tudo o que a loja tem por vender, por categoria (KAM-670); vazio sem nenhuma, ou se nao se leram."""
    pedido = {"query": "produtos", "filtros": {FILTRO_DAS_CATEGORIAS: TODAS_AS_CATEGORIAS}}
    return _conhecidas(deps, await _invocar(deps, estado, "search_catalog", pedido))


def _conhecidas(deps: Dependencias, lido: Any) -> tuple[str, ...]:
    if not lido.ok:
        return ()
    return tuple(c for c in lido.data.get("categorias") or () if _serve(deps, c))


def _serve(deps: Dependencias, categoria: str) -> bool:
    """Um tipo escreveu-o a loja, e passa pela guarda de saida como a ficha: «Em promoção» nao e um tipo de artigo."""
    titulo = titulo_da_categoria(categoria)
    tipo = tipo_da_loja(categoria)
    if titulo is None or tipo is None:
        return titulo is not None
    return titulo.casefold() not in _DAS_SAIDAS and (
        guardas.veredicto_de_saida(tipo, dominios_permitidos=deps.dominios_permitidos) == "ok"
    )


async def com_categorias(
    deps: Dependencias, estado: Mapping[str, Any], delta: dict[str, Any]
) -> dict[str, Any]:
    """O `delta` de uma pesquisa sem resultados, com as categorias da loja se as houver."""
    if not deps.ajuda_na_pesquisa or delta.get("draft") or not _so_nao_ha(estado, delta):
        return delta
    escrito = _texto_do_turno(estado)
    if escrito and not nomeia_artigo(com_codigos(deps, escrito)):
        return delta  # «quero esse» nao procurou nada
    categorias = await _categorias(deps, estado)
    return dict(delta, draft={"ajuda": {"categorias": categorias}}) if categorias else delta


def _mostra_se(oferta: Mapping[str, Any]) -> bool:
    """Um nome que a guarda de saida recusa («Blusa 5000 Kz») calava a resposta inteira."""
    try:
        Oferta(sku=oferta["sku"], nome=oferta["nome"], preco_tipo=oferta["preco_tipo"])
    except ValueError:
        return False
    return True


async def com_o_preco_de_agora(
    deps: Dependencias, estado: Mapping[str, Any], candidatas: Mapping[str, Mapping[str, Any]], inicio: float
) -> tuple[tuple[Any, ...], tuple[Any, ...]] | None:
    """`(ofertas, facts)` das candidatas que ainda se vendem, ou `None` sem nenhuma, ou sem tempo."""
    candidatas = {sku: c for sku, c in candidatas.items() if sku_cabe_no_id(sku)}
    if not candidatas or time.monotonic() - inicio > PRAZO_DA_AJUDA_S:
        return None
    # O preco e o stock de agora: a que esgotou entretanto nao se oferece.
    precos = await _invocar(deps, estado, "get_price_stock", {"skus": tuple(candidatas)})
    if not precos.ok:
        return None
    com_preco = {f.sku for f in precos.facts if f.kind == "price"}
    sem_stock = {f.sku for f in precos.facts if f.kind == "stock" and not f.value}
    ofertas = []
    for linha in precos.data.get("linhas") or ():
        sku = str(linha["sku"])
        ditos = {campo: valor for campo, valor in linha.items() if valor not in (None, "")}
        oferta = _oferta_crua({**candidatas[sku], **ditos})
        oferta.pop("media_ref", None)
        if sku not in sem_stock and _mostra_se(oferta) and (sku in com_preco or oferta["preco_tipo"] == "sob_consulta"):
            ofertas.append(oferta)
    if not ofertas:
        return None
    skus = {o["sku"] for o in ofertas}
    return tuple(ofertas), tuple(f for f in precos.facts if f.sku in skus)


async def _em_vez_de(
    deps: Dependencias, estado: Mapping[str, Any], esgotado: Mapping[str, Any]
) -> tuple[dict[str, Any], tuple[Any, ...], tuple[Any, ...]] | None:
    """`(ajuda, ofertas, facts)` em vez de um artigo esgotado, ou `None` sem nada a oferecer."""
    inicio = time.monotonic()
    lido = await _invocar(
        deps,
        estado,
        "search_catalog",
        {
            "query": _query(str(esgotado.get("nome") or "") or str(esgotado["sku"])),
            "filtros": {FILTRO_DAS_ALTERNATIVAS: str(esgotado["sku"])},
        },
    )
    if not lido.ok:
        return None
    candidatas = {
        str(c["sku"]): c for c in lido.data.get("candidatos") or () if sku_cabe_no_id(str(c["sku"]))
    }
    if not candidatas:
        categorias = _conhecidas(deps, lido)
        return ({"categorias": categorias}, (), ()) if categorias else None
    achado = await com_o_preco_de_agora(deps, estado, candidatas, inicio)
    if achado is None:
        return None
    ofertas, facts = achado
    return {"alternativas": tuple(o["sku"] for o in ofertas)}, ofertas, facts


async def com_alternativas(
    deps: Dependencias, estado: Mapping[str, Any], delta: dict[str, Any]
) -> dict[str, Any]:
    """O `delta` do `tools_read`, com o que ha em vez de artigos **todos** esgotados."""
    ofertas = tuple(delta.get("ofertas") or ())
    if not deps.ajuda_na_pesquisa or not ofertas or tocou_em(estado, PREFIXO_DE_DETALHES):
        return delta
    if delta.get("paginacao", estado.get("paginacao")):
        return delta  # ha mais por mostrar, e o «ver mais» leva la
    esgotados = {f.sku for f in delta.get("facts") or () if f.kind == "stock" and not f.value}
    if any(o["sku"] not in esgotados or o["preco_tipo"] == "sob_consulta" for o in ofertas):
        return delta
    achado = await _em_vez_de(deps, estado, ofertas[0])
    if achado is None:
        return delta
    ajuda, outras, facts = achado
    return {
        **delta,
        "ofertas": (*ofertas, *outras),
        "facts": (*delta["facts"], *facts),
        "draft": {"ajuda": ajuda},
    }


async def na_compra(
    deps: Dependencias, estado: Mapping[str, Any], delta: dict[str, Any]
) -> dict[str, Any]:
    """O `delta` do `cart_build`: um artigo que a loja nao tem, ou de que nao resta nenhum.

    Com um carrinho a mostrar, a accao da mensagem e a dele. Pedir mais unidades do que ha tambem
    nao e isto: a resposta certa e um numero mais pequeno.
    """
    if not deps.ajuda_na_pesquisa or delta.get("cart"):
        return delta
    do_turno = delta.get("carrinho_do_turno")
    if do_turno is None and NOT_FOUND in (delta.get("avisos") or ()):
        return await com_categorias(deps, estado, delta)
    faltou = [
        r["sku"]
        for r in (do_turno or {}).get("recusadas") or ()
        if r["aviso"] in (OUT_OF_STOCK, ARTIGO_RETIRADO_SEM_STOCK)
    ]
    ofertas = tuple(delta.get("ofertas") or ())
    if do_turno is None and OUT_OF_STOCK in (delta.get("avisos") or ()):
        faltou = [o["sku"] for o in ofertas]
    esgotado = next((o for o in ofertas if faltou and o["sku"] == faltou[0]), None)
    if esgotado is None:
        return delta
    lido = await _invocar(deps, estado, "get_price_stock", {"skus": (esgotado["sku"],)})
    if not lido.ok or not any(f.kind == "stock" and not f.value for f in lido.facts):
        return delta
    achado = await _em_vez_de(deps, estado, esgotado)
    if achado is None:
        return delta
    ajuda, outras, facts = achado
    ja_estao = {o["sku"] for o in ofertas}
    outras = tuple(o for o in outras if o["sku"] not in ja_estao)
    if "alternativas" in ajuda:
        ajuda = {"alternativas": tuple(o["sku"] for o in outras)}
        if not outras:
            return delta
    return {
        **delta,
        "ofertas": (*ofertas, *outras),
        "facts": (*(delta.get("facts") or ()), *lido.facts, *facts),
        "draft": {"ajuda": ajuda},
        # Nao resta nenhum: um numero a seguir ja nao e deste artigo.
        "ultima_oferta": None,
    }


def ajuda_do_turno(estado: Mapping[str, Any]) -> Mapping[str, Any]:
    """O que ha a oferecer neste turno: `alternativas` ou `categorias`; vazio e nada."""
    rascunho = estado.get("draft")
    return (rascunho.get("ajuda") or {}) if isinstance(rascunho, Mapping) else {}


def pergunta_pela_loja(categorias: Sequence[str]) -> dict[str, Any]:
    """O `delta` de quem pergunta o que se vende: nao procurou nada, e por isso nada lhe faltou (KAM-670)."""
    return {"ofertas": (), "draft": {"ajuda": {"categorias": tuple(categorias), "da_loja": True}}}


def lista_da_ajuda(ajuda: Mapping[str, Any]) -> dict[str, Any]:
    """A pergunta: as alternativas com o preco, ou as categorias, e o colega no fim."""
    if ajuda.get("alternativas"):
        return perguntar("resultados", opcoes="opt", skus=list(ajuda["alternativas"]), saidas=(BOTAO_HUMANO,))
    ids = tuple(id_da_categoria(c) for c in ajuda["categorias"])
    return perguntar("categorias", ids=ids, saidas=(BOTAO_HUMANO,))


def frase_das_categorias(ofertas: Sequence[Any]) -> str:
    """Com um esgotado a vista fala-se de outros produtos; sem nada, de escrever de outra maneira."""
    return TEXTOS_DA_AJUDA["categorias_sem_stock" if ofertas else "categorias"]


def anuncia_os_resultados(
    deps: Dependencias, estado: Mapping[str, Any], ofertas: Sequence[Any], avisos: Sequence[str]
) -> bool:
    """Se a lista de uma pesquisa leva a frase que a apresenta.

    Um aviso ja diz o que e a lista, e uma pagina seguinte e a mesma lista.
    """
    return (
        deps.ajuda_na_pesquisa
        and len(ofertas) >= 2
        and not avisos
        and not ajuda_do_turno(estado)
        and estado.get("intent") in ("produto", "preco_stock", "comprar")
        and not _botao_do_turno(estado).startswith(PREFIXO_DE_MAIS)
    )


__all__ = [
    "ajuda_do_turno",
    "anuncia_os_resultados",
    "categorias_a_venda",
    "com_alternativas",
    "com_categorias",
    "com_o_preco_de_agora",
    "escreveu_uma_referencia",
    "frase_das_categorias",
    "lista_da_ajuda",
    "na_compra",
    "pergunta_pela_loja",
]
