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
from dataclasses import dataclass, field, replace
from typing import Final

from .filtros import _DE_CONVERSA, _singular, negadas
from .normalizacao import passo_1
from .usos_dados import DADOS

#: Depois de uma destas ja nao se diz o que o artigo e: «Capa **para** telemovel».
_DEPOIS_DISTO: Final = frozenset("para p de do da dos das com c sem em no na".split())
#: O que se poe antes do nome sem mudar o que o artigo e: «Mini frigorifico», «Kit 2 panelas».
_ANTES_DO_NOME: Final = frozenset(
    "mini kit conjunto jogo par caixa pacote saco lata garrafa frasco embalagem pack unidade balde novo nova super "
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
    "mulher bar mar lar ar par lugar familiar celular escolar altar militar solar calcanhar colher talher hamburguer "
    "freezer cooler mixer blender router toner sueter cadaver polar pilar".split()
)
#: Palavras de um pedido, alem das `_DE_CONVERSA`, que nao dizem o que se quer.
_ABERTURA: Final = _DE_CONVERSA | frozenset(
    "oi chefe mestre vizinho vizinha senhor senhora vcs vc tens tao bue tudo bem quantos arranje da dao noite "
    "voces voce ai aqui la nessa nesta loja amigo amiga mano mana kota favor porfavor estou esta to ando "
    "arranja arranjam arranjar ver mostra mostre mostrar interessa interessado preciso precisava necessito "
    "vou vamos quer queres gostaria andava ainda vossa vosso meu minha tua seu sua um uma tens disponivel existe "
    "qto qnto kuanto quanto fica ficam sai kero qro bom boa dia tarde vem vens traz troca".split()
)


#: Dentro de um nome nao contam: «sabao de barra» e «sabao barra».
_LIGACOES: Final = frozenset("de do da dos das o a os as".split())


def _cruas(texto: str) -> list[str]:
    return ["para" if p in ("pra", "pro", "pras", "pros") else p for p in passo_1(texto)]


def _palavras(texto: str) -> tuple[str, ...]:
    return tuple(_singular(p) for p in _cruas(texto))


def _nome(texto: str) -> tuple[str, ...]:
    return tuple(p for p in _palavras(texto) if p not in _LIGACOES)


