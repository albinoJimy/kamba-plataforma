"""O que uma frase faz as unidades de um artigo do carrinho: tirar, juntar, ficar com, ou nao dizer quantas (KAM-689).

A causa das frases que nao se percebiam era exigir que **todas** as palavras estivessem na lista das conhecidas: «tira 1» lia-se,
e «mano, tira-me 1» nao. Aqui limpa-se primeiro o que nao muda o sentido (o tratamento, a cortesia, os rodeios), e o que
sobra tem de casar **inteiro** com uma das formas. O que nao casa fica para quem ja lia.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final, Literal

from .leitura import sem_acento_minusculo
from .quantidade import _N as _UM_NUMERO
from .quantidade import _singular, ler_quantidade, nucleo_do_nome

Accao = Literal["tirar", "juntar", "ficar", "ficar_ou_juntar", "perguntar"]


@dataclass(frozen=True, slots=True)
class Mudanca:
    """`n` unidades a tirar, a juntar, ou com que se fica. `perguntar` nao traz `n`."""

    accao: Accao
    n: int | None = None


PERGUNTAR: Final = Mudanca("perguntar")

#: O pedido com rodeios: «podes tirar 1?», «dá para tirar 1?», «quero que tires 1».
_RODEIO: Final = re.compile(r"^(?:pode[sm]?|podia[sm]?|posso|da para|da pra|sera que|consegue[sm]?|(?:quero|queria) que|vou|vamos)\b")
#: «tira 10%» regateia o preco.
PERCENTAGEM: Final = re.compile(r"\d\s*(?:%|por cento)")
#: O que nao muda o sentido, em qualquer ponto da frase.
_ENFEITE: Final = re.compile(
    r"\b(?:por favor|se faz favor|faz favor|fazendo favor|faca favor|pf|pfv|sff|obrigad[oa]|bom dia|boa tarde|boa noite|ola|oi|"
    r"na verdade|me enganei|enganei(?: |-)me|foi engano|desculp[ae]|desculpem|afinal|alias|digo|olha|epa|eh pa|epah?|ah|eh|ya|yah|ok|okay|sim|entao|"
    r"man[oa]|maninh[oa]|chefe|boss|kota|cota|wi|mo kamba|kamba|"
    r"me|lhe|la|ai|aqui|ja|agora|mesmo|antes|melhor|isso|isto|do carrinho|no carrinho|do pedido|no pedido|na encomenda|da encomenda)\b"
)
#: Estes so no inicio ou no fim, e nunca ao pe do nome: «mais 1 camisa senhora» fala de outra camisa.
_TRATAMENTO: Final = r"(?:patrao|patroa|amig[oa]|irma[o]?|moc[oa]|jovem|senhora?)"
_A_VOLTA: Final = re.compile(rf"^(?:{_TRATAMENTO} )+|(?<!X)(?: {_TRATAMENTO})+$")

_N: Final = _UM_NUMERO.replace("(", "(?:", 1)
_UN: Final = r"(?: (?:unidades?|unid|un|del[ae]s|dess[ae]s|dest[ae]s))?"
_X: Final = r"(?: X)?"
_TIRA: Final = r"(?:(?:tir|retir|remov|elimin|apag|cancel|anul)\w*|desist\w* de)"
#: Estes tambem se dizem do preco: «desconta 500» e «baixa 1000» nao sao unidades.
_DIMINUI: Final = r"(?:descont(?:a|ar|as|e|em|ares)|baix(?:a|ar|as|e|em)|(?:diminu|reduz)\w*)"
_POE: Final = r"(?:poe|poem|ponha|por|mete|meta|meter|coloc\w+|quero|queria)"
_ACRESCENTA: Final = r"(?:acrescent|adicion|junt|aument)\w*"
_MUDA: Final = rf"(?:{_DIMINUI}|(?:mud|troc|pass|alter|aument)(?:a|ar|as|e|em|es)|corri[gj]\w*|sob\w*)"
_FICA: Final = r"(?:(?:deix|fic|mant)\w*|quero ficar)(?: ficar)?(?: com| em)?"
_O_RESTO: Final = r"(?: e)? (?:deix|fic|mant)\w*(?: ficar)?(?: com)? (?:[oa]s? )?(?:resto|restantes?|outr[ao]s?)"

_TIRAR: Final = tuple(
    re.compile(p)
    for p in (
        rf"(?:(?:quero|queria) )?{_TIRA}(?: so)?(?: mais)? (?P<n>{_N}){_UN}{_X}(?: so)?(?:{_O_RESTO})?",
        rf"(?:{_POE} )?(?:so )?menos (?P<n>{_N}){_UN}{_X}",
        rf"(?:{_POE} )?(?P<n>{_N}){_UN}{_X} a menos",
    )
)
_TIRAR_OU_PRECO: Final = re.compile(rf"{_DIMINUI}(?: so)?(?: mais)? (?P<n>{_N}){_UN}{_X}")
#: «tira 2 e deixa 1»: so se sabe se as contas baterem.
_TIRAR_E_FICAR: Final = re.compile(rf"{_TIRA} (?P<n>{_N}){_UN}{_X}(?: e)? {_FICA}(?: so| apenas)? (?P<m>{_N}){_UN}{_X}")
_FICAR: Final = tuple(
    re.compile(p)
    for p in (
        rf"{_FICA}(?: so| apenas| somente)*(?: com)? (?P<n>{_N}){_UN}{_X}(?: so)?",
        rf"{_MUDA}{_X}(?: a quantidade)? (?:para|pra|a)(?: so)? (?P<n>{_N}){_UN}{_X}",
        rf"(?:so )?(?P<n>{_N}){_UN}{_X} (?:chegam?|bastam?)",
        rf"(?:bastam?|chegam?) (?P<n>{_N}){_UN}{_X}",
        rf"nao (?:e|era|sao|eram) {_N}{_UN}{_X}(?: mas| mas sim)? (?:e|era|sao|eram)(?: so)? (?P<n>{_N}){_UN}{_X}",
        rf"(?:e so|sao so|sao|so|apenas|somente) (?P<n>{_N}){_UN}",
    )
)
_JUNTAR: Final = tuple(
    re.compile(p)
    for p in (
        rf"(?:(?:{_POE}|{_ACRESCENTA}) )?(?:so )?mais (?P<n>{_N}){_UN}{_X}",
        rf"{_ACRESCENTA}(?: so)? (?P<n>{_N}){_UN}{_X}",
        rf"(?:{_POE} )?(?P<n>{_N}){_UN}{_X} a mais",
    )
)
_POR_N_DE_X: Final = re.compile(rf"(?:poe|poem|ponha|mete|meta|coloc\w+) (?P<n>{_N}){_UN} X")
_QUANTIDADE: Final = r"(?:a )?quantidade(?: X)?"
_NAO_DIZ_QUANTAS: Final = tuple(
    re.compile(p)
    for p in (
        rf"(?:(?:{_POE}|deix\w*|levo) )?(?:um pouco )?menos{_UN}{_X}",
        rf"(?:quero )?(?:(?:diminu|reduz)\w*|{_DIMINUI} {_QUANTIDADE}|(?:mud|troc|alter|corrig)\w* {_QUANTIDADE})(?: {_QUANTIDADE})?{_X}",
        rf"{_QUANTIDADE} (?:esta |ficou )?(?:errad[ao]|mal)",
        rf"{_TIRA} (?:alguns|algumas|uns|umas|(?:a )?metade|(?:um )?(?:pouco|bocado|bocadinho)|(?:a )?maior parte){_UN}{_X}",
        rf"(?:nao (?:quero|preciso(?: de)?|era preciso) tant|(?:sao|estao) (?:tant|muit|demais|demasiad))\w*{_UN}{_X}(?: assim)?",
        rf"nao preciso(?: de)?(?: tod[ao]s)?(?: [ao]s)? {_N}{_UN}{_X}",
        rf"{_TIRA} [ao] {_N}",
    )
)
#: «Muda para 42» tanto pode ser o tamanho. O mesmo tecto do `corrige_a_quantidade`.
_MUITAS: Final = 20


def _limpa(texto: str, nome: str) -> str:
    """A frase sem enfeites, e com «X» no lugar do nome do artigo."""
    dito = re.sub(r"[^a-z0-9]+", " ", sem_acento_minusculo(texto)).strip()
    sem_rodeio = _RODEIO.sub("", dito).strip()
    nucleo = nucleo_do_nome(nome)
    dito = " ".join("X" if _singular(p) in nucleo else p for p in sem_rodeio.split())
    dito = re.sub(r"\s+", " ", _ENFEITE.sub(" ", dito)).strip()
    dito = _A_VOLTA.sub("", dito)
    dito = re.sub(r"X(?: (?:(?:de|do|da|com) )?X)+", "X", dito)
    return re.sub(r"\b(?:[oa]s?|d[oa]s?|de|dess[ae]s?|dest[ae]s?) X", "X", dito)


def sem_enfeites(dito: str) -> str:
    """«cancela, por favor, 1 cabo» -> «cancela 1 cabo»."""
    return re.sub(r"\s+", " ", re.sub(rf"[\s,]*{_ENFEITE.pattern}[\s,]*", " ", dito)).strip()


def le_a_mudanca(texto: str, tem: int | None, nome: str = "", *, outro_a_vista: bool = False) -> Mudanca | None:
    """O que `texto` faz as unidades do artigo `nome`, de que ha `tem`; `None` se fala de outra coisa.

    `tem` e `None` quando ha varios artigos e a frase nao diz qual. `outro_a_vista`: mostrou-se um artigo que nao esta no
    carrinho, e «baixa 1» pode ser o preco dele.

    >>> [le_a_mudanca(t, 3) for t in ("mano, tira-me 1", "fico só com 2", "põe menos")]
    [Mudanca(accao='tirar', n=1), Mudanca(accao='ficar', n=2), Mudanca(accao='perguntar', n=None)]
    >>> [le_a_mudanca(t, 3) for t in ("tira 1 foto", "baixa 1000", "fica no 2")]
    [None, None, None]
    """
    if "\n" in texto.strip() or PERCENTAGEM.search(sem_acento_minusculo(texto)):
        return None
    inicio = re.sub(r"[^a-z0-9]+", " ", sem_acento_minusculo(texto)).strip()
    if "?" in texto and not _RODEIO.match(_ENFEITE.sub(" ", inicio).strip()):
        return None
    dito = _limpa(texto, nome)

    def casa(formas: tuple[re.Pattern[str], ...]) -> int | None:
        achado = next((c for p in formas if (c := p.fullmatch(dito))), None)
        return None if achado is None else (_numero(achado["n"]) or 0)

    if any(p.fullmatch(dito) for p in _NAO_DIZ_QUANTAS):
        return None if "?" in texto else PERGUNTAR  # «da para menos?» regateia o preco
    if (ambos := _TIRAR_E_FICAR.fullmatch(dito)) is not None:
        saem, ficam = _numero(ambos["n"]), _numero(ambos["m"])
        return Mudanca("ficar", ficam) if saem and ficam and tem == saem + ficam else PERGUNTAR
    if (n := casa(_TIRAR)) is not None:
        return None if n >= 1000 else Mudanca("tirar", n) if n else PERGUNTAR
    if n := casa((_TIRAR_OU_PRECO,)):
        # «podes baixar 1?» e «desconta 3», de tres, tanto podem ser o preco.
        return Mudanca("tirar", n) if n < (tem or _MUITAS) and "?" not in texto and not outro_a_vista else None
    if (n := casa(_JUNTAR)) is not None:
        return Mudanca("juntar", n) if n else PERGUNTAR
    if n := casa((_POR_N_DE_X,)):
        return Mudanca("ficar_ou_juntar", n)
    if (n := casa(_FICAR)) is not None:
        if n >= 1000:
            return None  # «fico com 2000» fala de dinheiro
        # «fico com 14», com um iPhone 13 no carrinho, tanto pode ser o modelo.
        modelo = n >= 10 and re.search(r"\d", nome) is not None
        return Mudanca("ficar", n) if 0 < n <= _MUITAS and not modelo else PERGUNTAR
    return None


def _numero(texto: str) -> int | None:
    return ler_quantidade(texto, resposta=True).valor


__all__ = ["PERCENTAGEM", "PERGUNTAR", "Mudanca", "le_a_mudanca", "sem_enfeites"]
