"""Etapa **variantes**: a combinacao de um produto que se vende por cor, tamanho e parecidos (KAM-389).

So com a `KAMBA_VARIANTES`. O produto nao se compra: compra-se uma combinacao, que tem `sku`, preco e
stock proprios. Pergunta-se **um eixo de cada vez**, e so se oferecem valores que ainda dao uma
combinacao com stock.

```text
«Comprar», ou uma compra escrita    le-se o produto no COM; sem eixos, segue como sempre
falta um eixo                       a pergunta dele; o toque e o `var:{sku}:{eixo}:{valor}`
um eixo com um so valor             diz-se, e nao se pergunta
completa                            a combinacao fica no lugar do produto, e segue a quantidade
```

A escolha a meio vive em `state.variante`, presa ao `sku` do produto e ao prazo do carrinho. **As
combinacoes leem-se outra vez em cada passo**, e quem recusa a que esgotou entretanto e o COM.
"""

from __future__ import annotations

import asyncio
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final

from ...saida import PREFIXO_DE_COMPRAR, TITULO_DE_MAIS
from ...tls.erros import NOT_FOUND, OUT_OF_STOCK, UPSTREAM_DOWN, VALIDATION_ERROR, Fact
from ...validador.render import PREFIXO_DE_VARIANTE
from ...variantes_do_produto import Combinacao, Eixo, Nomeado, Variantes, VariantesPorLer
from .apoio import REPETICOES_DE_UPSTREAM, Dependencias, _aviso_do_erro, _avisos_com, _com_retry, _invocar, _oferta_crua
from .arestas import ARTIGO_EM_FALTA, ARTIGO_RETIRADO, ARTIGO_RETIRADO_SEM_STOCK
from .escolha import _so_fala_do_artigo
from .ficha import tocou_em
from .leitura import nomeia_artigo
from .perguntas import contar, perguntar
from .quantidade import ler_quantidade
from .textos import TEXTOS_DAS_VARIANTES

#: O que cabe numa lista, e quantos vao em cada pagina quando nao cabe: a ultima linha e o «Ver mais».
MAXIMO_NA_LISTA: Final = 10
POR_PAGINA: Final = 9

#: Porque se volta a perguntar um eixo.
ESGOTADO: Final = "esgotado"
INEXISTENTE: Final = "inexistente"


