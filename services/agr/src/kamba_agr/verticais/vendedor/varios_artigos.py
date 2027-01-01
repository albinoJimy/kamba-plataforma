"""Mais do que um artigo na mesma frase: «quero comprar uma camisa azul e um perfume rosa» (KAM-598).

A pesquisa le a frase inteira e devolve os dois; o `cart_build` punha no carrinho o primeiro e calava o outro.
Aqui a frase parte-se pelos pedidos que traz, cada um com a quantidade dele, e pesquisa-se um de cada vez.

**So vai ao carrinho o que o nome do artigo diz por inteiro.** «uma camisa azul e uma preta» nao diz preta de que:
esse fica de fora, e o cliente le que falta um. Juntar o errado era pior do que perguntar.

Partir uma frase e uma suspeita e nao uma certeza («conjunto de uma panela e uma tampa»): quem chama so a segue
quando o artigo achado com a frase inteira nao tem todas as palavras dela.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final

from ...validador.normalizacao import PALAVRAS_DE_NUMERO
from .apoio import Dependencias, _com_retry, _invocar
from .leitura import _SEM_ARTIGO, sem_acento_minusculo
from .quantidade import ler_quantidade, palavras_soltas

#: Quantos se juntam de uma vez. *Proposta*: cada um e uma pesquisa, dentro do prazo do turno.
MAXIMO_DE_ARTIGOS_NA_FRASE: Final = 5

_NUMERO: Final = "|".join(sorted((p for p in PALAVRAS_DE_NUMERO if p != "e"), key=len, reverse=True))
#: Um pedido novo comeca pela quantidade dele: «e um perfume», «, 2 saias», «e mais uma saia».
_OUTRO_PEDIDO: Final = re.compile(
    rf"\s*(?:[,;+\n]\s*(?:e\s+)?|\s+e\s+|\s+mais\s+)(?:(?:tambem|mais|quero|queria)\s+)*(?=(?:{_NUMERO}|\d{{1,3}})\s+[a-z])"
)


#: Um corte sem numero a frente: «camisa azul e perfume rosa». So vale se os dois se acharem.
_TALVEZ_OUTRO: Final = re.compile(
    r"\s*[,;+\n]\s*(?:e\s+)?|\s+(?:e|mais|com)\s+(?:(?:tambem|mais|quero|queria|o|a|os|as)\s+)*|\s+(?=\d{1,2}\s+[a-z]{3})"
)
#: O que se diz a volta do pedido e nao nomeia nada: «para a minha mãe», «quanto fica?».
_A_VOLTA: Final = re.compile(
    r"[\s,.;]*(?:\be\s+)?\bquanto\s+(?:e|fica|custa|da|sao|ficam|custam|pago)\b[^,;\n]*$|"
    r"\b(?:para|pra|pro)\s+(?:(?:a|o|as|os)\s+)?(?:minhas?|meus?|nossas?|nossos?)\s+\w+|\b(?:para|pra)\s+(?:amanha|hoje|mim|logo|ja)\b|"
    # KAM-631. «pra levantar hoje», «para entrega amanhã de manhã»: o modo pergunta-se depois do resumo.
    r"\b(?:para|pra)\s+(?:(?:eu|ir|vir|a|me)\s+)*(?:levantar|levantamento|buscar|recolher|entregar(?:em)?|entrega|levar)\b"
    r"(?:\s+(?:ja|hoje|amanha|agora|logo|ai|aqui|ainda|de\s+(?:manha|tarde|noite)|(?:a|na|da)\s+(?:tarde|noite|loja)|(?:em|ao)\s+(?:casa|domicilio)|"
    r"(?:na|no|ate)\s+(?:segunda|terca|quarta|quinta|sexta|sabado|domingo)(?:-feira|\s+feira)?|(?:as|pelas)\s+\d{1,2}(?:\s*h(?:oras)?|[:h]\d{2})?\b))*"
)
#: «suporte para 2 televisores», «mochila para levar 2 portáteis», «faqueiro com 6 colheres»: o numero descreve o artigo.
_DESCREVE: Final = re.compile(
    rf"\b(?:{_NUMERO}|\d{{1,3}})\s+[a-z]+(?:\s+(?!(?:e|mais)\b)[a-z]+){{0,3}}?\s+"
    rf"(?:com|(?:para|pra|pro)(?:\s+(?!(?:e|mais|as|pelas)\b)[a-z]+){{0,2}})\s+(?=(?!uma?\b)(?:{_NUMERO}|\d{{1,3}})\b)"
)
_NAO_NOMEIAM: Final = frozenset(
    "vou vamos bom boa bons boas dia dias tarde tardes noite noites ola oi alo mano mana amigo amiga irmao irma "
    "senhor senhora tudo bem obrigado obrigada amanha hoje gostava gostaria ai aqui se poder puder desejo desejava enganei errei engano afinal desculpe desculpa".split()
)
#: «5 kg de arroz»: a quantidade e de uma medida, e a loja pode vender sacos de 25.
_PEDE_A_MEDIDA: Final = re.compile(r"\b\d+(?:[.,]\d+)?\s*(?:kg|kgs|quilos?|l|lt|litros?|metros?|m)\s+(?:de|do|da)\b")


def _descreve(dito: str) -> Callable[[int], bool]:
    """Se uma posicao cai num numero que descreve o artigo, e nao num pedido novo."""
    trocos = [m.span() for m in _DESCREVE.finditer(dito)]
    return lambda posicao: any(inicio <= posicao < fim for inicio, fim in trocos)


def _limpa(texto: str) -> tuple[str, str]:
    """`(a frase sem o que se diz a volta, a mesma sem acentos)`, com as mesmas posicoes."""
    limpo = texto.strip()
    dito = sem_acento_minusculo(limpo)
    if len(dito) != len(limpo):
        return limpo, ""
    descreve = _descreve(dito)
    for a_mais in reversed([m for m in _A_VOLTA.finditer(dito) if not descreve(m.start())]):
        limpo, dito = (t[: a_mais.start()] + t[a_mais.end() :] for t in (limpo, dito))
    return limpo, dito


def _partir(texto: str, corte: re.Pattern[str]) -> tuple[str, ...]:
    limpo, dito = _limpa(texto)
    if not dito or "?" in limpo:
        return (texto,)
    partes, inicio, descreve = [], 0, _descreve(dito)
    for achado in corte.finditer(dito):
        if descreve(achado.start()):
            continue
        partes.append(limpo[inicio : achado.start()].strip())
        inicio = achado.end()
    partes.append(limpo[inicio:].strip())
    # Uma saudacao ou um «obrigado» nao sao um pedido.
    partes = [p for p in partes if re.search(r"\w", p) and not _so_cortesia(p)]
    # «uma camisa azul, 2 unidades»: a segunda parte nao nomeia nada, e a frase e de um so artigo.
    if len(partes) < 2 or not all(_palavras_do_artigo(p) for p in partes):
        return (texto,)
    return tuple(partes)


def _so_cortesia(parte: str) -> bool:
    palavras = re.findall(r"\w+", sem_acento_minusculo(parte))
    return all(p in _NAO_NOMEIAM or p in ("por", "favor", "pfv", "quero", "queria", "me", "eu", "que", "e", "mais", "tambem") for p in palavras)


def pedidos_da_frase(texto: str) -> tuple[str, ...]:
    """Os pedidos da frase, pela ordem. Uma so parte, a frase inteira, se nao traz mais do que um artigo."""
    return _partir(texto, _OUTRO_PEDIDO)


def talvez_varios(texto: str) -> tuple[str, ...]:
    """O mesmo sem numeros a separar: «camisa azul e perfume rosa». «Camisa preta e branca» tambem se parte aqui,
    e por isso so se segue se cada parte achar um artigo."""
    return _partir(texto, _TALVEZ_OUTRO)


def _singular(palavra: str) -> str:
    """«azuis» e «azul», «carregadores» e «carregador», «garrafões» e «garrafão»: o `palavras_soltas` so tira o «s».

    So serve para comparar, e aplica-se aos dois lados: «torre» fica «torr» no pedido e no nome.
    """
    for plural, singular in ((r"(\w+[aeou])i", "l"), (r"(\w+[rz])e", ""), (r"(\w+)[ao]e", "ao"), (r"(\w+[aeiou])n", "m")):
        lido = re.fullmatch(plural, palavra)
        if lido:
            return lido[1] + singular
    return palavra


def _palavras_do_artigo(texto: str) -> list[str]:
    return _que_nomeiam(_limpa(texto)[1] or texto)


def _que_nomeiam(texto: str) -> list[str]:
    return [
        _singular(p)
        for p in palavras_soltas(texto)
        if not {p, p + "s"} & _SEM_ARTIGO and not {p, p + "s"} & _NAO_NOMEIAM
    ]


def diz_o_artigo(pedido: str, nome: str) -> bool:
    """Se o nome do artigo tem todas as palavras do pedido, e uma so palavra e a primeira dele."""
    pedidas, do_nome = _palavras_do_artigo(pedido), [_singular(p) for p in palavras_soltas(nome)]
    if not pedidas or not set(pedidas) <= set(do_nome):
        return False
    # A primeira palavra do nome, e nao a primeira que sobra: «Meia Branca» nao e «uma branca».
    primeira = re.search(r"[a-z0-9]+", sem_acento_minusculo(nome))
    return len(set(pedidas)) > 1 or (primeira is not None and pedidas[0] in map(_singular, palavras_soltas(primeira[0])))


async def procurar_os_artigos(
    deps: Dependencias, estado: Mapping[str, Any], pedidos: Sequence[str]
) -> tuple[list[tuple[Mapping[str, Any], int]], int]:
    """`(os achados com a quantidade, quantos ficaram por achar)`. Na duvida, por achar."""
    from .pesquisa import _query_de
    from .variantes import a_combinacao

    achados: dict[str, tuple[Mapping[str, Any], int]] = {}
    por_achar = len(pedidos[MAXIMO_DE_ARTIGOS_NA_FRASE:])
    for pedido in pedidos[:MAXIMO_DE_ARTIGOS_NA_FRASE]:
        if _PEDE_A_MEDIDA.search(sem_acento_minusculo(pedido)):
            por_achar += 1
            continue
        lido = await _com_retry(
            lambda pedido=pedido: _invocar(deps, estado, "search_catalog", {"query": _query_de(pedido)})
        )
        candidatos = [] if not lido.ok or lido.data.get("so_parecidos") else [
            c
            for c in lido.data.get("candidatos") or ()
            if float(c.get("score", 0)) >= deps.limiar_idx and diz_o_artigo(pedido, str(c.get("nome") or ""))
        ]
        # O nome le-se inteiro: um «Saco para entrega» nao e so um saco (KAM-631).
        inteiros = [c for c in candidatos if set(_que_nomeiam(str(c["nome"]))) == set(_palavras_do_artigo(pedido))]
        escolhidos = inteiros or candidatos
        quantidade = ler_quantidade(pedido, str(escolhidos[0]["nome"])) if escolhidos else None
        if (
            len(escolhidos) != 1
            or quantidade.duvida  # type: ignore[union-attr]
            or escolhidos[0].get("preco_tipo") == "sob_consulta"
        ):
            por_achar += 1
            continue
        artigo, _, por_dizer, _ = await a_combinacao(deps, estado, escolhidos[0], pedido)
        if por_dizer is not None:  # falta a cor ou o tamanho, que se pergunta um artigo de cada vez
            por_achar += 1
            continue
        sku = str(artigo["sku"])
        antes = achados[sku][1] if sku in achados else 0
        achados[sku] = (artigo, antes + (quantidade.valor or 1))  # type: ignore[union-attr]
    return list(achados.values()), por_achar


__all__ = ["MAXIMO_DE_ARTIGOS_NA_FRASE", "diz_o_artigo", "pedidos_da_frase", "procurar_os_artigos", "talvez_varios"]
