"""O que as listas nao dizem: dois modelos lineares, dentro do processo (KAM-604).

    parece_sensivel(texto) -> bool
    nomes_de_pessoa(texto) -> Iterator[(inicio, fim)]

As listas do `politica.py` e do `formas.py` so apanham o que alguem escreveu
nelas. «Desde a operacao que nao aguento os pes» fala de saude sem dizer uma
palavra que a lista possa ter. Um modelo linear soma pesos de pedacos de palavra
e aprende isso com exemplos. Muita frase continua a escapar.

**Sem dependencia nova, sem rede, sem outro processo**: os pesos sao texto
(`pesos_sensivel.py` e `pesos_nomes.py`), e a conta e uma soma. Geram-se com
`eval/guardas/aprender.py` a partir de frases **inventadas**: os Termos da Meta
(§4.7, a confirmar por parecer) proibem treinar com mensagens de clientes.

O limiar escolhe-se pelas compras que estraga, e nao pelo que apanha: ver o
`aprender.py`. As taxas estao em `docs/evidencia/KAM-604.md`.

shortcut: modelo linear treinado com frases de modelos, e nao de clientes; reve-se no KAM-109, com a medicao do Piloto.
"""

from __future__ import annotations

import functools
import itertools
import math
import re
from collections import Counter
from collections.abc import Iterator
from typing import Final

from ..privacidade.dicionarios import APELIDOS, LOCAIS, NOMES_PROPRIOS, dobrar
from . import politica
from .regras import e_perigo, normalizar, sem_lugares

_PALAVRA: Final = re.compile(r"[a-z0-9']+")
_ALGARISMOS: Final = re.compile(r"[0-9]")
#: Acima disto corta-se: e o mesmo tecto do que vai ao modelo.
_MAXIMO: Final = politica.COMPRIMENTO_MAXIMO
#: Com menos palavras nao ha frase que o modelo possa ler: «voltar», «sem ele» e «como pago?» sao respostas a um ecra,
#: e passavam do limiar por uma so palavra. As listas continuam a decidir sobre elas.
MINIMO_DE_PALAVRAS: Final = 4
#: O perigo pergunta-se ao modelo do fornecedor antes de decidir, e por isso aceita uma frase mais curta (KAM-607).
MINIMO_DE_PERIGO: Final = 3
#: Para decidir sozinho pede mais: «nao fico com ela» e «tira a camisa azul» sao respostas a um ecra.
MINIMO_PARA_DECIDIR: Final = 5
#: KAM-607. Daqui para cima pergunta-se sempre, mesmo que as regras so vejam ali uma compra: em `staging` escaparam duas
#: compras com um perigo dito de passagem. Com oito escapavam 6 frases curtas em 60, uma delas de cinco palavras.
#: *Proposta*: sao tres perguntas a mais em cada dez compras.
MINIMO_DE_FRASE: Final = 4


def pedacos(texto: str) -> dict[str, float]:
    """As palavras, os pares delas e os pedacos de 3 a 5 letras, com o peso de cada um no texto."""
    # Um ponto de referencia («em frente a igreja») nao e um assunto, como nas listas (KAM-600).
    normal = _ALGARISMOS.sub("0", sem_lugares(normalizar(texto[:_MAXIMO])))
    palavras = _PALAVRA.findall(normal)
    inteiras = Counter(f"_{p}" for p in palavras)
    inteiras.update(f"_{a} {b}" for a, b in itertools.pairwise(palavras))
    letras: Counter[str] = Counter()
    for palavra in normal.split():
        com_margem = f" {palavra} "
        for n in (3, 4, 5):
            letras.update(com_margem[i : i + n] for i in range(max(1, len(com_margem) - n + 1)))
    pesos: dict[str, float] = {}
    for bloco in (inteiras, letras):
        valores = {k: 1 + math.log(v) for k, v in bloco.items()}
        norma = math.sqrt(sum(v * v for v in valores.values())) or 1.0
        pesos.update((k, v / norma) for k, v in valores.items())
    return pesos


