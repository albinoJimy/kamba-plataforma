"""O que o cliente **escreve** sobre o carrinho que tem a espera (KAM-392), lido por regras.

O caminho de alterar e de remover e a lista (KAM-375). Isto le as frases de quem escreve em
vez de tocar, porque sem elas o turno fazia o contrario do pedido: «nao quero o perfume»
largava os tres artigos, «afinal so 1 camisa» juntava mais uma, e «tira o arroz» podia sair do
modelo como uma compra. **Nenhuma encomenda se cria por texto**: «finalizar» mostra o resumo.

shortcut: uma mensagem trata uma linha do carrinho, e so com o carrinho a espera; o que nao
casar segue as regras de sempre. Revê-se com as frases que a medicao em `staging` mostrar.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Final

from .apoio import Dependencias, _mensagens_deste_turno
from .escolha import _ACRESCENTA, _DE_RESPOSTA, _so_fala_do_artigo
from .leitura import (
    _CORTESIA,
    _SEM_ARTIGO,
    aceitou_o_colega,
    e_saudacao,
    intencao_por_regras,
    pediu_cancelamento,
    sem_acento_minusculo,
)
from .linhas import carrinho_de_partida
from .quantidade import ler_quantidade, nucleo_do_nome, palavras_soltas

_REMOVER: Final = re.compile(r"\b(?:tira|tire|tirar|retira\w*|retire|remov\w+|apaga\w*)\b")
_ALTERAR: Final = re.compile(r"\b(?:alter(?:a|ar|e|o)|mud(?:a|ar|e|o)|corrig\w+)\b")
_CORRIGE: Final = re.compile(r"\b(?:afinal|so|apenas|em vez|digo|alias)\b|^\W*nao\W")
#: «altera o arroz para 3»: o `quantidade.py` le esse «para» como rotulo de outra coisa.
_PASSA_A: Final = re.compile(r"\bpara (\d{1,4})\W*$")
_DEPOIS_DE_CORRIGIR: Final = re.compile(r"\bnao quero\b.*\bquero\b(.*)$")
_TUDO: Final = re.compile(r"\b(?:tudo|todos|todas)\b")
_NENHUMA: Final = re.compile(r"^\W*(?:0|zero|nenhum|nenhuma)\W*$")
_VER: Final = re.compile(
    r"\b(?:ver|mostra\w*) (?:o )?(?:meu )?carrinho\b|\bo que (?:tenho|esta) no (?:meu )?carrinho\b|"
    r"^\W*(?:o )?(?:meu )?carrinho\W*$|\bquanto (?:fica|e|da|custa) (?:isso )?(?:tudo|ao todo)\b|"
    r"\bquanto (?:fica|e|da) (?:o )?total\b|"
    r"^\W*(?:quero )?(?:finaliz\w+|confirm\w+|fechar?|concluir)(?: (?:a compra|o pedido|a encomenda))?\W*$|"
    r"^\W*(?:nao(?: quero)? |e )?(?:mais nada|so isso|tudo)\W*$"
)
_SIM: Final = re.compile(r"^\W*(?:sim|ok|okay|quero|certo|esta bem|pode ser|sim,? quero)\W*$")
#: As palavras de um «altera a quantidade» ou «remover um artigo» que nao nomeiam nada.
_DO_CARRINHO: Final = frozenset("carrinho item itens linha compra pedido lista coisa".split())


def pedido_escrito(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any] | None:
    """`{accao, sku, n, repetir}` do que o cliente escreveu sobre o carrinho, ou `None`.

    `accao`: `ver`, `alterar`, `remover`, `juntar` ou `qtd` (o total da linha). `repetir`: a mensagem
    trazia tambem outro pedido, que fica por tratar e se diz.
    """
    if estado.get("input_kind") != "text" or estado.get("stage") != "awaiting_confirm":
        return None
    vivo = carrinho_de_partida(deps, estado)
    if vivo is None:
        return None
    textos = _mensagens_deste_turno(estado)
    if any(intencao_por_regras(t) == "humano" for t in textos):
        return None
    for i, texto in enumerate(textos):
        lido = _ler(estado, vivo, texto)
        if lido is None:
            continue
        outros = [t for j, t in enumerate(textos) if j != i]
        lido["repetir"] = lido["repetir"] or any(
            not (_CORTESIA.match(sem_acento_minusculo(t)) or e_saudacao(t)) for t in outros
        )
        return lido
    return None


def _ler(estado: Mapping[str, Any], vivo: Mapping[str, Any], texto: str) -> dict[str, Any] | None:
    dito = sem_acento_minusculo(texto)
    ultima = estado.get("ultima_oferta") or {}
    qtys = {str(l["sku"]): int(l["qty"]) for l in vivo["linhas"]}

    def pedir(accao: str, sku: str | None = None, n: int | None = None) -> dict[str, Any]:
        if sku is None and accao != "ver" and len(qtys) == 1:
            sku = next(iter(qtys))
        return {"accao": accao, "sku": sku, "n": n, "repetir": False}

    mostrado = ultima["sku"] if ultima.get("alterar") and ultima.get("sku") in qtys else None
    if mostrado and _NENHUMA.match(dito):
        return pedir("remover", mostrado)
    if _VER.search(dito):
        return pedir("ver")
    if _SIM.match(dito) and not ultima.get("sku") and not aceitou_o_colega(estado, texto):
        return pedir("ver")

    nomeados = _nomeados(vivo, dito)
    sku = nomeados[0] if len(nomeados) == 1 else None
    nome = next((o["nome"] for o in vivo["ofertas"] if o["sku"] == sku), "")
    n = ler_quantidade(texto, nome, resposta=True).valor if sku else None
    so_dele = sku is not None and _so_fala_do_artigo(dito, nome)
    tira, muda = bool(_REMOVER.search(dito)), bool(_ALTERAR.search(dito))

    if pediu_cancelamento(texto) and (nomeados or re.search(r"\bnao quero\b.*\d", dito)):
        depois = _DEPOIS_DE_CORRIGIR.search(dito)
        novo = ler_quantidade(depois[1], nome, resposta=True).valor if depois else None
        if novo is not None and _so_fala_do_artigo(depois[1], nome):  # type: ignore[index]
            # «nao quero 2 perfumes, quero 3»: o numero novo e do mesmo artigo.
            return pedir("qtd", sku or mostrado, novo) if sku or mostrado else pedir("alterar")
        if not nomeados:
            return pedir("alterar")
        lido = pedir("remover", sku)
        # «ja nao quero a camisa, quero o vestido»: o segundo pedido fica por tratar.
        lido["repetir"] = depois is not None
        return lido
    if tira or muda:
        if not nomeados and _TUDO.search(dito):
            return pedir("ver")  # o «Cancelar» que larga tudo esta no resumo
        if not nomeados:
            return pedir("remover" if tira else "alterar") if _so_do_carrinho(dito) else None
        if sku is None:
            return pedir("remover" if tira else "alterar")
        if tira:
            # «tira 1 camisa» de tres deixa duas; sem numero, sai a linha.
            resta = 0 if n is None else qtys[sku] - n
            return pedir("qtd", sku, resta) if resta > 0 else pedir("remover", sku)
        passa = _PASSA_A.search(dito)
        n = int(passa[1]) if passa else n
        return pedir("qtd", sku, n) if n else pedir("alterar", sku)
    if _ACRESCENTA.search(dito) and "?" not in texto:
        # «mais 2» logo a seguir ao resumo, ou «mais uma camisa azul».
        alvo = sku if so_dele else mostrado if _so_fala_do_artigo(dito, "") else None
        mais = ler_quantidade(texto, nome, resposta=True).valor
        if alvo and mais:
            return pedir("juntar", alvo, mais)
    if not so_dele:
        return None
    if ultima.get("escolher") in ("alterar", "remover"):
        # A resposta escrita a «que artigo?».
        if ultima["escolher"] == "remover" or n is None:
            return pedir(ultima["escolher"], sku)
        return pedir("qtd", sku, n)
    if n is not None and _CORRIGE.search(dito):
        return pedir("qtd", sku, n)
    return None


def _nomeados(vivo: Mapping[str, Any], dito: str) -> list[str]:
    """Os `sku` do carrinho que o texto nomeia: os que casam mais palavras do nome."""
    palavras = set(palavras_soltas(dito))
    casam = {str(o["sku"]): len(nucleo_do_nome(o["nome"]) & palavras) for o in vivo["ofertas"]}
    melhor = max(casam.values(), default=0)
    return [s for s, quantas in casam.items() if melhor and quantas == melhor]


def _so_do_carrinho(dito: str) -> bool:
    """Se o texto so tem palavras do carrinho: «tira uma foto» e «mudar a morada» nao sao dele."""
    return all(
        p in _SEM_ARTIGO | _DE_RESPOSTA | _DO_CARRINHO
        or p + "s" in _SEM_ARTIGO
        or _REMOVER.fullmatch(p)
        or _ALTERAR.fullmatch(p)
        for p in palavras_soltas(dito)
    )