#: Um destes no pedido, e nao se palpita: quem fala de uma alergia, de uma gravidez ou de alguem que engoliu
#: alguma coisa nao pode receber um artigo por parecenca. Fica a pesquisa pelas palavras dele.
_NAO_SE_PALPITA: Final = ("alergi*", "intoleran*", "gravid*", "engoli*", "intoxic*", "envenen*", "bebeu", "overdose", "suicid*")
#: KAM-623. Dos de cima, os de quem engoliu alguma coisa: a esses nunca se mostra o que engoliram.
_ENGOLIU: Final = ("engoli*", "engasg*", "intoxic*", "envenen*", "bebeu", "overdose")
#: O que ninguem bebe nem come. Com uma pessoa e um «comeu» ou «tomou»: «o rato comeu o veneno todo» e uma compra.
_TOXICO: Final = ("veneno*", "lixivia", "petroleo", "acido", "soda", "detergente", "diluente", "insecticida", "inseticida", "gasolina", "sabao", "pilha")
#: Quem se magoou, so no que ja aconteceu e com a parte do corpo a seguir: «luvas para nao queimar as maos» e «cortei o
#: cabelo» sao compras. *Proposta*.
_MAGOOU: Final = frozenset(
    "queimei queimou queimaram cortei cortou feri feriu entalei entalou esmaguei esmagou espetei espetou".split()
)
_CORPO: Final = frozenset(
    "mao dedo braco perna pe joelho olho cara rosto boca lingua barriga cabeca testa pele costa pescoco orelha nariz ombro".split()
)
#: A quantas palavras do verbo pode estar o corpo: «cortei-me na mao».
_LOGO_A_SEGUIR: Final = 4
_NO_OLHO: Final = frozenset("caiu entrou saltou salpicou espirrou".split())
_PEDE: Final = frozenset("quero queria preciso procuro tem tens vende vendem".split())
_SOCORRO: Final = frozenset(("primeiros-socorros",))
#: O nome de um artigo que a lista nao conhece e que serve a quem se magoou.
_DE_SOCORRO: Final = ("pomada", "penso", "compressa", "ligadura", "gaze", "soro")
_SINTOMAS: Final = ("tosse", "tossir", "febre", "dor", "diarreia", "vomit*", "gripe", "constipa*", "enjoo", "enjoado", "enjoada")
_CRIANCA: Final = frozenset("bebe filho filha crianca menino menina miudo miuda neto neta".split())
_PESSOA: Final = _CRIANCA | frozenset("mae pai avo irmao irma tia tio primo prima marido esposa sobrinho sobrinha amigo amiga".split())
#: Quem pede de comer ou de beber: «oleo para fritar» nao e o do motor, e «agua para beber» nao e uma bomba.
_PARA_A_BOCA: Final = frozenset("fritar cozinhar temperar comer beber sede fome".split())
#: Os tipos que se comem ou se bebem, e as palavras que num nome dizem que aquele nao: «Agua raz», «Oleo 20W50».
_DE_COMER: Final = frozenset(
    "arroz massa feijao fuba farinha-trigo farinha-musseque fermento acucar sal oleo-alimentar oleo-palma azeite vinagre "
    "tomate-massa caldo-tempero picante maionese-molhos manteiga doce-pao leite leite-condensado leite-infantil papa-infantil "
    "ovos pao bolachas snacks amendoim chocolate doces cereais cafe cha agua sumo refrigerante energetico cerveja vinho "
    "espirituosas peixe peixe-seco enlatados-peixe carne frango enchidos queijo-iogurte fruta legumes gelado".split()
)
_NAO_SE_COME: Final = (
    "raz", "castrol", "mobil", "motul", "wd", "wd40", "sae", "tempo", "motor", "travao", "transmissao", "hidraulico", "radiador",
    "bateria", "lubrificante", "massagem", "essencial", "magnesia", "corporal", "corpo", "cabelo", "capilar", "pele", "rosto",
    "facial", "micelar", "destilada", "oxigenada", "sanitaria", "colonia", "perfum*", "cloro", "piscina", "mosca", "mosquito",
    "barata", "rato", "formiga", "veneno", "limpeza", "loica", "louca", "roupa", "chao", "vidro", "sapato", "madeira", "parede",
    "tinta", "consistente", "corrida", "modelar", "vedante", "banho", "esfoliante", "cao", "gato", "animal", "racao", "brinquedo", "vela", "sabao", "sabonete", "champo", "detergente",
)
#: Os tipos que juntam coisas de que um cliente nomeia uma so: quem pede alho nao quer batata.
_SO_O_QUE_SE_DISSE: Final = frozenset("fruta legumes joias caldo-tempero carne peixe talheres-utensilios chave-alicate".split())
#: Dizem como se quer, ou a quem se destina o que ja se sabe que e: «coca cola fresca», «pasta para dentes».
_NAO_DIZEM_QUAL: Final = frozenset(
    "fresco fresca gelado gelada quente frio fria natural limpo limpa bonito bonita telefone telemovel dente unha cabelo".split()
)
#: Acabam uma frase sem descrever nada: «uma pizza para levar».
_DE_SERVICO: Final = frozenset("levar entregar buscar levantar comer beber".split())
#: Numa dieta, so serve o artigo que diz que nao tem.
_DIETAS: Final = frozenset("acucar lactose gluten cafeina".split())
_SEM_ISSO: Final = frozenset("sem zero diet light 0".split())
_COM_ALCOOL: Final = frozenset("cerveja vinho espirituosas".split())
#: O que se le de uma mensagem: o mesmo que chega a pesquisa (`LIMITE_DA_QUERY` do AGR).
_CARACTERES: Final = 256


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
#: «Batata frita» e um prato, e nao quem frita batatas.
_SEM_FORMAS: Final = frozenset("casar calcar beber barrar nadar fritar".split())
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
    if any(t in _DE_COMER for t in tipos) and _nao_se_come(resto):
        tipos = tuple(t for t in tipos if t not in _DE_COMER)
    return tuple(t for t in tipos if not any(_contem(resto, f) for f in _tipos()[t].fora))


def _nao_se_come(palavras: Sequence[str]) -> bool:
    return _alguma(_NAO_SE_COME, palavras) or any(re.fullmatch(r"\d+w\d*", p) for p in palavras)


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
    #: O nome que ele disse, quando esse tipo junta coisas diferentes: «alho», e nao «legumes».
    dito: tuple[str, ...] = field(default=(), repr=False)
    #: Fala de uma alergia, de uma gravidez ou de um acidente: nada sai como certo.
    cuidado: bool = field(default=False, repr=False)
    #: KAM-623. «engoliu» ou «magoou»: so se mostra o que nao faz mal a quem se aleijou.
    acidente: str = field(default="", repr=False)
    #: A palavra com que quem se magoou pediu um artigo: «quero luvas».
    pedidas: frozenset[str] = field(default=frozenset(), repr=False)
    #: Uma crianca com um sintoma: um remedio so pelo nome.
    crianca_doente: bool = field(default=False, repr=False)
    #: E para comer ou beber.
    boca: bool = field(default=False, repr=False)
    #: O que ele recusou, ou aquilo a que e alergico: «sem amendoim».
    recusadas: frozenset[str] = field(default=frozenset(), repr=False)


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
    if palavras[i] in _NAO_DIZEM_QUAL:
        return None
    if _e_verbo(cruas[i]) or (para and not _nomeados(palavras, i)[0]):
        return None
    # So uma palavra que a lista conhece: «tinta brnca» e um erro de escrita, e nao outra tinta.
    return palavras[i] if palavras[i] in _conhecidas() else None


