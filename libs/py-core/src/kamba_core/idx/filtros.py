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
* **produto**: as outras palavras do pedido. Tem de estar uma delas no **nome** do artigo; so quando
  nenhum nome da loja as tem e que a descricao serve («computador para escritorio»). Sem isto,
  «frigorifico Samsung para casa» mostrava um telemovel que diz «casa» na descricao.
* **tipo**: o que o artigo e, nas palavras da loja (KAM-668, a caracteristica «Tipo de produto»).
  Procura-se como se estivesse no nome, e quem pede «portátil» nao recebe a mala que a loja diz ser
  um acessorio. Um artigo sem tipo escrito nao sai por isso.
* **recusas**: «que nao seja Samsung» tira a marca, e «sem lactose» exige um «Lactose: Nao» quando a
  loja o escreve.

Quem aplica, e larga o que esvazia, e a `pesquisa`.

shortcut: uma marca que e uma palavra comum («Nova») le-se como marca. A pesquisa larga-a quando
esvazia, e o cliente ouve que o resultado e so parecido. Reve-se com as fichas das primeiras lojas.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Final

from ..catalogo.categorias import NOMES
from .normalizacao import SEPARADOR_OR, Lexico, Normalizacao, Vocabulario, normalizar_documento, passo_1
from .numeros import PALAVRAS_DE_NUMERO

#: O nome da caracteristica que e a marca do produto. Vai para a `marca_canon`.
NOME_DA_MARCA: Final = "marca"
#: A que diz o que o artigo e (KAM-668, *proposta*). Nao e «Tipo»: «Tipo: Basmati» ja e uma caracteristica.
NOME_DO_TIPO: Final = "tipo de produto"
#: Como o tipo fica nas `caracteristicas_canon`.
PREFIXO_DO_TIPO: Final = f"{NOME_DO_TIPO}:"
_SIM: Final = "sim"
_NAO: Final = "nao"

#: Palavras de um pedido qualquer, que nao nomeiam produto nem sao filtro mesmo que uma loja as
#: escreva numa descricao: «pode comprar por caixa» nao responde a «quero comprar esse». Num nome de
#: produto contam. Tem todas as do `_SEM_ARTIGO` do AGR, que um ensaio dele confere. *Proposta*.
_DE_CONVERSA: Final = frozenset(
    "bom boa dia tarde noite ola obrigado obrigada sim nao "
    "quero queria queremos comprar compro compra levar levo encomendar encomendo encomenda pedir "
    "adiciona adicionar mais menos esse essa esses essas este esta estes estas isso isto desse dessa "
    "deste desta dessas desses destas destes dele dela deles delas entao pode ser favor por pfv "
    "uns umas unidade unidades unid caixa caixas "
    "par pares mesmo mesma tambem agora ele ela artigo artigos produto produtos ok okay quantidade o a "
    "os as de do da dos das e me eu se so no na pra para com sem faz ja manda mande preciso apenas ou "
    "sao seriam ate cerca que tem ha vende vendem quanto quanta quantos quantas custa custam preco "
    "precos barato barata baratos baratas algum alguma coisa coisas numero ver saber procuro gostava "
    "seja duzia duzias dusia dusias dz dzs dezena dezenas centena centenas centos meia metade".split()
) | PALAVRAS_DE_NUMERO

#: Caracteristicas que dizem como a loja serve, e nao o que o artigo e. *Proposta*.
_DE_SERVICO: Final = frozenset(
    "entrega garantia pagamento promocao desconto estoque stock compra minima".split()
)

_NEGACOES: Final = frozenset("sem nem excepto exceto tirando".split())
_VERBOS_DE_RECUSA: Final = frozenset("seja sejam quero queria tenha tenham gosto".split())
_LIGACOES: Final = _VERBOS_DE_RECUSA | frozenset("ser de da do a o as os com marca cor".split())

#: Os tamanhos que se dizem so com letras.
_LETRAS_DE_TAMANHO: Final = frozenset("p m g s l xs xl xxl xxxl pp gg".split())
#: A que distancia dos tamanhos da loja um numero ainda se le como tamanho. *Proposta*.
_PERTO: Final = 5

