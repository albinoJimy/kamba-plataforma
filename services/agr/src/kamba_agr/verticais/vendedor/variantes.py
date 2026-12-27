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
from .perguntas import contar, perguntar
from .quantidade import UNIDADES_DE_VENDA, ler_quantidade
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


def decidir(
    v: Variantes,
    anteriores: Mapping[str, str],
    novas: Mapping[str, str],
    por_dizer: frozenset[str] = frozenset(),
) -> Passo:
    """O passo seguinte de um produto com variantes.

    Responder a um eixo por escolher respeita o que ja se escolheu: um valor que nao casa com isso
    recusa-se, e volta a perguntar-se esse eixo. **Trocar** um eixo ja escolhido manda no resto.
    Um eixo `por_dizer` pergunta-se, mesmo que so lhe reste um valor.
    """
    ordem = {e.chave: n for n, e in enumerate(v.eixos)}

    def serve(c: Combinacao, escolhas: Mapping[str, str]) -> bool:
        return all(c.valores[ordem[e]] == valor for e, valor in escolhas.items())

    com_stock = [c for c in v.combinacoes if c.com_stock]
    if not com_stock:
        return Passo()
    troca = any(anteriores.get(e, valor) != valor for e, valor in novas.items())
    antes = {e: valor for e, valor in anteriores.items() if e not in novas and e not in por_dizer}
    escolhas: dict[str, str] = {}
    recusados = set(por_dizer)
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
#: Um tamanho, tambem o que o produto nao tem: responde a pergunta, e nao e uma quantidade.
_TAMANHO: Final = re.compile(r"\d{1,3}|x{0,4}[sl]|\d?x{1,4}[sl]|m")
#: As cores que se pedem pelo nome. Uma que o produto nao tem recusa-se, em vez de se ir a pesquisa.
_CORES: Final = frozenset(
    "azul pret branc verde vermelh encarnad amarel ros rox lilas cinzent cinz castanh laranj beg dourad pratead creme bordo".split()
)
#: Entre o nome do eixo, ou a cor, e o valor: «tamanho e o 42», «preto, numero 42».
_LIGA: Final = frozenset("o a os as e de do da n numero em tamanho tam cor".split())
#: O que nega um valor que venha ate tres palavras depois: «nao quero o preto», «sem ser azul».
_NEGA: Final = frozenset("nao sem menos excepto exceto nem".split())
_HA: Final = frozenset("tem teem ha existe".split())
#: Um numero logo a seguir e quantos quer: «quero 12».
_VERBOS: Final = frozenset("quero queria comprar levo preciso sao mais dou da-me".split())
#: O que se escreve a volta de um valor, alem das palavras de compra.
_A_VOLTA: Final = _LIGA | _NEGA | _HA | frozenset("esta ser mas que qualquer tanto faz".split())
#: Respostas que nao dizem o valor. Repete-se a pergunta, em vez de se ir a pesquisa.
_SEM_VALOR: Final = re.compile(r"\W*(?:sim|ok|okay|quero|queria|levo|pode ser|qualquer|tanto faz)\b", re.IGNORECASE)


def _raiz(palavra: str) -> str:
    """Sem plural nem genero: «azuis» e «azul», «pretas» e «preto»."""
    if len(palavra) <= 3 or not palavra.isalpha():
        return palavra
    if palavra.endswith("is"):
        palavra = palavra[:-2] + "l"
    palavra = palavra.removesuffix("s")
    return palavra[:-1] if palavra[-1] in "ao" else palavra


@dataclass(frozen=True, slots=True)
class Lido:
    """O que um texto escolhe. Uma chave que o eixo nao tem e o que o cliente pediu e nao ha."""

    escolhas: dict[str, str] = field(default_factory=dict)
    #: O texto sem os valores, para la ler a quantidade.
    resto: str = ""
    #: Os eixos de que se falou sem escolher: «o preto nao», «M ou L». Perguntam-se.
    por_dizer: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class _Achado:
    eixo: str
    valor: str
    sitio: range
    #: 2 com o nome do eixo antes, 1 em resposta a pergunta dele, 0 nos outros casos.
    forca: int