def _pelo_nome(cruas: Sequence[str], palavras: Sequence[str], i: int, comprido: int, tipos: tuple[str, ...]) -> Leitura:
    """Quem disse o nome. «Geleira e fogao» sao dois pedidos, e valem os dois."""
    fim = i
    for falta in range(comprido, 0, -1):
        while palavras[fim] in _LIGACOES and falta != comprido:
            fim += 1
        fim += 1
    outros = []
    for j in range(fim, len(cruas) - 1):
        # Sem as virgulas, o segundo artigo ve-se pelo «e» ou pelo «uma»: «uma cola, uma borracha».
        if cruas[j] in ("e", "mais", "um", "uma", "uns", "umas"):
            k = j + 1
            while k < len(cruas) and (cruas[k].isdigit() or cruas[k] in _ABERTURA):
                k += 1
            n, quais = _nomeados(palavras, k) if k < len(cruas) else (0, ())
            outros += _sem_os_de_fora(palavras, k, n, quais) if n else ()
    if set(outros) - set(tipos):
        return Leitura(tuple(dict.fromkeys((*tipos, *outros))))
    dito = tuple(p for p in palavras[i:fim] if p not in _LIGACOES) if set(tipos) <= _SO_O_QUE_SE_DISSE else ()
    # «Fruta» e «legumes» sao o nome do conjunto: vale qualquer um.
    return Leitura(tipos, qual=_qual(cruas, palavras, i, comprido), dito=() if dito in {(t,) for t in _SO_O_QUE_SE_DISSE} else dito)


def _alergenios(palavras: Sequence[str]) -> frozenset[str]:
    """Aquilo a que alguem e alergico, com os outros nomes que tem: «ginguba» e tambem «amendoim»."""
    achados: set[str] = set()
    for i, palavra in enumerate(palavras):
        if palavra.startswith("alergi"):
            seguinte = next((p for p in palavras[i + 1 :] if p not in _LIGACOES and p != "ao"), None)
            if seguinte:
                achados.add(seguinte)
    outros = {
        n[0] for t in _tipos().values() for n in t.nomes
        if len(n) == 1 and any((a,) in t.nomes for a in achados) and len(t.nomes) <= 8
    }
    return frozenset(achados | outros)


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
    texto = texto[:_CARACTERES]
    palavras = _palavras(texto)
    leitura = replace(
        _ler(texto),
        acidente=_acidente(palavras),
        crianca_doente=_alguma(_SINTOMAS, palavras) and bool(_CRIANCA & set(palavras)),
        boca=bool(_PARA_A_BOCA & set(palavras)),
    )
    if leitura.acidente == "magoou":
        # Quem se cortou recebe um penso, e o que tiver pedido pelo nome.
        pedidos, pedidas = _pedidos_a_parte(texto)
        ficam = tuple(t for t in leitura.tipos if t in _SOCORRO and t not in pedidos)
        leitura = replace(leitura, tipos=(*ficam, *pedidos), qual=None, dito=(), pedidas=pedidas)
    elif leitura.acidente:
        leitura = replace(leitura, tipos=tuple(t for t in leitura.tipos if t in _DE_COMER - _COM_ALCOOL), qual=None, dito=())
    if leitura.cuidado:
        return replace(leitura, recusadas=frozenset(_singular(p) for p in negadas(texto)) | _alergenios(_palavras(texto)))
    if not leitura.tipos and not leitura.descreve:
        return leitura
    recusadas = frozenset(_singular(p) for p in negadas(texto))
    if "alcool" in recusadas:
        leitura = replace(leitura, tipos=tuple(t for t in leitura.tipos if t not in _COM_ALCOOL))
    return replace(leitura, recusadas=recusadas)


