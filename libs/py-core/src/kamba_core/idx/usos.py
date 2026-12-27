"""O que o cliente quer, quando o diz por outra palavra ou por aquilo que a coisa faz (KAM-415).

**Determinista, sem modelo e sem rede**, como o resto do `docs/tecnica/05` §5.1: funcoes puras sobre a
lista do `usos_dados`. A mesma lista le os dois lados:

* **a mensagem** (`ler`): «geleira» e `frigorifico`; «algo para guardar comida fria» tambem;
* **o nome de cada artigo da loja** (`tipos_do_artigo`): «Frigorifico LG 250L» e `frigorifico`, e «Capa
  para telemovel» nao e `telemovel`.

Um artigo so se mostra se os dois lados derem o mesmo tipo. E isso que falta a uma pesquisa por parecenca,
que devolve sempre o vizinho mais perto: aqui, quando a loja nao tem, a resposta e nenhuma.
"""

from __future__ import annotations

import functools
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Final

from .filtros import _DE_CONVERSA, _singular, negadas
from .normalizacao import passo_1
from .usos_dados import DADOS

#: Depois de uma destas ja nao se diz o que o artigo e: «Capa **para** telemovel».
_DEPOIS_DISTO: Final = frozenset("para p de do da dos das com c sem em no na".split())
#: O que se poe antes do nome sem mudar o que o artigo e: «Mini frigorifico», «Kit 2 panelas».
_ANTES_DO_NOME: Final = frozenset(
    "mini kit conjunto jogo par caixa pacote saco lata garrafa frasco embalagem pack unidade novo nova super "
    "grande pequeno pequena bom boa barato barata melhor".split()
)
#: Um destes a frente diz que o artigo e outra coisa, ainda que a lista nao o conheca: «Suporte TV».
_PECAS: Final = frozenset(
    "suporte comando capa pelicula cabo carregador bolsa mala tampa peca filtro resistencia motor adaptador "
    "estojo base pega manual correia tinteiro bico escova limpa porta".split()
)
#: Como comeca quem descreve em vez de nomear: «algo para…», «uma coisa que…».
_VAGAS: Final = frozenset("algo alguma coisa cena aparelho maquina produto artigo objecto objeto aquilo aquele aquela negocio".split())
#: Ate quantas palavras com sentido uma mensagem que comeca por um nome e um pedido dele. *Proposta*.
_FRASE_CURTA: Final = 5
_VAGAS_SEMPRE: Final = frozenset("algo coisa aquilo".split())
#: Um verbo no infinitivo, a seguir a um «para»: «para passar a roupa».
_INFINITIVO: Final = re.compile(r"[a-z]{2,}(?:ar|er|ir)|por")
#: Acabam como um infinitivo e nao sao verbos.
_NAO_VERBOS: Final = frozenset(
    "mulher bar mar lar ar par lugar familiar celular escolar altar militar solar calcanhar colher talher".split()
)
#: Palavras de um pedido, alem das `_DE_CONVERSA`, que nao dizem o que se quer.
_ABERTURA: Final = _DE_CONVERSA | frozenset(
    "oi chefe mestre vizinho vizinha senhor senhora vcs vc tens tao bue tudo bem quantos arranje da dao noite "
    "voces voce ai aqui la nessa nesta loja amigo amiga mano mana kota favor porfavor estou esta to ando "
    "arranja arranjam arranjar ver mostra mostre mostrar interessa interessado preciso precisava necessito "
    "vou vamos quer queres gostaria andava ainda vossa vosso meu minha tua seu sua um uma tens disponivel existe".split()
)


#: Dentro de um nome nao contam: «sabao de barra» e «sabao barra».
_LIGACOES: Final = frozenset("de do da dos das o a os as".split())


def _cruas(texto: str) -> list[str]:
    return ["para" if p in ("pra", "pro", "pras", "pros") else p for p in passo_1(texto)]


def _palavras(texto: str) -> tuple[str, ...]:
    return tuple(_singular(p) for p in _cruas(texto))


def _nome(texto: str) -> tuple[str, ...]:
    return tuple(p for p in _palavras(texto) if p not in _LIGACOES)