def ler_valores(
    texto: str, eixos: Sequence[Eixo], *, perguntado: str | None = None, nome: str = ""
) -> Lido:
    """Os valores que o texto escolhe, por eixo.

    **O numero antes da cor e quantos, e o de depois e o tamanho**: «2 azuis 42». Um valor fraco so
    conta com o nome do eixo antes, em resposta a pergunta dele, ou encostado a outro valor ou ao nome
    do produto. Uma palavra do nome do produto nao escolhe nada.
    """
    palavras: list[str] = []
    frase: list[int] = []
    for n, parte in enumerate(re.split(r"[;!?\n]+|[.,](?!\d)", texto)):
        novas = [p for p in chave_simples(parte).split("-") if p]
        palavras += novas
        frase += [n] * len(novas)
    raizes = [_raiz(p) for p in palavras]
    do_nome = {_raiz(p) for p in chave_simples(nome).split("-")}

    def fraco(valor: Nomeado) -> bool:
        return bool(_FRACO.fullmatch(valor.chave))

    def sitios(valor: Nomeado) -> list[range]:
        alvo = [_raiz(p) for p in valor.chave.split("-")]
        todos = (range(i, i + len(alvo)) for i in range(len(raizes) - len(alvo) + 1))
        return [s for s in todos if raizes[s.start : s.stop] == alvo and frase[s.start] == frase[s.stop - 1]]

    fortes = {i for e in eixos for v in e.valores if not fraco(v) for s in sitios(v) for i in s}
    fortes |= {i for i, r in enumerate(raizes) if r in _CORES}

    def rotulo(i: int, eixo: Eixo) -> range:
        """O nome do eixo antes do valor, ate ele; vazio sem nome."""
        fim = i
        do_eixo = {_raiz(p) for p in eixo.chave.split("-")} | ({"tam"} if eixo.chave == "tamanho" else set())
        while i > 0:
            i -= 1
            if raizes[i] in do_eixo:
                return range(i, fim)
            if palavras[i] not in _LIGA:
                break
        return range(0)

    def encostado(sitio: range) -> bool:
        antes = sitio.start - 1
        while antes > 0 and palavras[antes] in _LIGA:
            antes -= 1
        if antes >= 0 and (antes in fortes or raizes[antes] in do_nome):
            return True
        return sitio.stop in fortes and len(palavras[sitio.start]) + (not palavras[sitio.start].isdigit()) > 1

    def quantos(sitio: range) -> bool:
        return palavras[sitio.stop - 1].isdigit() and sitio.stop < len(palavras) and palavras[sitio.stop] in UNIDADES_DE_VENDA

    def forca(sitio: range, eixo: Eixo, e_fraco: bool) -> int | None:
        if rotulo(sitio.start, eixo):
            return 2
        if e_fraco and quantos(sitio):
            return None
        if eixo.chave == perguntado:
            return 1
        if e_fraco:
            return 0 if encostado(sitio) else None
        return None if {raizes[i] for i in sitio} <= do_nome else 0

    achados = [
        _Achado(eixo.chave, valor.chave, sitio, quanta)
        for eixo in eixos
        for valor in eixo.valores
        for sitio in sitios(valor)
        if (quanta := forca(sitio, eixo, fraco(valor))) is not None
    ]
    ditas = {i for a in achados for i in a.sitio}
    for eixo in eixos:
        # O que o cliente pede e o eixo nao tem.
        de_cor, com_fracos = eixo.chave in ("cor", "cores"), [v.chave for v in eixo.valores if fraco(v)]
        for i, palavra in enumerate(palavras):
            sitio = range(i, i + 1)
            if i in ditas or (raizes[i] in do_nome and not rotulo(i, eixo)):
                continue
            if de_cor and raizes[i] in _CORES:
                achados.append(_Achado(eixo.chave, palavra, sitio, 0))
            elif com_fracos and _TAMANHO.fullmatch(palavra) and (quanta := forca(sitio, eixo, True)) is not None:
                parecido = len(palavra) > 1 or not palavra.isdigit() or any(len(c) == 1 and c.isdigit() for c in com_fracos)
                if parecido and (quanta == 2 or i == 0 or palavras[i - 1] not in _VERBOS):
                    achados.append(_Achado(eixo.chave, palavra, sitio, quanta))

    # Os mais compridos primeiro («azul marinho» antes de «azul»), e depois os que dizem o eixo.
    achados.sort(key=lambda a: (-len(a.sitio), -a.forca))
    usadas: dict[int, tuple[int, int]] = {}
    ditos: dict[str, dict[str, int]] = {}
    negados: set[str] = set()
    ficam: dict[tuple[str, str], set[int]] = {}
    for a in achados:
        peso = (len(a.sitio), a.forca)
        if any(usadas.get(p, peso) != peso for p in a.sitio):
            continue
        usadas.update(dict.fromkeys(a.sitio, peso))
        if _negado(palavras, frase, a.sitio):
            negados.add(a.eixo)
            continue
        do_mesmo = ditos.setdefault(a.eixo, {})
        do_mesmo[a.valor] = max(a.forca, do_mesmo.get(a.valor, 0))
        ficam.setdefault((a.eixo, a.valor), set()).update(a.sitio)
    escolhas: dict[str, str] = {}
    for eixo in eixos:
        valores = ditos.get(eixo.chave, {})
        maior = max(valores.values(), default=0)
        fortes_ = [valor for valor, quanta in valores.items() if quanta == maior]
        if len(fortes_) == 1:
            escolhas[eixo.chave] = fortes_[0]
    # O mesmo sitio a dizer dois eixos nao escolhe nenhum.
    em = {e: ficam[(e, valor)] for e, valor in escolhas.items()}
    for e in tuple(escolhas):
        if any(em[e] & em[outro] for outro in em if outro != e):
            escolhas.pop(e)
    # Um numero que perdeu para outro valor do mesmo eixo e quantos: «3 do tamanho 4».
    for eixo_, valor in escolhas.items():
        for outro, sitio in ficam.items():
            if outro[0] == eixo_ and outro[1] != valor:
                for i in sitio:
                    if palavras[i].isdigit():
                        usadas.pop(i, None)
    # Sem o nome do eixo tambem: em «tamanho 4, 3 unidades» o que fica e «3 unidades».
    dos_eixos = {i for a in achados for e in eixos if e.chave == a.eixo for i in rotulo(a.sitio.start, e)}
    return Lido(
        escolhas,
        " ".join(p for i, p in enumerate(palavras) if i not in usadas and i not in dos_eixos),
        frozenset((negados | set(ditos)) - set(escolhas)),
    )