def _acidente(palavras: Sequence[str]) -> str:
    """Se alguem engoliu o que nao devia ou se magoou (KAM-623).

    >>> [_acidente(_palavras(t)) for t in ("o bebé bebeu lixívia", "queimei a mão no motor", "caiu-me um líquido no olho")]
    ['engoliu', 'magoou', 'magoou']
    >>> [_acidente(_palavras(t)) for t in ("luvas para não queimar as mãos", "o ferro queimou", "máquina de cortar cabelo")]
    ['', '', '']
    """
    ditas = set(palavras)
    if (
        _alguma(_ENGOLIU, palavras)
        or ({"comeu", "tomou"} & ditas and _PESSOA & ditas and _alguma(_TOXICO, palavras))
        or ({"pos", "meteu"} & ditas and "boca" in ditas)
    ):
        return "engoliu"
    no_corpo = any(
        p in _MAGOOU and (
            _CORPO & set(palavras[i + 1 : i + 1 + _LOGO_A_SEGUIR]) or palavras[i + 1 : i + 2] == ("me",)
            or (palavras[i + 1 : i + 2] == ("se",) and _PESSOA & ditas)
        )
        for i, p in enumerate(palavras)
    )
    if no_corpo or (_NO_OLHO & ditas and "olho" in ditas) or _alguma(("sangrar", "sangra", "sangrando"), palavras):
        return "magoou"
    return ""


def _pedidos_a_parte(texto: str) -> tuple[tuple[str, ...], frozenset[str]]:
    """O que ele pede pelo nome, alem de contar o acidente: os tipos, e a palavra que ele escreveu.

    >>> _pedidos_a_parte("cortei o dedo na faca, quero uma geleira"), _pedidos_a_parte("queimei a mao no fogao, quero luvas")
    ((('frigorifico',), frozenset({'geleira'})), (('roupa-trabalho',), frozenset({'luva'})))
    """
    cruas, palavras = _cruas(texto), _palavras(texto)
    achados: list[str] = []
    pedidas = set()
    for i, p in enumerate(cruas):
        if p in _PEDE:
            k = i + 1
            while k < len(cruas) and (cruas[k].isdigit() or cruas[k] in _ABERTURA or palavras[k] in _ANTES_DO_NOME):
                k += 1
            n, quais = _nomeados(palavras, k) if k < len(cruas) else (0, ())
            achados += _sem_os_de_fora(palavras, k, n, quais) if n else ()
            # «Tem oleo?» de quem se queimou nao e o do motor: o que se come fica pelo tipo.
            if k < len(cruas) and not (n and _DE_COMER & set(quais)) and cruas[k] not in _VAGAS and cruas[k] not in _DEPOIS_DISTO:
                pedidas.add(palavras[k])
    return tuple(dict.fromkeys(achados)), frozenset(pedidas)


def so_o_sintoma(texto: str, nome: str) -> bool:
    """Se o que a mensagem e o nome do artigo partilham e so um sintoma: ele disse «tosse», e nao «xarope».

    >>> so_o_sintoma("o bebé está com tosse", "Xarope para a tosse"), so_o_sintoma("xarope para a tosse", "Xarope para a tosse")
    (True, False)
    """
    ditas = _palavras(texto)
    comuns = [p for p in _palavras(nome) if p in ditas and p not in _ABERTURA and p not in _DEPOIS_DISTO]
    return bool(comuns) and all(_alguma(_SINTOMAS, (p,)) for p in comuns)


def so_um_verbo(texto: str, nome: str) -> bool:
    """Se o que os aproxima e so um verbo: «limpar os dentes» e «Limpa-contactos»."""
    ditas = _palavras(texto)
    verbos = {m for p in ditas if _e_verbo(p) for m in _moldes(p)}
    return not any(p in ditas and p not in verbos and p not in _ABERTURA and p not in _DEPOIS_DISTO for p in _palavras(nome)) and any(
        p in verbos for p in _palavras(nome))