@dataclass(frozen=True)
class _Uso:
    """Um grupo por palavra que tem de la estar, com as que servem no lugar dela, e as que nao podem."""

    grupos: tuple[tuple[str, ...], ...]
    fora: tuple[str, ...]

    def casa(self, palavras: Iterable[str]) -> bool:
        palavras = tuple(palavras)
        return all(_alguma(g, palavras) for g in self.grupos) and not _alguma(self.fora, palavras)


def _alguma(moldes: Iterable[str], palavras: Sequence[str]) -> bool:
    return any(p.startswith(m[:-1]) if m.endswith("*") else p == m for m in moldes for p in palavras)


#: Os verbos de que uma forma e outra palavra: «casa», «calça», «bebé», «barra», «nada».
_SEM_FORMAS: Final = frozenset("casar calcar beber barrar nadar".split())
_TERMINACOES: Final = {"ar": "a e am em ando ava ou".split(), "er": "e a em am endo ia".split(), "ir": "e a em am indo ia".split()}


def _moldes(escrito: str) -> tuple[str, ...]:
    """Uma palavra de um uso como a da mensagem, e um verbo tambem nas formas que ele toma ao conversar.

    >>> _moldes("lavar")
    ('lavar', 'lava', 'lave', 'lavam', 'lavem', 'lavando', 'lavava', 'lavou')
    """
    raiz = escrito.rstrip("*")
    if raiz != escrito:
        return (passo_1(raiz)[0] + "*",)
    palavra = _palavras(raiz)[0]
    if len(palavra) < 5 or palavra in _SEM_FORMAS or not _e_verbo(palavra):
        return (palavra,)
    return (palavra, *(palavra[:-2] + fim for fim in _TERMINACOES[palavra[-2:]]))


@dataclass(frozen=True)
class _Tipo:
    nomes: tuple[tuple[str, ...], ...]
    usos: tuple[_Uso, ...]
    fora: frozenset[tuple[str, ...]]


def _ler_uso(frase: str) -> _Uso:
    grupos, fora = [], []
    for grupo in frase.split():
        opcoes = [o for o in grupo.split("/") if o]
        fora += [m for o in opcoes if o.startswith("!") for m in _moldes(o[1:])]
        dentro = tuple(m for o in opcoes if not o.startswith("!") for m in _moldes(o))
        if dentro:
            grupos.append(dentro)
    return _Uso(tuple(grupos), tuple(fora))


@functools.cache
def _tipos() -> dict[str, _Tipo]:
    return {
        quem: _Tipo(
            tuple(dict.fromkeys(_nome(n) for n in nomes.split(";") if n.strip())),
            tuple(_ler_uso(u) for u in usos.split(";") if u.strip()),
            frozenset(_nome(f) for f in fora.split(";") if f.strip()),
        )
        for quem, (nomes, usos, fora) in DADOS.items()
    }


@functools.cache
def _por_primeira() -> dict[str, tuple[tuple[tuple[str, ...], str], ...]]:
    """A primeira palavra de um nome -> os nomes que comecam por ela, do mais comprido para o mais curto."""
    indice: dict[str, list[tuple[tuple[str, ...], str]]] = {}
    for quem, tipo in _tipos().items():
        for nome in tipo.nomes:
            indice.setdefault(nome[0], []).append((nome, quem))
    return {p: tuple(sorted(n, key=lambda x: -len(x[0]))) for p, n in indice.items()}


def _nomeados(palavras: Sequence[str], i: int) -> tuple[int, tuple[str, ...]]:
    """O nome mais comprido que comeca em `i`: quantas palavras leva, e de que tipos e."""
    # Sem os «de», menos a palavra onde se comeca: «molho de piri-piri» e «molho piri-piri».
    daqui = [palavras[i], *(p for p in palavras[i + 1 :] if p not in _LIGACOES)]
    achados = [(n, q) for n, q in _por_primeira().get(palavras[i], ()) if tuple(daqui[: len(n)]) == n]
    if not achados:
        return 0, ()
    comprido = len(achados[0][0])
    return comprido, tuple(q for n, q in achados if len(n) == comprido)