def chave_simples(texto: str) -> str:
    """A forma simples de um nome, a mesma do COM (`chaveSimples` em `produtos/variantes.ts`)."""
    decomposto = unicodedata.normalize("NFKD", texto.replace("½", " 1 2"))
    sem_marcas = "".join(c for c in decomposto if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", sem_marcas.replace("+", " mais").lower()).strip("-")


# ------------------------------------------------------------------ que passo vem a seguir


@dataclass(frozen=True, slots=True)
class Passo:
    """O que fazer com as escolhas: a `combinacao`, a pergunta de um `eixo`, ou nenhum (esgotou tudo)."""

    escolhas: dict[str, str] = field(default_factory=dict)
    combinacao: Combinacao | None = None
    eixo: Eixo | None = None
    valores: tuple[Nomeado, ...] = ()
    motivo: str | None = None


def decidir(v: Variantes, anteriores: Mapping[str, str], novas: Mapping[str, str]) -> Passo:
    """O passo seguinte de um produto com variantes.

    Responder a um eixo por escolher respeita o que ja se escolheu: um valor que nao casa com isso
    recusa-se, e volta a perguntar-se esse eixo. **Trocar** um eixo ja escolhido manda no resto.
    """
    ordem = {e.chave: n for n, e in enumerate(v.eixos)}

    def serve(c: Combinacao, escolhas: Mapping[str, str]) -> bool:
        return all(c.valores[ordem[e]] == valor for e, valor in escolhas.items())

    com_stock = [c for c in v.combinacoes if c.com_stock]
    if not com_stock:
        return Passo()
    troca = any(anteriores.get(e, valor) != valor for e, valor in novas.items())
    antes = {e: valor for e, valor in anteriores.items() if e not in novas}
    escolhas: dict[str, str] = {}
    recusados: set[str] = set()
    motivo: str | None = None
    for e, valor in (*novas.items(), *antes.items()) if troca else (*antes.items(), *novas.items()):
        if e not in ordem:
            continue  # o dono tirou o eixo entretanto
        com_este = {**escolhas, e: valor}
        if any(serve(c, com_este) for c in com_stock):
            escolhas = com_este
            continue
        recusados.add(e)
        if not (troca and e in antes):
            motivo = ESGOTADO if any(serve(c, com_este) for c in v.combinacoes) else INEXISTENTE
    for eixo in v.eixos:
        if eixo.chave in escolhas:
            continue
        ha = {c.valores[ordem[eixo.chave]] for c in com_stock if serve(c, escolhas)}
        valores = tuple(valor for valor in eixo.valores if valor.chave in ha)
        if len(valores) == 1 and eixo.chave not in recusados:
            # Escolhido por nao haver outro. Depois de uma recusa pergunta-se: o cliente pediu outra coisa.
            escolhas[eixo.chave] = valores[0].chave
            continue
        return Passo(escolhas, eixo=eixo, valores=valores, motivo=motivo)
    return Passo(escolhas, combinacao=next(c for c in com_stock if serve(c, escolhas)))


# ------------------------------------------------------------------ o que o texto escolhe

#: Um valor que sozinho numa frase nao se percebe: «m», «xl», «42». «500 ml» e «azul» percebem-se.
_FRACO: Final = re.compile(r"[a-z]{1,3}|\d+(?:-\d+)*|\d{1,2}[a-z]{1,3}")
#: Um tamanho que o produto pode nao ter: responde a pergunta, e nao e um artigo novo.
_TAMANHO: Final = re.compile(r"\d{1,3}|x{0,4}[sl]|\d?x{1,4}[sl]|m")
#: O que se escreve a volta de um valor, alem das palavras de compra.
_A_VOLTA: Final = frozenset("tem teem ha em cor tamanho tam numero n nao esta existe".split())
_COMPRA: Final = re.compile(r"\b(?:quero|queria|comprar|levo|preciso|unidades?|pares?|pecas?)\b")


def _raiz(palavra: str) -> str:
    """Sem plural nem genero: «azuis» e «azul», «pretas» e «preto»."""
    if len(palavra) <= 3 or not palavra.isalpha():
        return palavra
    if palavra.endswith("is"):
        palavra = palavra[:-2] + "l"
    palavra = palavra.removesuffix("s")
    return palavra[:-1] if palavra[-1] in "ao" else palavra


def ler_valores(
    texto: str, eixos: Sequence[Eixo], *, perguntado: str | None = None, nome: str = ""
) -> tuple[dict[str, str], str]:
    """Os valores que o texto escolhe, por eixo, e o texto sem eles.

    Um valor fraco so conta com o nome do eixo antes, ou como resposta a pergunta desse eixo. Uma
    palavra do nome do produto nao escolhe nada, e dois valores do mesmo eixo tambem nao.
    """
    palavras = [p for p in chave_simples(texto).split("-") if p]
    raizes = [_raiz(p) for p in palavras]
    do_nome = {_raiz(p) for p in chave_simples(nome).split("-")}
    achados: list[tuple[int, int, str, str, int]] = []
    for eixo in eixos:
        do_eixo = {_raiz(p) for p in eixo.chave.split("-")} | ({"tam"} if eixo.chave == "tamanho" else set())
        for valor in eixo.valores:
            alvo = [_raiz(p) for p in valor.chave.split("-")]
            for i in range(len(raizes) - len(alvo) + 1):
                if raizes[i : i + len(alvo)] != alvo:
                    continue
                rotulado = bool(do_eixo & set(raizes[max(0, i - 2) : i]))
                forca = 2 if rotulado else 1 if eixo.chave == perguntado else 0
                if not forca and (_FRACO.fullmatch(valor.chave) or set(alvo) <= do_nome):
                    continue
                achados.append((len(alvo), forca, eixo.chave, valor.chave, i))
    # Os mais compridos primeiro («azul marinho» antes de «azul»), e depois os que dizem o eixo.
    achados.sort(key=lambda a: (-a[0], -a[1]))
    usadas: dict[int, tuple[int, int]] = {}
    ditos: dict[str, dict[str, int]] = {}
    for tamanho, forca, eixo_, valor_, i in achados:
        sitio = range(i, i + tamanho)
        if any(usadas.get(p, (tamanho, forca)) != (tamanho, forca) for p in sitio):
            continue
        usadas.update(dict.fromkeys(sitio, (tamanho, forca)))
        do_mesmo = ditos.setdefault(eixo_, {})
        do_mesmo[valor_] = max(forca, do_mesmo.get(valor_, 0))
    escolhas: dict[str, str] = {}
    for eixo_, valores in ditos.items():
        maior = max(valores.values())
        [*fortes] = (valor for valor, forca in valores.items() if forca == maior)
        if len(fortes) == 1:
            escolhas[eixo_] = fortes[0]
    # O mesmo sitio a dizer dois eixos nao escolhe nenhum.
    em = {e: {i for _, _, x, valor, i in achados if x == e and valor == escolhas[e]} for e in escolhas}
    for e in tuple(escolhas):
        if any(em[e] & em[outro] for outro in em if outro != e):
            escolhas.pop(e)
    ficam = set()
    for tamanho, _, eixo_, valor_, i in achados:
        if escolhas.get(eixo_) == valor_:
            ficam.update(range(i, i + tamanho))
    return escolhas, " ".join(p for i, p in enumerate(palavras) if i not in ficam)


def guardada(deps: Dependencias, estado: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """A escolha a meio, ou a ultima feita, dentro do prazo do carrinho."""
    variante = estado.get("variante")
    if deps.variantes is None or not isinstance(variante, Mapping) or not variante.get("sku"):
        return None
    return variante if deps.relogio() - float(variante.get("em") or 0) <= deps.ttl_do_carrinho_s else None


def _eixos_de(variante: Mapping[str, Any]) -> tuple[Eixo, ...]:
    return tuple(
        Eixo(chave, nome, tuple(Nomeado(c, n) for c, n in valores)) for chave, nome, valores in variante["eixos"]
    )


@dataclass(frozen=True, slots=True)
class Resposta:
    """O que uma frase responde a pergunta de um eixo."""

    escolhas: dict[str, str]
    #: O texto sem os valores, para la ler a quantidade.
    resto: str
    #: Um tamanho que o produto nao tem.
    inexistente: bool = False


def respondeu_ao_eixo(deps: Dependencias, estado: Mapping[str, Any], texto: str) -> Resposta | None:
    """O que o texto responde ao «Que tamanho quer?», ou `None` se fala de outra coisa.

    Le-se antes de se ler uma quantidade: «42» e o tamanho, e nao quarenta e duas unidades.
    """
    variante = guardada(deps, estado)
    if variante is None or not variante.get("pergunta") or not texto.strip():
        return None
    perguntado = str(variante["pergunta"])
    eixos = _eixos_de(variante)
    escolhas, resto = ler_valores(texto, eixos, perguntado=perguntado, nome=variante["nome"])
    a_volta = _A_VOLTA | {p for e in eixos for p in e.chave.split("-")}
    palavras = [p for p in resto.split() if p not in a_volta]
    valores = next((e.valores for e in eixos if e.chave == perguntado), ())
    por_achar = [p for p in palavras if _TAMANHO.fullmatch(p)]
    if not _so_fala_do_artigo(" ".join(p for p in palavras if p not in por_achar), variante["nome"]):
        return None
    if escolhas:
        return Resposta(escolhas, resto)
    if por_achar and any(_FRACO.fullmatch(valor.chave) for valor in valores):
        # «quero 2» sao duas unidades, por mais que o produto se venda por numeros.
        return Resposta({}, resto, inexistente=not _COMPRA.search(resto))
    if _COMPRA.search(resto) and ler_quantidade(resto).valor is not None:
        return Resposta({}, resto)
    return None


def curto_a_frente_do_eixo(deps: Dependencias, estado: Mapping[str, Any], texto: str) -> bool:
    """Se uma ou duas palavras soltas, sem pergunta, vem a seguir a pergunta de um eixo."""
    variante = guardada(deps, estado)
    if variante is None or not variante.get("pergunta") or "?" in texto:
        return False
    return 0 < len(chave_simples(texto).split("-")) <= 2 and nomeia_artigo(texto)


def id_da_resposta(estado: Mapping[str, Any], resposta: Resposta) -> str | None:
    """O id do toque que a frase vale, se so escolher o eixo perguntado."""
    variante = estado["variante"]
    if list(resposta.escolhas) != [variante["pergunta"]] or any(p.isdigit() for p in resposta.resto.split()):
        return None
    return f"{PREFIXO_DE_VARIANTE}{variante['sku']}:{variante['pergunta']}:{resposta.escolhas[variante['pergunta']]}"


# ------------------------------------------------------------------ a leitura no COM, e o delta


async def _ler(deps: Dependencias, estado: Mapping[str, Any], sku: str) -> Variantes | None:
    """As variantes, com a repeticao do §6.5. Levanta `VariantesPorLer` se a loja nao responder."""
    for volta in range(REPETICOES_DE_UPSTREAM + 1):
        try:
            return await asyncio.to_thread(
                deps.variantes.ler, tenant_id=estado["tenant_id"], sku=sku, turn_id=estado["turn_id"]
            )
        except VariantesPorLer:
            if volta == REPETICOES_DE_UPSTREAM:
                contar(deps, estado, "variante", "prazo")
                raise
    raise AssertionError("inalcancavel")


def _produto(v: Variantes) -> dict[str, str]:
    return _oferta_crua({"sku": v.sku, "nome": v.nome})


def _lembrar(
    deps: Dependencias, estado: Mapping[str, Any], v: Variantes, passo: Passo
) -> dict[str, Any]:
    """O `state.variante`. A `versao` sobe quando as escolhas mudam."""
    antes = guardada(deps, estado) or {}
    mesmo = antes.get("sku") == v.sku
    versao = int(antes.get("versao") or 0) if mesmo else 0
    if not mesmo or antes.get("escolhas") != passo.escolhas:
        versao += 1
    return {
        "sku": v.sku,
        "nome": v.nome,
        "escolhas": passo.escolhas,
        "pergunta": passo.eixo.chave if passo.eixo else None,
        "escolhido": passo.combinacao.sku if passo.combinacao else None,
        "eixos": [[e.chave, e.nome, [[x.chave, x.nome] for x in e.valores]] for e in v.eixos],
        "versao": versao,
        "em": deps.relogio(),
        "turn_id": estado["turn_id"],
    }


def _perguntar_o_eixo(
    deps: Dependencias,
    estado: Mapping[str, Any],
    v: Variantes,
    passo: Passo,
    *,
    motivo: str | None = None,
    depois_de: str | None = None,
) -> dict[str, Any]:
    """O delta da pergunta de um eixo. O artigo a mostrar e de quem chama."""
    assert passo.eixo is not None
    base = f"{PREFIXO_DE_VARIANTE}{v.sku}:{passo.eixo.chave}:"
    inicio = next((i + 1 for i, x in enumerate(passo.valores) if x.chave == depois_de), 0)
    restam = passo.valores[inicio:] or passo.valores
    pagina = restam if len(restam) <= MAXIMO_NA_LISTA else restam[:POR_PAGINA]
    linhas = [{"id": f"{base}{x.chave}", "nome": x.nome} for x in pagina]
    if len(pagina) < len(restam):
        linhas.append({"id": f"{base}+{pagina[-1].chave}", "nome": TITULO_DE_MAIS})
    ditas = [
        f"{e.nome}: {next(x.nome for x in e.valores if x.chave == passo.escolhas[e.chave])}"
        for e in v.eixos
        if e.chave in passo.escolhas
    ]
    eixo = passo.eixo.nome
    eixo = eixo if eixo.isupper() else eixo[0].lower() + eixo[1:]
    return {
        "draft": {
            "variante": {
                "sku": v.sku,
                "motivo": motivo or passo.motivo,
                "escolhas": " · ".join(ditas),
                "pergunta": TEXTOS_DAS_VARIANTES["qual"].format(eixo=eixo),
                "valores": linhas,
            }
        },
        "variante": _lembrar(deps, estado, v, passo),
        # Um numero a seguir responde a esta pergunta, e nao e a quantidade do artigo de ha pouco.
        "ultima_oferta": None,
    }


async def _escolhida(
    deps: Dependencias, estado: Mapping[str, Any], v: Variantes, passo: Passo
) -> dict[str, Any]:
    """A combinacao no lugar do produto, com o preco e o stock dela: segue-se a quantidade."""
    assert passo.combinacao is not None
    lido = await _com_retry(
        lambda: _invocar(deps, estado, "get_price_stock", {"skus": (passo.combinacao.sku,)})
    )
    if not lido.ok:
        return {"avisos": _avisos_com(estado, _aviso_do_erro(lido)), "variante": _lembrar(deps, estado, v, passo)}
    return {
        "ofertas": tuple(_oferta_crua(l) for l in lido.data["linhas"][:1]),
        "facts": tuple(lido.facts),
        "draft": {"variante": {"completa": True}},
        "variante": _lembrar(deps, estado, v, passo),
    }


async def _seguir(
    deps: Dependencias,
    estado: Mapping[str, Any],
    v: Variantes,
    passo: Passo,
    **como: Any,
) -> dict[str, Any]:
    if passo.combinacao is not None:
        return await _escolhida(deps, estado, v, passo)
    if passo.eixo is None:
        # Nenhuma combinacao tem stock: o `na_compra` oferece outros produtos (KAM-387).
        return {"ofertas": (_produto(v),), "avisos": _avisos_com(estado, OUT_OF_STOCK), "variante": None, "ultima_oferta": None}
    return {"ofertas": (_produto(v),), **_perguntar_o_eixo(deps, estado, v, passo, **como)}


def _por_ler(estado: Mapping[str, Any]) -> dict[str, Any]:
    """O COM nao respondeu: nada se adiciona, e o `cart_build` diz que tente outra vez (KAM-459)."""
    return {"avisos": _avisos_com(estado, UPSTREAM_DOWN)}


async def tocar_no_valor(deps: Dependencias, estado: Mapping[str, Any], toque: str) -> dict[str, Any]:
    """Um toque `var:{sku}:{eixo}:{valor}`, ou a pagina seguinte. Fala sempre do produto do id."""
    sku, eixo, valor = toque.split(":")
    if deps.variantes is None:
        return {"avisos": _avisos_com(estado, ARTIGO_EM_FALTA)}
    antes = guardada(deps, estado)
    escolhas = antes["escolhas"] if antes and antes["sku"] == sku else {}
    try:
        v = await _ler(deps, estado, sku)
    except VariantesPorLer:
        return _por_ler(estado)
    if v is None or not v.eixos:
        # O dono tirou-o da venda, ou deixou de ter variantes: o produto simples mostra-se de novo.
        return await _o_simples(deps, estado, sku)
    mais = valor.startswith("+")
    if mais:
        escolhas = {e: x for e, x in escolhas.items() if e != eixo}
    passo = decidir(v, escolhas, {} if mais else {eixo: valor})
    return await _seguir(deps, estado, v, passo, depois_de=valor[1:] if mais else None)


async def _o_simples(deps: Dependencias, estado: Mapping[str, Any], sku: str) -> dict[str, Any]:
    lido = await _com_retry(lambda: _invocar(deps, estado, "get_price_stock", {"skus": (sku,)}))
    if not lido.ok:
        return {"avisos": _avisos_com(estado, _aviso_do_erro(lido)), "variante": None}
    ofertas = tuple(_oferta_crua(l) for l in lido.data["linhas"][:1])
    return {"ofertas": ofertas, "facts": tuple(lido.facts), "variante": None}


async def responder_ao_eixo(
    deps: Dependencias, estado: Mapping[str, Any], resposta: Resposta
) -> tuple[dict[str, Any] | None, dict[str, str] | None, dict[str, Any]]:
    """`(delta, None, _)`, ou `(None, combinacao, variante)` quando a frase tambem traz a quantidade."""
    antes = estado["variante"]
    try:
        v = await _ler(deps, estado, antes["sku"])
    except VariantesPorLer:
        return _por_ler(estado), None, {}
    if v is None or not v.eixos:
        return await _o_simples(deps, estado, antes["sku"]), None, {}
    passo = decidir(v, antes["escolhas"], resposta.escolhas)
    if passo.combinacao is not None and ler_quantidade(resposta.resto, v.nome).valor is not None:
        return None, _da_combinacao(passo.combinacao), _lembrar(deps, estado, v, passo)
    motivo = INEXISTENTE if resposta.inexistente else None
    return await _seguir(deps, estado, v, passo, motivo=motivo), None, {}


def _da_combinacao(c: Combinacao) -> dict[str, str]:
    return _oferta_crua({"sku": c.sku, "nome": c.nome})


async def a_combinacao(
    deps: Dependencias, estado: Mapping[str, Any], artigo: Mapping[str, Any], texto: str
) -> tuple[Mapping[str, Any], dict[str, Any], dict[str, Any] | None, str]:
    """O que se compra em vez de `artigo`: `(artigo, variante, delta, texto)`.

    Um artigo sem variantes volta tal e qual, e o `delta` e a pergunta do eixo que falta. **Uma
    leitura que falha nao trava uma compra simples**: se afinal tiver variantes, o COM recusa-a.
    """
    sku = str(artigo["sku"])
    antes = guardada(deps, estado)
    if deps.variantes is None or artigo.get("preco_tipo") == "sob_consulta" or (antes and antes.get("escolhido") == sku):
        return artigo, {}, None, texto
    try:
        v = await _ler(deps, estado, sku)
    except VariantesPorLer:
        return artigo, {}, _por_ler(estado) if antes and antes["sku"] == sku else None, texto
    if v is None or not v.eixos or v.sku != sku:
        return artigo, {}, None, texto
    escolhas, resto = ler_valores(texto, v.eixos, nome=v.nome)
    passo = decidir(v, {}, escolhas)
    if passo.combinacao is None:
        return artigo, {}, await _seguir(deps, estado, v, passo), texto
    return _da_combinacao(passo.combinacao), {"variante": _lembrar(deps, estado, v, passo)}, None, resto


async def ao_comprar(deps: Dependencias, estado: Mapping[str, Any], delta: dict[str, Any]) -> dict[str, Any]:
    """O `delta` do `tools_read` de um toque em «Comprar»: com variantes, a pergunta do primeiro eixo."""
    ofertas = tuple(delta.get("ofertas") or ())
    if deps.variantes is None or len(ofertas) != 1 or not tocou_em(estado, PREFIXO_DE_COMPRAR):
        return delta
    try:
        v = await _ler(deps, estado, ofertas[0]["sku"])
    except VariantesPorLer:
        # A lista de quantidades sai, e o toque nela volta a perguntar pelas variantes.
        return delta
    if v is None or not v.eixos or v.sku != ofertas[0]["sku"]:
        return delta
    passo = decidir(v, {}, {})
    if passo.combinacao is not None:
        return {**delta, **await _escolhida(deps, estado, v, passo)}
    return delta if passo.eixo is None else {**delta, **_perguntar_o_eixo(deps, estado, v, passo)}


async def perguntar_outra_vez(
    deps: Dependencias, estado: Mapping[str, Any], delta: dict[str, Any]
) -> dict[str, Any]:
    """O `delta` de uma pesquisa: «verde» sem nenhum verde na loja responde ao «Que cor quer?»."""
    antes = guardada(deps, estado)
    if antes is None:
        return delta
    if delta.get("ofertas"):
        return dict(delta, variante=None)  # o cliente ja fala de outro artigo
    avisos = set(delta.get("avisos") or ()) - set(estado.get("avisos") or ())
    if not antes.get("pergunta") or avisos or estado.get("input_kind") == "interactive":
        return delta
    try:
        v = await _ler(deps, estado, antes["sku"])
    except VariantesPorLer:
        return delta
    if v is None:
        return delta
    passo = decidir(v, antes["escolhas"], {})
    if passo.eixo is None:
        return delta
    pergunta = _perguntar_o_eixo(deps, estado, v, passo, motivo=INEXISTENTE)
    return {**delta, "ofertas": (_produto(v),), **pergunta}


#: O que o COM diz de uma combinacao que deixou de se vender, ou de um produto que passou a te-las.
_RECUSAS: Final = (NOT_FOUND, OUT_OF_STOCK, VALIDATION_ERROR, ARTIGO_RETIRADO, ARTIGO_RETIRADO_SEM_STOCK)


async def outra_combinacao(
    deps: Dependencias, estado: Mapping[str, Any], delta: dict[str, Any]
) -> dict[str, Any]:
    """O `delta` do `cart_build` quando o COM recusou a combinacao: as outras do mesmo produto.

    So sem nenhuma e que se oferecem outros produtos (`na_compra`). Com um carrinho a mostrar, a
    accao da mensagem e a dele. Pedir mais unidades do que ha nao e isto.
    """
    if deps.variantes is None or delta.get("cart") or (delta.get("draft") or {}).get("variante"):
        return delta
    recusadas = [r["sku"] for r in (delta.get("carrinho_do_turno") or {}).get("recusadas") or () if r["aviso"] in _RECUSAS]
    if not recusadas and set(_RECUSAS) & set(delta.get("avisos") or ()):
        recusadas = [o["sku"] for o in delta.get("ofertas") or ()]
    if len(recusadas) != 1:
        return delta
    [sku] = recusadas
    antes = guardada(deps, estado)
    # Uma que ja nao existe nao se le: vai-se pelo produto dela.
    do_produto = antes["sku"] if antes and antes.get("escolhido") == sku else sku
    try:
        v = await _ler(deps, estado, do_produto)
    except VariantesPorLer:
        return delta
    if v is None or not v.eixos:
        return delta
    era = next((c for c in v.combinacoes if c.sku == sku), None)
    if era is not None and era.com_stock:
        return delta
    if era is not None:
        escolhas = dict(zip((e.chave for e in v.eixos), era.valores, strict=True))
    else:
        escolhas = dict(antes["escolhas"]) if antes and antes["sku"] == v.sku else {}
    passo = decidir(v, escolhas, {})
    if passo.eixo is None:
        return delta
    pergunta = _perguntar_o_eixo(deps, estado, v, passo)
    pergunta["draft"]["variante"]["motivo"] = None  # a recusa do COM ja o disse
    return {**delta, **pergunta}


def e_um_valor(prefixo: str, valor: str) -> bool:
    """Se o toque escolhe um valor de um eixo. O `var:{sku}` antigo mostra o artigo, e nao e isto."""
    return prefixo == PREFIXO_DE_VARIANTE and ":" in valor


def com_a_escolha_de_agora(estado: Mapping[str, Any], delta: dict[str, Any]) -> dict[str, Any]:
    """O `delta` do `cart_build` sem a escolha de um produto de que o cliente ja nao fala."""
    antes = estado.get("variante")
    ofertas = {o["sku"] for o in delta.get("ofertas") or ()}
    if not antes or "variante" in delta or not ofertas or ofertas & {antes.get("sku"), antes.get("escolhido")}:
        return delta
    return dict(delta, variante=None)


# ------------------------------------------------------------------ o que o `compose` escreve


def pergunta_do_turno(estado: Mapping[str, Any]) -> Mapping[str, Any]:
    """O `draft["variante"]` deste turno; vazio e nada."""
    rascunho = estado.get("draft")
    return (rascunho.get("variante") or {}) if isinstance(rascunho, Mapping) else {}


def quer_a_quantidade(estado: Mapping[str, Any]) -> bool:
    """Se o que falta e a quantidade: tocou no «Comprar», ou acabou de escolher a combinacao."""
    return tocou_em(estado, PREFIXO_DE_COMPRAR) or bool(pergunta_do_turno(estado).get("completa"))


def blocos_da_variante(variante: Mapping[str, Any]) -> tuple[list[dict[str, Any]], tuple[Fact, ...]]:
    """A pergunta de um eixo, e os *facts* do que o dono escreveu, que pode levar algarismos."""
    if variante.get("completa"):
        return [{"type": "text", "text": TEXTOS_DAS_VARIANTES["so_desta"]}], ()
    lido_em = datetime.now(UTC).isoformat()
    facts = tuple(
        Fact(f"variante:{parte}", "store_line", variante[parte], lido_em, sku=variante["sku"])
        for parte in ("escolhas", "pergunta")
        if variante[parte]
    )
    motivo = variante.get("motivo")
    return [
        *([{"type": "text", "text": TEXTOS_DAS_VARIANTES[motivo]}] if motivo else []),
        {"type": "linhas_da_loja", "fact_ids": [f.fact_id for f in facts]},
        perguntar("variante", opcoes="variante", valores=variante["valores"]),
    ], facts


__all__ = [
    "Resposta",
    "a_combinacao",
    "ao_comprar",
    "blocos_da_variante",
    "chave_simples",
    "com_a_escolha_de_agora",
    "curto_a_frente_do_eixo",
    "decidir",
    "e_um_valor",
    "guardada",
    "id_da_resposta",
    "ler_valores",
    "outra_combinacao",
    "pergunta_do_turno",
    "perguntar_outra_vez",
    "quer_a_quantidade",
    "respondeu_ao_eixo",
    "responder_ao_eixo",
    "tocar_no_valor",
]