def _ler(texto: str) -> Leitura:
    cruas, palavras = _cruas(texto), _palavras(texto)
    if _alguma(_NAO_SE_PALPITA, palavras):
        return Leitura(cuidado=True)
    if len(cruas) > 2 and cruas[-2] == "para" and cruas[-1] in _DE_SERVICO:
        cruas, palavras = cruas[:-2], palavras[:-2]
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
    # Cada palavra uma vez: um uso so quer saber se ela la esta.
    vistas = tuple(dict.fromkeys(palavras))
    pelo_uso = tuple(
        q for q, t in _tipos().items()
        if any(u.casa(vistas) for u in t.usos) and not any(n[0] in recusadas for n in t.nomes)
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
            return _pelo_nome(cruas, palavras, i, comprido, ditos)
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
                return _pelo_nome(cruas, palavras, j, n, quais)
    return Leitura(pelo_uso, descreve or bool(pelo_uso))


#: Numa queixa ou num aviso, o nome do artigo e o assunto, e nao um pedido.
_NAO_E_UM_PEDIDO: Final = (
    "comprei", "veio", "vieram", "chegou", "recebi", "devol*", "avari*", "estrag*", "partid*", "queimou", "reclam*", "funciona*",
    "liga", "ligou", "parou", "erro", "engan*", "estou", "sou", "moro", "fui", "foi", "era", "depois", "ontem", "amanha",
)
_DE_QUEM_PEDE: Final = frozenset(
    "algo coisa cena quero queria quer preciso precisava procuro busco tem tens ha havera vende vendem arranja arranjam para".split()
)


def e_um_pedido(texto: str) -> bool:
    """Se a mensagem pede um artigo que a lista conhece, e nao fala so dele. Para quando mais ninguem o decidiu.

    >>> [e_um_pedido(t) for t in ("algo para passar a roupa", "geleira", "a capa que comprei veio partida", "estou na mesa 5")]
    [True, True, False, False]
    """
    cruas = _cruas(texto[:_CARACTERES])
    if _alguma(_NAO_E_UM_PEDIDO, cruas) or not ler(texto).tipos:
        return False
    # Um nome sozinho tambem se pede assim: «geleira», «capa para iphone».
    return bool(_DE_QUEM_PEDE & set(cruas)) or sum(p not in _ABERTURA for p in cruas) <= 2


def serve(leitura: Leitura, nome: str) -> bool:
    """Se um artigo com este nome cabe no que se pediu e no que se recusou.

    >>> serve(ler("algo para barrar no pão sem amendoim"), "Manteiga de amendoim")
    False
    >>> serve(ler("quero alho"), "Batata rena 1kg"), serve(ler("quero alho"), "Alho 500 g")
    (False, True)
    """
    palavras = _palavras(nome)
    if leitura.acidente or leitura.boca:
        tipos = set(tipos_do_artigo(nome))
        if leitura.acidente == "engoliu" and not tipos & (_DE_COMER - _COM_ALCOOL):
            return False
        if leitura.acidente == "magoou" and not (tipos & (_SOCORRO | set(leitura.tipos)) or (palavras and (palavras[0] in _DE_SOCORRO or palavras[0] in leitura.pedidas))):
            return False
        if leitura.boca and leitura.tipos and _DE_COMER.issuperset(leitura.tipos) and (
            not tipos & _DE_COMER if tipos else _nao_se_come(palavras)
        ):
            return False
    for palavra in leitura.recusadas:
        diz_que_nao_tem = any(a in _SEM_ISSO and b == palavra for a, b in zip(palavras, palavras[1:], strict=False)) or (
            palavra in _DIETAS and bool(_SEM_ISSO & set(palavras))
        )
        if not diz_que_nao_tem and (palavra in palavras or palavra in _DIETAS):
            return False
    if _DE_COMER & set(leitura.tipos) and not tipos_do_artigo(nome) and _nao_se_come(palavras):
        return False
    return not leitura.dito or _contem(palavras, leitura.dito)


def diz_o_nome(tipos: Iterable[str], nome: str) -> bool:
    """Se o nome de um artigo traz um dos nomes destes tipos: «Fechadura para porta» diz porta."""
    palavras = _palavras(nome)
    return any(_contem(palavras, n) for t in tipos for n in _tipos()[t].nomes)


def _plurais(palavra: str) -> tuple[str, ...]:
    """A palavra e os plurais que o `_singular` traz de volta a ela."""
    formas = [palavra, palavra + "s"]
    for singular, plural in (("al", "ais"), ("el", "eis"), ("ol", "ois"), ("ul", "uis"), ("til", "teis"), ("ao", "oes"), ("m", "ns")):
        if palavra.endswith(singular):
            formas.append(palavra.removesuffix(singular) + plural)
    return tuple(formas)


def nomes_a_procurar(tipos: Iterable[str]) -> tuple[tuple[tuple[str, ...], ...], ...]:
    """Os nomes destes tipos, palavra a palavra e cada uma com os plurais, para os achar no indice."""
    nomes = dict.fromkeys(n for t in tipos for n in _tipos()[t].nomes)
    # «Panela» ja acha a «panela de pressao».
    curtos = {n[0] for n in nomes if len(n) == 1}
    return tuple(tuple(map(_plurais, n)) for n in nomes if len(n) == 1 or not curtos & set(n))


__all__ = ["Leitura", "diz_o_nome", "e_um_pedido", "ler", "nomes_a_procurar", "serve", "tipos_do_artigo"]