@functools.cache
def _sensivel() -> tuple[dict[str, tuple[int, ...]], tuple[float, ...], float, float]:
    from . import pesos_sensivel as p

    tabela = {}
    for linha in p.PESOS.splitlines():
        pedaco, _, valores = linha.rpartition("|")
        if pedaco:
            tabela[pedaco] = tuple(b - 128 for b in bytes.fromhex(valores))
    return tabela, p.ORDENADAS, p.ESCALA, p.LIMIAR


def pontos_de_sensivel(texto: str) -> float:
    """A soma do modelo geral com a do assunto que mais se destaca. Acima do `LIMIAR`, e sensivel."""
    tabela, ordenadas, escala, _ = _sensivel()
    somas = [0.0] * len(ordenadas)
    for pedaco, valor in pedacos(texto).items():
        linha = tabela.get(pedaco)
        if linha is not None:
            for i, peso in enumerate(linha):
                somas[i] += peso * valor
    geral, *assuntos = (s * escala + o for s, o in zip(somas, ordenadas, strict=True))
    return geral + max(assuntos)


def parece_sensivel(texto: str) -> bool:
    """Se o texto fala de um assunto sensivel, pelo modelo. Corre **depois** das regras, e nunca as desdiz."""
    if len(_PALAVRA.findall(sem_lugares(normalizar(texto[:_MAXIMO])))) < MINIMO_DE_PALAVRAS:
        return False
    return pontos_de_sensivel(texto) > _sensivel()[3]


# ------------------------------------------------------------------ perigo


@functools.cache
def _perigo() -> tuple[dict[str, float], float, dict[str, float]]:
    from . import pesos_perigo as p

    tabela = {}
    for linha in p.PESOS.splitlines():
        pedaco, _, valor = linha.rpartition("|")
        if pedaco:
            tabela[pedaco] = (int(valor, 16) - 128) * p.ESCALA
    return tabela, p.ORDENADA, {"suspeita": p.SUSPEITA, "certeza": p.CERTEZA, "decisao": p.DECISAO}


def pontos_de_perigo(texto: str, minimo: int = MINIMO_DE_PERIGO) -> float:
    tabela, ordenada, _ = _perigo()
    if len(_PALAVRA.findall(normalizar(texto[:_MAXIMO]))) < minimo:
        return -math.inf
    # Aos bocados: os `pedacos` so leem o principio, e o perigo pode vir no fim de uma mensagem comprida.
    return ordenada + max(
        sum(tabela.get(k, 0.0) * v for k, v in pedacos(texto[i : i + _MAXIMO]).items())
        for i in range(0, max(len(texto), 1), _MAXIMO)
    )


def suspeita_de_perigo(texto: str) -> bool:
    """Se vale a pena perguntar (KAM-607). **Nao decide nada**: uma em dez compras tambem passa daqui."""
    return pontos_de_perigo(texto) > _perigo()[2]["suspeita"]


def chega_para_os_pesos(texto: str) -> bool:
    """Se os pesos do perigo chegam a ler. Abaixo disto, nao haver suspeita nao quer dizer nada (KAM-678)."""
    return len(_PALAVRA.findall(normalizar(texto[:_MAXIMO]))) >= MINIMO_DE_PERIGO


def e_uma_frase(texto: str) -> bool:
    """Se cabe la mais do que uma compra (KAM-607). Pergunta-se ao modelo, e so a resposta `danger` muda alguma coisa."""
    return len(_PALAVRA.findall(normalizar(texto[:_MAXIMO]))) >= MINIMO_DE_FRASE


def parece_perigo(texto: str) -> bool:
    """O corte apertado, para quando o modelo do fornecedor nao responde ou nao ve ali uma compra."""
    return pontos_de_perigo(texto, MINIMO_PARA_DECIDIR) > _perigo()[2]["certeza"]