def _sem_os_de_fora(palavras: Sequence[str], i: int, comprido: int, tipos: Iterable[str]) -> tuple[str, ...]:
    """Os `tipos` que o resto da frase nao desmente. O proprio nome nao conta: «leite corporal» nao e leite, e creme."""
    fim = i
    while comprido:
        comprido -= palavras[fim] not in _LIGACOES
        fim += 1
    resto = [*palavras[:i], *palavras[fim:]]
    return tuple(t for t in tipos if not any(_contem(resto, f) for f in _tipos()[t].fora))


def _contem(palavras: Sequence[str], frase: tuple[str, ...]) -> bool:
    palavras = [p for p in palavras if p not in _LIGACOES]
    return any(tuple(palavras[i : i + len(frase)]) == frase for i in range(len(palavras) - len(frase) + 1))


@functools.lru_cache(maxsize=20_000)
def tipos_do_artigo(nome: str) -> tuple[str, ...]:
    """De que tipos e um artigo, pelo nome que a loja lhe deu; vazio se a lista nao o conhecer.

    Conta o primeiro nome conhecido, e so antes de um «para» ou de um «de»: o resto diz a que se destina.

    >>> tipos_do_artigo("Frigorífico combinado LG 250L"), tipos_do_artigo("Samsung TV 55 polegadas")
    (('frigorifico',), ('televisor',))
    >>> tipos_do_artigo("Suporte para televisor"), tipos_do_artigo("Porta chaves")
    ((), ())
    """
    palavras = _palavras(nome)
    for i, palavra in enumerate(palavras):
        comprido, tipos = _nomeados(palavras, i)
        if comprido:
            return _sem_os_de_fora(palavras, i, comprido, tipos)
        if palavra in _PECAS:
            return ()
        # «Kit de panelas»: o que vem antes do «de» nao diz o que e.
        if palavra in _DEPOIS_DISTO and any(p not in _ANTES_DO_NOME and not p.isdigit() for p in palavras[:i]):
            return ()
    return ()


@dataclass(frozen=True)
class Leitura:
    """O que a mensagem pede. `descreve`: diz para que serve, e nao o nome."""

    tipos: tuple[str, ...] = ()
    descreve: bool = False
    #: A palavra que diz qual deles, quando o cliente disse o nome: «preto» em «feijao preto».
    qual: str | None = None


def _e_verbo(palavra: str) -> bool:
    return bool(_INFINITIVO.fullmatch(palavra)) and palavra not in _NAO_VERBOS


@functools.cache
def _conhecidas() -> frozenset[str]:
    return frozenset(
        p for nomes, usos, _ in DADOS.values() for parte in (nomes, usos) for p in _palavras(re.sub(r"[/!*;]", " ", parte))
    )


def _qual(cruas: Sequence[str], palavras: Sequence[str], i: int, comprido: int) -> str | None:
    """A palavra a seguir ao nome, se disser qual: «cola branca», «bola de basquete», «capa para iphone».

    Um «para» so diz qual se vier outro artigo: «para o jantar» e o que se vai fazer com ele.
    """
    while comprido:
        comprido -= palavras[i] not in _LIGACOES
        i += 1
    para = False
    while i < len(cruas) and (cruas[i] in _LIGACOES or cruas[i] == "para"):
        para = para or cruas[i] not in _LIGACOES
        i += 1
    if i == len(cruas) or not cruas[i].isalpha() or cruas[i] in _ABERTURA or palavras[i] in _ANTES_DO_NOME:
        return None
    if _e_verbo(cruas[i]) or (para and not _nomeados(palavras, i)[0]):
        return None
    # So uma palavra que a lista conhece: «tinta brnca» e um erro de escrita, e nao outra tinta.
    return palavras[i] if palavras[i] in _conhecidas() else None