#: O que separa valores da mesma linha: «S, M, L», «preto e branco». Entre algarismos nao separa.
_ENTRE_VALORES: Final = re.compile(r"\s*(?:;|[,/](?!\d)|(?<!\d)[,/]|\s+e\s+)\s*", re.IGNORECASE)

_MAX_PALAVRAS: Final = 6


@dataclass(frozen=True)
class FichaNorm:
    """A ficha de um produto como entra no indice."""

    marca: str | None
    caracteristicas: tuple[str, ...]
    descr_norm: str
    #: O tipo como a loja o escreveu, sem normalizar: vai para a frente do nome.
    tipo: str | None = None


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
    FichaNorm(marca='samsung', caracteristicas=('cor:azul', 'tamanho:42'), descr_norm='para escritorio azul tamanho 42', tipo=None)
    """

    def norma(texto: str) -> str:
        return normalizar_documento(texto, lexico).nome_norm

    marca: str | None = None
    tipo: str | None = None
    guardadas: list[str] = []
    textos = [norma(descricao or "")]
    for linha in caracteristicas:
        bruto, _, resto = linha.partition(":")
        nome = norma(bruto)
        if nome == NOME_DA_MARCA:
            marca = marca or norma(resto) or None
            continue
        if nome == NOME_DO_TIPO:
            # Inteiro: «Teclados e ratos» e um tipo, e nao dois. Procura-se pelo nome, e nao pela descricao.
            if tipo is None and norma(resto):
                tipo = resto.strip()
                guardadas.append(f"{PREFIXO_DO_TIPO}{norma(resto)}")
            continue
        for valor in filter(None, map(norma, _ENTRE_VALORES.split(resto))):
            if nome:
                guardadas.append(f"{nome}:{valor}")
                textos.append(_frase_da_caracteristica(nome, valor) or "")
    return FichaNorm(marca, tuple(dict.fromkeys(guardadas)), " ".join(t for t in textos if t), tipo)


def com_o_tipo(nome: str, tipo: str) -> str:
    """O nome com o tipo a frente, se o nome ainda nao o diz.

    De um tipo que junta dois basta um: um teclado do tipo «Teclados e ratos» nao e um rato.

    >>> com_o_tipo("HP LaserJet", "Impressoras"), com_o_tipo("Impressora HP", "Impressoras")
    ('Impressoras HP LaserJet', 'Impressora HP')
    >>> com_o_tipo("Teclado K120", "Teclados e ratos"), com_o_tipo("Computador HP", "Computadores portáteis")
    ('Teclado K120', 'Computadores portáteis Computador HP')

    As palavras de conversa ficam de fora: com elas, «quero 2 produtos» achava o detergente.

    >>> com_o_tipo("Omo", "Produtos de limpeza"), com_o_tipo("Omo", "Produtos")
    ('limpeza Omo', 'Produtos Omo')
    """
    no_nome = {_raiz_do_tipo(p) for p in passo_1(nome)}
    ditos = ({_raiz_do_tipo(p) for p in passo_1(parte)} for parte in _ENTRE_VALORES.split(tipo))
    if any(d and d <= no_nome for d in ditos):
        return nome
    com_sentido = [p for p in tipo.split() if any(t not in _DE_CONVERSA for t in passo_1(p))]
    return f"{' '.join(com_sentido) or tipo} {nome}"


#: Os plurais em «eis» que vem de «il», e nao de «el».
_EM_IL: Final = {"portateis": "portatil", "texteis": "textil", "uteis": "util"}


def _singular(palavra: str) -> str:
    """Sem o plural: «azuis» e «azul» dao o mesmo, e «papeis» e «papel» tambem."""
    if len(palavra) < 4 or not palavra.isalpha():
        return palavra
    if palavra in _EM_IL:
        return _EM_IL[palavra]
    for plural, singular in (("ais", "al"), ("eis", "el"), ("ois", "ol"), ("uis", "ul"), ("oes", "ao"), ("ns", "m")):
        if palavra.endswith(plural):
            return palavra.removesuffix(plural) + singular
    return palavra.removesuffix("s")


def _raiz(palavra: str) -> str:
    """Sem o plural nem o genero, para «camisas brancas» achar «Cor: branco»."""
    base = _singular(palavra)
    return base[:-1] if len(base) > 3 and base.isalpha() and base[-1] in "ao" else base


def _raiz_do_tipo(palavra: str) -> str:
    """Sem o plural, e com o genero: «bolso» nao e «bolsa», nem «bola» e «bolo».

    >>> _raiz_do_tipo("computadores"), _raiz_do_tipo("portateis"), _raiz_do_tipo("bolsas")
    ('computador', 'portatil', 'bolsa')
    """
    base = _singular(palavra)
    return base[:-1] if base.endswith(("re", "ze")) and len(base) < len(palavra) else base


@dataclass(frozen=True)
class Conhecidos:
    """O que os produtos visiveis de **uma** loja tem escrito, e por isso pode ser filtro."""

    #: As palavras da marca -> a marca como a loja a escreveu.
    marcas: Mapping[tuple[str, ...], str] = field(default_factory=dict)
    categorias: frozenset[str] = frozenset()
    #: A raiz da frase -> os nomes das caracteristicas e as frases como a loja as escreveu.
    caracteristicas: Mapping[tuple[str, ...], tuple[frozenset[str], tuple[str, ...]]] = field(
        default_factory=dict
    )
    #: A raiz do nome -> os que dizem «Nao» («Lactose: Nao»), como estao no indice.
    com_nao: Mapping[tuple[str, ...], str] = field(default_factory=dict)
    #: O nome da caracteristica -> os valores curtos dela: «Tamanho» -> 41, 42, m.
    medidas: Mapping[str, frozenset[str]] = field(default_factory=dict)
    #: As palavras dos nomes dos produtos, pelo singular.
    nomes: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    #: A raiz de cada palavra -> os tipos da loja que a tem, como estao no indice (KAM-668).
    tipos: Mapping[str, frozenset[str]] = field(default_factory=dict)
    #: As raizes de um tipo inteiro -> ele: e assim que se abre o que o cliente tocou.
    tipos_inteiros: Mapping[tuple[str, ...], frozenset[str]] = field(default_factory=dict)
    #: As palavras de um tipo que so tem conversa («Produtos»): nao sao nome de artigo nenhum.
    so_conversa: frozenset[str] = frozenset()

    @classmethod
    def de_valores(
        cls, valores: Iterable[tuple[str, str]], vazias: frozenset[str] = frozenset()
    ) -> Conhecidos:
        """De pares `(tipo, valor)`: `nome`, `marca`, `categoria` ou `caracteristica` (`nome:valor`).

        As `vazias` sao as *stopwords* do lexico: a pergunta ja vem sem elas.
        """

        def chave(frase: str) -> tuple[str, ...]:
            palavras = frase.split()
            return tuple(p for p in palavras if p not in vazias) or tuple(palavras)

        marcas: dict[tuple[str, ...], str] = {}
        categorias: set[str] = set()
        com_nao: dict[tuple[str, ...], str] = {}
        juntas: dict[tuple[str, ...], tuple[set[str], set[str]]] = {}
        medidas: dict[str, set[str]] = {}
        nomes: dict[str, set[str]] = {}
        tipos: dict[str, set[str]] = {}
        inteiros: dict[tuple[str, ...], set[str]] = {}
        so_conversa: set[str] = set()
        for tipo, valor in valores:
            if tipo == "nome":
                nomes.setdefault(_singular(valor), set()).add(valor)
            elif tipo == "marca":
                marcas[chave(valor)] = valor
                for palavra in valor.split():
                    nomes.setdefault(_singular(palavra), set()).add(palavra)
            elif tipo == "categoria":
                categorias.add(valor)
            else:
                nome, _, resto = valor.partition(":")
                if nome in _DE_SERVICO:
                    continue
                if nome == NOME_DO_TIPO:
                    for palavra in chave(resto):
                        tipos.setdefault(_raiz_do_tipo(palavra), set()).add(valor)
                    inteiros.setdefault(tuple(_raiz_do_tipo(p) for p in chave(resto)), set()).add(valor)
                    if all(p in _DE_CONVERSA for p in resto.split()):
                        so_conversa.update(_singular(p) for p in resto.split())
                    continue
                frase = _frase_da_caracteristica(nome, resto)
                if frase is None:
                    com_nao[tuple(_raiz(p) for p in chave(nome))] = valor
                    continue
                if frase != resto and resto != _SIM:
                    medidas.setdefault(nome, set()).add(resto)
                quais, frases = juntas.setdefault(
                    tuple(_raiz(p) for p in chave(frase)), (set(), set())
                )
                quais.add(nome)
                frases.add(frase)
        return cls(
            marcas,
            frozenset(categorias),
            {c: (frozenset(n), tuple(sorted(f))) for c, (n, f) in juntas.items()},
            com_nao,
            {n: frozenset(v) for n, v in medidas.items()},
            {s: tuple(sorted(p)) for s, p in nomes.items()},
            {r: frozenset(t) for r, t in tipos.items()},
            {r: frozenset(t) for r, t in inteiros.items()},
            frozenset(so_conversa),
        )


@dataclass(frozen=True)
class Filtros:
    """Os filtros de uma pesquisa. `caracteristicas`: cada grupo exige uma das suas frases."""

    marcas: tuple[str, ...] = ()
    categoria: str | None = None
    caracteristicas: tuple[tuple[str, ...], ...] = ()
    max_preco_minor: int | None = None
    min_preco_minor: int | None = None
    #: O que o cliente recusou: «que nao seja Samsung», «sem lactose».
    sem_marcas: tuple[str, ...] = ()
    sem_caracteristicas: tuple[str, ...] = ()
    #: As recusas a que a loja responde com um «Nao» escrito: exigem-no.
    com_nao: tuple[str, ...] = ()

    @property
    def algum(self) -> bool:
        return self != Filtros()


@dataclass(frozen=True)
class Produto:
    """O produto que o pedido nomeia, depois de tirados os filtros."""

    palavras: tuple[str, ...] = ()
    #: As palavras estao em nomes de produtos, e nao so em descricoes.
    no_nome: bool = False
    #: Nomeou alguma coisa que a loja nao tem escrita em lado nenhum.
    desconhecido: bool = False
    #: O que se procura no indice: o pedido sem a conversa e sem as recusas.
    termos: tuple[str, ...] = ()
    #: Os tipos da loja que o pedido nomeia: um artigo de outro tipo nao serve (KAM-668).
    tipos: tuple[str, ...] = ()
    #: Com um tipo, o que mais o pedido diz: «HP» em «impressora HP».
    e_mais: tuple[str, ...] = ()


def negadas(texto: str) -> frozenset[str]:
    """A primeira palavra de cada coisa recusada: `lactose` em «leite sem lactose».

    Le-se do texto e nao da pergunta normalizada, onde o «sem» pode ja nao estar.

    >>> sorted(negadas("um telemóvel que não seja Samsung nem LG, sem ser usado"))
    ['lg', 'samsung', 'usado']
    >>> sorted(negadas("não tem Samsung?"))
    []
    """
    tokens = passo_1(texto)
    achadas: set[str] = set()
    for i, token in enumerate(tokens):
        if token not in _NEGACOES and token != _NAO:
            continue
        j = i + 1
        # «Nao, Samsung» e uma resposta; «nao seja Samsung» recusa a marca.
        if token == _NAO and (j >= len(tokens) or tokens[j] not in _VERBOS_DE_RECUSA):
            continue
        while j < len(tokens) and tokens[j] in _LIGACOES:
            j += 1
        achadas.update(tokens[j : j + 1])
    return frozenset(achadas)


def _janelas(tokens: list[str], livres: list[bool]) -> Iterable[tuple[int, int]]:
    """As janelas de palavras livres, da mais comprida para a mais curta."""
    for n in range(min(_MAX_PALAVRAS, len(tokens)), 0, -1):
        for i in range(len(tokens) - n + 1):
            if all(livres[i : i + n]):
                yield i, n


def _medida(
    tokens: list[str], i: int, conhecidos: Conhecidos, vocabulario: Vocabulario
) -> tuple[frozenset[str], tuple[str, ...]] | None:
    """«42» em «tenis preto 42»: o tamanho, dito sem a palavra «tamanho».

    So depois de uma palavra da loja, porque antes dela e a quantidade («2 camisas»), e so se o
    numero estiver perto dos que a loja escreve. Um que ela nao tem exige-se na mesma: larga-se, e o
    cliente ouve-o. Um numero que esta no nome de um produto («iphone 15») e desse produto.
    """
    token = tokens[i]
    if token in conhecidos.nomes or not any(t in vocabulario for t in tokens[:i]):
        return None
    if token.isdigit() and len(token) > 1:
        nomes = []
        for nome, valores in conhecidos.medidas.items():
            numeros = [int(v) for v in valores if v.isdigit()]
            if numeros and min(numeros) - _PERTO <= int(token) <= max(numeros) + _PERTO:
                nomes.append(nome)
    elif token in _LETRAS_DE_TAMANHO:
        nomes = [nome for nome, valores in conhecidos.medidas.items() if token in valores]
    else:
        return None
    return (frozenset(nomes), tuple(f"{nome} {token}" for nome in sorted(nomes))) if nomes else None


#: Depois de uma destas vem aquilo a que o artigo se destina: «rato **para** portatil».
_A_QUE_SE_DESTINA: Final = frozenset("para pra p com sem".split())
#: O que se diz antes do artigo, alem da conversa: «mano, tem portatil?». *Proposta*.
_ANTES_DO_ARTIGO: Final = frozenset(
    "voces tens teem existe existem mano mana kota chefe amigo amiga boas bons boa bom tudo bem oi alo "
    "mostra mostrar mostre mostrem melhor melhores novo nova novos novas outro outra outros outras "
    "quais qual onde ai aqui loja procura procurando busco buscar arranja arranjar saiba gostaria "
    "ando atras necessito precisava lista catalogo ainda tipo tipos modelo modelos marca marcas".split()
)
#: «Arroz, feijao e acucar»: o que vem depois de um destes e outro artigo.
_OUTRO_ARTIGO: Final = re.compile(r"[,;+]|\b(?:e|ou|mais)\b", re.IGNORECASE)


def enumeradas(texto: str) -> frozenset[str]:
    """A primeira palavra com sentido de cada parte a seguir a uma virgula, um «e» ou um «ou».

    >>> sorted(enumeradas("quero arroz, 2 feijões e um açúcar castanho"))
    ['acucar', 'feijoes']
    """
    achadas = set()
    for parte in _OUTRO_ARTIGO.split(texto)[1:]:
        achadas.update([t for t in passo_1(parte) if t not in _DE_CONVERSA and not t.isdigit()][:1])
    return frozenset(achadas)


def _tipos_pedidos(
    tokens: list[str],
    conhecidos: Conhecidos,
    recusadas: frozenset[str],
    filtros: set[str],
    outros_artigos: frozenset[str] = frozenset(),
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """`(tipos da loja, as palavras que os nomeiam, as outras)`; sem tipo nenhum, tudo vazio.

    So conta a primeira palavra que nao e conversa nem filtro: «carregador portátil» e «mala para
    portátil» sao um carregador e uma mala, conheca-os a loja ou nao. As outras escolhem entre os tipos
    da primeira («disco externo») e entre os artigos dele («impressora HP»). Os `outros_artigos` de uma
    enumeracao juntam-se, e nao escolhem.
    """
    nada = ((), (), ())
    inteiro = conhecidos.tipos_inteiros.get(tuple(_raiz_do_tipo(t) for t in tokens))
    if inteiro and not recusadas & set(tokens):
        return tuple(sorted(inteiro)), tuple(tokens), ()
    quais = [i for i, t in enumerate(tokens) if t not in _DE_CONVERSA and t not in filtros]
    while quais and tokens[quais[0]] in _ANTES_DO_ARTIGO and _raiz_do_tipo(tokens[quais[0]]) not in conhecidos.tipos:
        quais = quais[1:]
    raizes = [_raiz_do_tipo(tokens[i]) for i in quais]
    do_par: list[int] = []
    if raizes[:2] == ["computador", "portatil"] and raizes[1] in conhecidos.tipos:
        do_par, quais, raizes = quais[:1], quais[1:], raizes[1:]
    if not quais or tokens[quais[0]] in recusadas or raizes[0] not in conhecidos.tipos:
        return nada
    vezes = {t: sum(t in conhecidos.tipos.get(r, ()) for r in raizes) for t in conhecidos.tipos[raizes[0]]}
    tipos = {t for t, n in vezes.items() if n == max(vezes.values())}
    do_tipo = [i for i, r in zip(quais, raizes, strict=True) if conhecidos.tipos.get(r, frozenset()) & tipos]
    juntas = [i for i in quais if i not in do_tipo and tokens[i] in outros_artigos and tokens[i] not in recusadas]
    for i in juntas:
        tipos |= conhecidos.tipos.get(_raiz_do_tipo(tokens[i]), frozenset())
    outras = [
        i for i in quais
        if i not in do_tipo and i not in juntas and tokens[i - 1] not in _A_QUE_SE_DESTINA and tokens[i] not in recusadas
    ]
    return (
        tuple(sorted(tipos)),
        tuple(tokens[i] for i in (*do_tipo, *juntas, *do_par)),
        tuple(tokens[i] for i in outras),
    )


def extrair(
    pergunta: Normalizacao,
    conhecidos: Conhecidos,
    vocabulario: Vocabulario,
    recusadas: frozenset[str] = frozenset(),
    outros_artigos: frozenset[str] = frozenset(),
) -> tuple[Filtros, Produto]:
    """Os filtros da pergunta, e o produto que ela nomeia. `recusadas` e `outros_artigos` sao as `negadas` e as
    `enumeradas` do texto."""
    tokens = pergunta.q_norm.split()
    livres = [t not in _DE_CONVERSA for t in tokens]
    corrigidas = {certa for errada, certa in pergunta.correccoes if errada in recusadas}
    recusadas = recusadas | corrigidas
    outros_artigos = outros_artigos | {certa for errada, certa in pergunta.correccoes if errada in outros_artigos}
    marcas: list[str] = []
    sem_marcas: list[str] = []
    sem_caracteristicas: list[str] = []
    com_nao: list[str] = []
    achadas: list[tuple[int, frozenset[str], tuple[str, ...]]] = []

    for i, n in _janelas(tokens, livres):
        janela = tuple(tokens[i : i + n])
        raizes = tuple(_raiz(p) for p in janela)
        recusada = janela[0] in recusadas
        marca = conhecidos.marcas.get(janela)
        achada = conhecidos.caracteristicas.get(raizes)
        # Uma frase so de palavras vazias («para») nao se procura, e nao filtra.
        if marca is not None and any(p in vocabulario for p in marca.split()):
            (sem_marcas if recusada else marcas).append(marca)
        elif recusada and raizes in conhecidos.com_nao:
            com_nao.append(conhecidos.com_nao[raizes])
        elif achada is not None and any(p in vocabulario for f in achada[1] for p in f.split()):
            if not recusada:
                achadas.append((i, *achada))
            elif not any(_singular(p) in conhecidos.nomes for p in janela):
                sem_caracteristicas.extend(achada[1])
            else:
                # «Leite sem lactose» e o nome de um produto: recusar a palavra escondia-o.
                continue
        else:
            continue
        livres[i : i + n] = [False] * n
    for i, livre in enumerate(livres):
        medida = _medida(tokens, i, conhecidos, vocabulario) if livre else None
        if medida is not None:
            achadas.append((i, *medida))
            livres[i] = False

    # Da mesma caracteristica basta uma. Um valor que esta em duas («preto» na cor e na pulseira) so
    # se junta a outro com um «ou» pelo meio.
    grupos: list[tuple[frozenset[str], list[str]]] = []
    for i, nomes, frases in sorted(achadas):
        ou = i > 0 and tokens[i - 1] == "ou"
        grupo = next((g for g in grupos if g[0] == nomes or (ou and g[0] & nomes)), None)
        if grupo is None:
            grupos.append((nomes, list(frases)))
        else:
            grupo[1].extend(frases)

    fora = {t for t, livre in zip(tokens, livres, strict=True) if not livre} | recusadas
    ditas = [t for t in pergunta.q_or.split(SEPARADOR_OR) if t]
    # Uma palavra de conversa conta se um produto a tiver no nome.
    termos = tuple(
        t
        for t in ditas
        if t not in recusadas and (t not in _DE_CONVERSA or _singular(t) in conhecidos.nomes.keys() - conhecidos.so_conversa)
    )
    no_nome = [
        p
        for t in termos
        if t not in fora or t in _DE_CONVERSA
        for p in conhecidos.nomes.get(_singular(t), ())
        if p in vocabulario
    ]
    outras = [t for t in ditas if t not in fora and t in vocabulario]
    por_saber = [t for t in pergunta.tokens_nao_resolvidos if t not in fora]

    categoria: str | None = None
    # O «de» conta dentro do nome da categoria: «material de construção» (KAM-387).
    com_de = [livre or t == "de" for t, livre in zip(tokens, livres, strict=True)]
    for i, n in _janelas(tokens, com_de):
        frase = " ".join(tokens[i : i + n])
        pedida = next((c for c in sorted(conhecidos.categorias) if frase in NOMES.get(c, ())), None)
        # So quando nao ha mais nada que a loja conheca: «sabao para roupa» e sabao.
        if pedida is not None and not {*no_nome, *outras} - set(frase.split()):
            categoria, no_nome, outras = pedida, [], []
            por_saber = [t for t in por_saber if t not in frase.split()]
            break
    # O nome manda: «frigorifico para casa» e um frigorifico, e nao o que diz «casa» na descricao.
    palavras = tuple(dict.fromkeys(no_nome or outras))
    # Quem pede a categoria inteira («que roupa tem?») nao escolheu um tipo dela.
    tipos, de_que, outras_do_tipo = (
        ((), (), ()) if categoria is not None
        else _tipos_pedidos(tokens, conhecidos, recusadas, fora - recusadas, outros_artigos)
    )
    e_mais: tuple[str, ...] = ()
    if tipos:
        # O tipo diz o que e; o resto do pedido escolhe entre os artigos dele, e larga-se se nenhum o tiver.
        palavras = tuple(p for t in de_que for p in conhecidos.nomes.get(_singular(t), ()) if p in vocabulario)
        e_mais = tuple(p for t in outras_do_tipo for p in conhecidos.nomes.get(_singular(t), ()) if p in vocabulario)
    restricoes = pergunta.restricoes
    return (
        Filtros(
            marcas=tuple(dict.fromkeys(marcas)),
            categoria=categoria,
            caracteristicas=tuple(tuple(dict.fromkeys(f)) for _, f in grupos),
            max_preco_minor=restricoes.max_preco_minor,
            min_preco_minor=restricoes.min_preco_minor,
            sem_marcas=tuple(dict.fromkeys(sem_marcas)),
            sem_caracteristicas=tuple(dict.fromkeys(sem_caracteristicas)),
            com_nao=tuple(dict.fromkeys(com_nao)),
        ),
        Produto(palavras, bool(no_nome), not palavras and not tipos and bool(por_saber), termos, tipos, e_mais),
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


__all__ = ["NOME_DO_TIPO", "PREFIXO_DO_TIPO", "Conhecidos", "FichaNorm", "Filtros", "extrair", "normalizar_ficha", "tsquery"]