def _negado(palavras: Sequence[str], frase: Sequence[int], sitio: range) -> bool:
    """«nao quero o preto», «sem ser azul» e «preto nao»; e nao «nao tem em azul?» nem «nao, o preto»."""
    esta = frase[sitio.start]
    for i in range(max(0, sitio.start - 3), sitio.start):
        if frase[i] == esta and palavras[i] in _NEGA and palavras[i + 1] not in _HA:
            return True
    return sitio.stop < len(palavras) and frase[sitio.stop] == esta and palavras[sitio.stop] == "nao"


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


def respondeu_ao_eixo(deps: Dependencias, estado: Mapping[str, Any], texto: str) -> Lido | None:
    """O que o texto responde ao «Que tamanho quer?», ou `None` se fala de outra coisa.

    Le-se antes de se ler uma quantidade: «42» e o tamanho, e nao quarenta e duas unidades. Sem
    escolhas nem `por_dizer` e um «sim» ou um «quero 2»: so valem com a pergunta a vista.
    """
    variante = guardada(deps, estado)
    if variante is None or not variante.get("pergunta") or not texto.strip():
        return None
    eixos = _eixos_de(variante)
    lido = ler_valores(texto, eixos, perguntado=str(variante["pergunta"]), nome=variante["nome"])
    a_volta = _A_VOLTA | {p for e in eixos for p in e.chave.split("-")}
    palavras = " ".join(p for p in lido.resto.split() if p not in a_volta and not p.isdigit())
    if not _so_fala_do_artigo(palavras, variante["nome"]):
        return None
    if lido.escolhas or lido.por_dizer:
        return lido
    sem_valor = _SEM_VALOR.match(texto) or ler_quantidade(lido.resto).valor is not None
    return lido if sem_valor and "?" not in texto else None