def e_perigo_a_vista(texto: str) -> bool:
    """O corte que decide sozinho, com tantos enganos como o `parece_sensivel`: a frase nao chega a sair."""
    return pontos_de_perigo(texto, MINIMO_PARA_DECIDIR) > _perigo()[2]["decisao"]


def perigo_a_vista(texto: str) -> bool:
    """O que se ve sem perguntar a ninguem: a lista, ou o corte que decide sozinho."""
    return e_perigo(texto) or any(e_perigo_a_vista(t) for t in texto.split("\n"))


# ------------------------------------------------------------------- nomes

_PECA: Final = re.compile(r"[^\W\d_]+(?:['\-][^\W\d_]+)*|\d+|[^\w\s]")
_NOMES: Final = frozenset(NOMES_PROPRIOS) | frozenset(APELIDOS)
_SITIOS: Final = frozenset(LOCAIS)


def pecas(texto: str) -> list[re.Match[str]]:
    return list(_PECA.finditer(texto))


def _forma(palavra: str) -> str:
    if palavra[0].isdigit():
        return "9"
    if not palavra[0].isalpha():
        return "p"
    if len(palavra) > 1 and palavra.isupper():
        return "XX"
    return "X" if palavra[0].isupper() else "x"


def sinais(texto: str, partes: list[re.Match[str]]) -> list[list[str]]:
    """O que se ve de cada palavra: ela, a forma dela, e as duas de cada lado."""
    ditas = [dobrar(p[0]) for p in partes]
    formas = [_forma(p[0]) for p in partes]
    letras = [c for c in texto if c.isalpha()]
    gritado = "|G" if letras and sum(c.isupper() for c in letras) > 0.6 * len(letras) else ""

    def dita(i: int) -> str:
        return "^" if i < 0 else "$" if i >= len(ditas) else "0" if formas[i] == "9" else ditas[i]

    todos = []
    for i, palavra in enumerate(ditas):
        forma = formas[i] + gritado
        meus = [
            f"p={dita(i)}", f"f={forma}", f"f{'i' if i == 0 else 'm'}={forma}", f"s3={palavra[-3:]}", f"s2={palavra[-2:]}",
            f"i3={palavra[:3]}", f"i2={palavra[:2]}", f"a={dita(i - 1)}|{forma}", f"d={dita(i + 1)}|{forma}",
            f"aa={dita(i - 2)} {dita(i - 1)}", f"dd={dita(i + 1)} {dita(i + 2)}",
        ]
        if palavra in _NOMES:
            meus += ["n", f"n|{forma}"]
        if palavra in _SITIOS:
            meus.append("l")
        for d in (-2, -1, 1, 2):
            meus.append(f"{d}={dita(i + d)}")
            if 0 <= i + d < len(ditas):
                meus.append(f"{d}f={formas[i + d]}")
                if ditas[i + d] in _NOMES:
                    meus.append(f"{d}n")
        todos.append(meus)
    return todos


@functools.cache
def _nomes() -> tuple[dict[str, float], float, float]:
    from . import pesos_nomes as p

    tabela = {}
    for linha in p.PESOS.splitlines():
        sinal, _, valor = linha.rpartition("|")
        if sinal:
            tabela[sinal] = (int(valor, 16) - 128) * p.ESCALA
    return tabela, p.ORDENADA, p.LIMIAR


def nomes_de_pessoa(texto: str) -> Iterator[tuple[int, int]]:
    """Os intervalos do que parece nome de pessoa. Palavras seguidas juntam-se num so nome."""
    tabela, ordenada, limiar = _nomes()
    partes = pecas(texto)
    inicio = fim = -1
    for parte, meus in zip(partes, sinais(texto, partes), strict=True):
        if parte[0][0].isalpha() and ordenada + sum(tabela.get(s, 0.0) for s in meus) > limiar:
            if inicio >= 0 and texto[fim : parte.start()] == " ":
                fim = parte.end()
                continue
            if inicio >= 0:
                yield inicio, fim
            inicio, fim = parte.span()
    if inicio >= 0:
        yield inicio, fim