def ler(texto: str) -> Leitura:
    """Os tipos de artigo que a mensagem pede, pelo nome ou pelo uso.

    >>> ler("Boa tarde, tem geleira?")
    Leitura(tipos=('frigorifico',), descreve=False, qual=None)
    >>> ler("preciso de alguma coisa para engomar a farda")
    Leitura(tipos=('ferro-engomar',), descreve=True, qual=None)
    >>> ler("capa para o iphone"), ler("fraldas para o bebé").qual
    (Leitura(tipos=('capa-telemovel',), descreve=False, qual='iphone'), None)
    >>> ler("algo para a escola"), ler("quero a camisa azul").tipos
    (Leitura(tipos=(), descreve=True, qual=None), ('camisa',))
    """
    cruas, palavras = _cruas(texto), _palavras(texto)
    # A primeira palavra que diz alguma coisa, e se antes dela ja se estava a descrever.
    i, vaga = 0, False
    while i < len(cruas) and (
        cruas[i].isdigit() or cruas[i] in _ABERTURA or palavras[i] in _ANTES_DO_NOME or cruas[i] in _VAGAS
    ):
        # «Maquina de lavar» e «meia-calça» sao nomes; «uma maquina para lavar» descreve.
        if _nomeados(palavras, i)[0] > 1:
            break
        vaga = vaga or cruas[i] in _VAGAS or cruas[i] == "para"
        i += 1
    if i == len(cruas):
        return Leitura()
    comprido, tipos = _nomeados(palavras, i)
    # «Açúcar» e «colar» acabam como um verbo, e sao nomes.
    vaga = vaga or (not comprido and _e_verbo(cruas[i]) and palavras[i] in _conhecidas())
    recusadas = {_singular(p) for p in negadas(texto)}
    pelo_uso = tuple(
        q for q, t in _tipos().items()
        if any(u.casa(palavras) for u in t.usos) and not any(n[0] in recusadas for n in t.nomes)
    )
    # Numa frase comprida, o primeiro nome pode ser so o assunto: «o meu telefone morre a meio do dia…».
    conta_uma_historia = bool(pelo_uso) and (
        sum(p not in _ABERTURA for p in cruas[i:]) > _FRASE_CURTA
        or bool(_VAGAS_SEMPRE & set(cruas[i:]))  # «as calças andam a cair, tem algo…»
        or "que" in cruas[max(0, i - 2) : i]  # «quero que o cafe fique quente»
    )
    if comprido and not vaga and not conta_uma_historia:
        ditos = _sem_os_de_fora(palavras, i, comprido, tipos)
        if ditos:
            return Leitura(ditos, qual=_qual(cruas, palavras, i, comprido))
        # «Leite de coco» nao e leite: o que partilhar a palavra e so parecido.
        vaga = True
    descreve = vaga or any(
        a == "para" and _e_verbo(b) for a, b in zip(cruas, cruas[1:], strict=False)
    )
    if not pelo_uso and not descreve and sum(p not in _ABERTURA for p in cruas) <= _FRASE_CURTA:
        # Uma frase curta com uma abertura que nao se conhece: vale o primeiro nome que la estiver.
        for j in range(i, len(cruas)):
            if cruas[j] in _DEPOIS_DISTO:
                break
            n, quais = _nomeados(palavras, j)
            quais = _sem_os_de_fora(palavras, j, n, quais) if n else ()
            if quais:
                return Leitura(quais, qual=_qual(cruas, palavras, j, n))
    return Leitura(pelo_uso, descreve or bool(pelo_uso))


def diz_o_nome(tipos: Iterable[str], nome: str) -> bool:
    """Se o nome de um artigo traz um dos nomes destes tipos: «Fechadura para porta» diz porta."""
    palavras = _palavras(nome)
    return any(_contem(palavras, n) for t in tipos for n in _tipos()[t].nomes)


def _plurais(palavra: str) -> tuple[str, ...]:
    """A palavra e os plurais que o `_singular` traz de volta a ela."""
    formas = [palavra, palavra + "s"]
    for singular, plural in (("al", "ais"), ("el", "eis"), ("ol", "ois"), ("ul", "uis"), ("ao", "oes"), ("m", "ns")):
        if palavra.endswith(singular):
            formas.append(palavra.removesuffix(singular) + plural)
    return tuple(formas)


def nomes_a_procurar(tipos: Iterable[str]) -> tuple[tuple[tuple[str, ...], ...], ...]:
    """Os nomes destes tipos, palavra a palavra e cada uma com os plurais, para os achar no indice."""
    nomes = dict.fromkeys(n for t in tipos for n in _tipos()[t].nomes)
    # «Panela» ja acha a «panela de pressao».
    curtos = {n[0] for n in nomes if len(n) == 1}
    return tuple(tuple(map(_plurais, n)) for n in nomes if len(n) == 1 or not curtos & set(n))


__all__ = ["Leitura", "diz_o_nome", "ler", "nomes_a_procurar", "tipos_do_artigo"]