def id_da_resposta(estado: Mapping[str, Any], lido: Lido) -> str | None:
    """O id do toque que a frase vale, se so escolher o eixo perguntado."""
    variante = estado["variante"]
    perguntado = variante["pergunta"]
    if list(lido.escolhas) != [perguntado] or lido.por_dizer or any(p.isdigit() for p in lido.resto.split()):
        return None
    return f"{PREFIXO_DE_VARIANTE}{variante['sku']}:{perguntado}:{lido.escolhas[perguntado]}"


# ------------------------------------------------------------------ a leitura no COM, e o delta


async def _ler(
    deps: Dependencias, estado: Mapping[str, Any], sku: str, *, repeticoes: int = REPETICOES_DE_UPSTREAM
) -> Variantes | None:
    """As variantes, com a repeticao do §6.5. Levanta `VariantesPorLer` se a loja nao responder."""
    for volta in range(repeticoes + 1):
        try:
            return await asyncio.to_thread(
                deps.variantes.ler, tenant_id=estado["tenant_id"], sku=sku, turn_id=estado["turn_id"]
            )
        except VariantesPorLer:
            if volta == repeticoes:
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
                "motivo": passo.motivo,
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
    deps: Dependencias, estado: Mapping[str, Any], lido: Lido
) -> tuple[dict[str, Any] | None, dict[str, str] | None, dict[str, Any]]:
    """`(delta, None, _)`, ou `(None, combinacao, variante)` quando a frase tambem traz a quantidade."""
    antes = estado["variante"]
    try:
        v = await _ler(deps, estado, antes["sku"])
    except VariantesPorLer:
        return _por_ler(estado), None, {}
    if v is None or not v.eixos:
        return await _o_simples(deps, estado, antes["sku"]), None, {}
    passo = decidir(v, antes["escolhas"], lido.escolhas, lido.por_dizer)
    if passo.combinacao is not None and ler_quantidade(lido.resto, v.nome, resposta=True).valor is not None:
        return None, _da_combinacao(passo.combinacao), {"variante": _lembrar(deps, estado, v, passo)}
    return await _seguir(deps, estado, v, passo), None, {}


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
        # Sem repetir: um artigo simples nao paga duas esperas por uma leitura de que nao precisa.
        v = await _ler(deps, estado, sku, repeticoes=REPETICOES_DE_UPSTREAM if antes and antes["sku"] == sku else 0)
    except VariantesPorLer:
        return artigo, {}, _por_ler(estado) if antes and antes["sku"] == sku else None, texto
    if v is None or not v.eixos or v.sku != sku:
        return artigo, {}, None, texto
    lido = ler_valores(texto, v.eixos, nome=v.nome)
    passo = decidir(v, {}, lido.escolhas, lido.por_dizer)
    if passo.combinacao is None:
        return artigo, {}, await _seguir(deps, estado, v, passo), texto
    return _da_combinacao(passo.combinacao), {"variante": _lembrar(deps, estado, v, passo)}, None, lido.resto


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
    """O `delta` de uma compra ou de uma pesquisa sem a escolha de um produto de que o cliente ja nao fala."""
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
    "Lido",
    "a_combinacao",
    "ao_comprar",
    "blocos_da_variante",
    "chave_simples",
    "com_a_escolha_de_agora",
    "decidir",
    "e_um_valor",
    "guardada",
    "id_da_resposta",
    "ler_valores",
    "outra_combinacao",
    "pergunta_do_turno",
    "quer_a_quantidade",
    "respondeu_ao_eixo",
    "responder_ao_eixo",
    "tocar_no_valor",
]
