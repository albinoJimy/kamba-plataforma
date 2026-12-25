"""Os filtros que o pedido do cliente traz: marca, caracteristicas, categoria e preco (KAM-386).

**Determinista e sem LLM**, como o resto do `docs/tecnica/05` §5.1: funcoes puras sobre a pergunta
ja normalizada e sobre o que a loja tem escrito nos seus produtos (`Conhecidos`, lido pelo
`lexico`). Uma palavra so vira filtro se for uma marca ou uma caracteristica **desta** loja.

## O que cada filtro exige

* **marca**: no nome ou na marca do produto. «Capa Samsung» de outra marca tambem serve.
* **caracteristica**: no nome, na descricao ou nas caracteristicas. Duas do mesmo tipo («azul ou
  verde») bastam uma; de tipos diferentes exigem-se as duas.
* **categoria**: a da lista fechada do KAM-209, e so quando o cliente a pede inteira («que roupa
  tem?»). «Frigorifico» nao e categoria nenhuma: a lista diz `electronica`, que tambem tem
  telemoveis. Quem o separa e o resto do pedido.
* **resto**: as outras palavras do pedido que a loja conhece. Com um filtro posto, o produto tem de
  casar com uma delas: sem isto, «frigorifico Samsung» mostrava um telemovel Samsung.

Quem aplica, e larga o que esvazia, e a `pesquisa`.

shortcut: uma marca que e uma palavra comum («Nova») le-se como marca. A pesquisa larga-a quando
esvazia, e o cliente ouve que o resultado e so parecido. Reve-se com as fichas das primeiras lojas.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Final

from ..catalogo.categorias import NOMES
from .normalizacao import SEPARADOR_OR, Lexico, Normalizacao, Vocabulario, normalizar_documento, passo_1

#: O nome da caracteristica que e a marca do produto. Vai para a `marca_canon`.
NOME_DA_MARCA: Final = "marca"
_SIM: Final = "sim"
_NAO: Final = "nao"

#: Palavras de uma frase qualquer, que nunca sao filtro mesmo que uma loja as escreva.
_DE_CONVERSA: Final = frozenset("bom boa dia tarde noite ola obrigado obrigada sim nao".split())

_MAX_PALAVRAS: Final = 6


@dataclass(frozen=True)
class FichaNorm:
    """A ficha de um produto como entra no indice."""

    marca: str | None
    caracteristicas: tuple[str, ...]
    descr_norm: str


def _frase_da_caracteristica(nome: str, valor: str) -> str | None:
    """O que se procura: o valor, ou o nome com ele quando sozinho nao diz nada («42», «M»)."""
    if valor == _NAO:
        return None
    if valor == _SIM:
        return nome
    compacto = valor.replace(" ", "")
    if len(compacto) < 3 or compacto.replace(".", "").isdigit():
        return f"{nome} {valor}"
    return valor


def normalizar_ficha(
    descricao: str | None, caracteristicas: Iterable[str], lexico: Lexico
) -> FichaNorm:
    """A descricao e as caracteristicas (`Nome: valor`) pelos passos 1, 4 e 5 do §5.1.

    >>> normalizar_ficha("Para escritório.", ["Marca: Samsung", "Cor: Azul", "Tamanho: 42"], Lexico(None))
    FichaNorm(marca='samsung', caracteristicas=('cor:azul', 'tamanho:42'), descr_norm='para escritorio azul tamanho 42')
    """

    def norma(texto: str) -> str:
        return normalizar_documento(texto, lexico).nome_norm

    marca: str | None = None
    guardadas: list[str] = []
    textos = [norma(descricao or "")]
    for linha in caracteristicas:
        bruto, _, resto = linha.partition(":")
        nome, valor = norma(bruto), norma(resto)
        if not nome or not valor:
            continue
        if nome == NOME_DA_MARCA:
            marca = marca or valor
            continue
        guardadas.append(f"{nome}:{valor}")
        textos.append(_frase_da_caracteristica(nome, valor) or "")
    return FichaNorm(marca, tuple(dict.fromkeys(guardadas)), " ".join(t for t in textos if t))


def _raiz(palavra: str) -> str:
    """Sem o plural nem o genero, para «camisas brancas» achar «Cor: branco»."""
    if len(palavra) < 4 or not palavra.isalpha():
        return palavra
    base = palavra.removesuffix("s")
    return base[:-1] if len(base) > 3 and base[-1] in "ao" else base


def _chave(frase: str) -> tuple[str, ...]:
    return tuple(_raiz(p) for p in frase.split())


@dataclass(frozen=True)
class Conhecidos:
    """O que os produtos visiveis de **uma** loja tem escrito, e por isso pode ser filtro."""

    marcas: frozenset[tuple[str, ...]] = frozenset()
    categorias: frozenset[str] = frozenset()
    #: A raiz da frase -> os nomes das caracteristicas e as frases como a loja as escreveu.
    caracteristicas: Mapping[tuple[str, ...], tuple[frozenset[str], tuple[str, ...]]] = field(
        default_factory=dict
    )

    @classmethod
    def de_valores(cls, valores: Iterable[tuple[str, str]]) -> Conhecidos:
        """De pares `(tipo, valor)`: `marca`, `categoria` ou `caracteristica` (`nome:valor`)."""
        marcas: set[tuple[str, ...]] = set()
        categorias: set[str] = set()
        juntas: dict[tuple[str, ...], tuple[set[str], set[str]]] = {}
        for tipo, valor in valores:
            if tipo == "marca":
                marcas.add(tuple(valor.split()))
            elif tipo == "categoria":
                categorias.add(valor)
            else:
                nome, _, resto = valor.partition(":")
                frase = _frase_da_caracteristica(nome, resto)
                if frase is not None:
                    nomes, frases = juntas.setdefault(_chave(frase), (set(), set()))
                    nomes.add(nome)
                    frases.add(frase)
        return cls(
            frozenset(marcas),
            frozenset(categorias),
            {c: (frozenset(n), tuple(sorted(f))) for c, (n, f) in juntas.items()},
        )


@dataclass(frozen=True)
class Filtros:
    """Os filtros de uma pesquisa. `caracteristicas`: cada grupo exige uma das suas frases."""

    marcas: tuple[str, ...] = ()
    categoria: str | None = None
    caracteristicas: tuple[tuple[str, ...], ...] = ()
    max_preco_minor: int | None = None
    min_preco_minor: int | None = None

    @property
    def algum(self) -> bool:
        return self != Filtros()


def _janelas(tokens: list[str], livres: list[bool]) -> Iterable[tuple[int, int]]:
    """As janelas de palavras livres, da mais comprida para a mais curta."""
    for n in range(min(_MAX_PALAVRAS, len(tokens)), 0, -1):
        for i in range(len(tokens) - n + 1):
            if all(livres[i : i + n]):
                yield i, n


def extrair(
    pergunta: Normalizacao, conhecidos: Conhecidos, vocabulario: Vocabulario
) -> tuple[Filtros, tuple[str, ...]]:
    """Os filtros da pergunta, e o resto dela: as outras palavras que a loja conhece."""
    tokens = pergunta.q_norm.split()
    livres = [t not in _DE_CONVERSA for t in tokens]
    marcas: list[str] = []
    grupos: list[tuple[set[str], list[str]]] = []

    for i, n in _janelas(tokens, livres):
        janela = tuple(tokens[i : i + n])
        achada = conhecidos.caracteristicas.get(tuple(_raiz(p) for p in janela))
        if janela in conhecidos.marcas:
            marcas.append(" ".join(janela))
        # Uma frase so de palavras vazias («para») nao se procura, e nao filtra.
        elif achada is not None and any(p in vocabulario for f in achada[1] for p in f.split()):
            nomes, frases = achada
            grupo = next((g for g in grupos if g[0] & nomes), None)
            if grupo is None:
                grupos.append((set(nomes), list(frases)))
            else:
                grupo[0].update(nomes)
                grupo[1].extend(frases)
        else:
            continue
        livres[i : i + n] = [False] * n

    usadas = {t for t, livre in zip(tokens, livres, strict=True) if not livre}
    do_or = [t for t in pergunta.q_or.split(SEPARADOR_OR) if t and t not in usadas]
    #: O sinonimo que o passo 8 acrescentou nao esta no `q_norm`, e conta.
    resto = tuple(t for t in do_or if t in vocabulario or t not in tokens)

    categoria: str | None = None
    for i, n in _janelas(tokens, livres):
        frase = " ".join(tokens[i : i + n])
        pedida = next((c for c in sorted(conhecidos.categorias) if frase in NOMES.get(c, ())), None)
        # So quando nao ha mais nada que a loja conheca: «sabao para roupa» e sabao.
        if pedida is not None and not set(resto) - set(frase.split()):
            categoria, resto = pedida, ()
            break
    restricoes = pergunta.restricoes
    return (
        Filtros(
            marcas=tuple(dict.fromkeys(marcas)),
            categoria=categoria,
            caracteristicas=tuple(tuple(dict.fromkeys(f)) for _, f in grupos),
            max_preco_minor=restricoes.max_preco_minor,
            min_preco_minor=restricoes.min_preco_minor,
        ),
        resto,
    )


def tsquery(frases: Iterable[str], pesos: str = "") -> str | None:
    """Uma das frases, na sintaxe do `to_tsquery`, presa aos pesos do `fts`; `None` sem nenhuma.

    >>> tsquery(["azul escuro", "azul"], "AC")
    "('azul':AC <-> 'escuro':AC) | ('azul':AC)"
    """
    sufixo = f":{pesos}" if pesos else ""
    escritas = [
        "(" + " <-> ".join(f"'{p}'{sufixo}" for p in passo_1(frase)) + ")"
        for frase in frases
        if passo_1(frase)
    ]
    return " | ".join(escritas) or None


__all__ = ["Conhecidos", "FichaNorm", "Filtros", "extrair", "normalizar_ficha", "tsquery"]
