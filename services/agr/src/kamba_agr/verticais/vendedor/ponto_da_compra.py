"""Em que ponto esta a compra: o que falta ao carrinho para se poder confirmar (KAM-589).

**Calcula-se em cada leitura e nunca se guarda.** O passo do KAM-416 e o que o ultimo turno fez, e uma pesquisa
muda-o com o carrinho ainda aberto; o `stage` so tem quatro valores. Quem precisa de saber o que falta le aqui.

    um carrinho vivo   -> o primeiro que falta: a entrega, o ponto de levantamento, os dados, ou so confirmar
    sem carrinho       -> o artigo que se esta a escolher, um pedido por pagar, ou nada

O carrinho vale mais do que o `stage`: depois de um colega fechar a conversa o `stage` fica `done` com o carrinho
ainda aberto, e o carrinho e que o cliente perdia. Um cuja criacao ficou incerta conta como nenhum, pelo
`carrinho_vivo`, e quem o esclarece e o `incerta.py`.

Diz so da compra. Quem tem a palavra e do modo da conversa, e o que ja se encomendou e do COM: `POR_PAGAR` quer
dizer que a conversa acabou de registar um pedido, e **nao** que falta paga-lo. Isso pergunta-se a cobranca (KAM-383).

A tabela do que cada ponto faz a cada frase e o `tests/test_tabela_da_compra.py`.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from . import entrega, identificacao
from .apoio import Dependencias
from .escolha import _largada, _ultima_oferta_valida
from .linhas import carrinho_vivo
from .variantes import guardada

SEM_CARRINHO: Final = "sem_carrinho"
VARIANTE: Final = "variante"
QUANTIDADE: Final = "quantidade"
POR_PAGAR: Final = "por_pagar"

MODALIDADE: Final = "modalidade"
ZONA: Final = "zona"
BAIRRO: Final = "bairro"
MORADA: Final = "morada"
PONTO_DE_LEVANTAMENTO: Final = "ponto_de_levantamento"
NOME: Final = "nome"
CONTACTO: Final = "contacto"
OUTROS_DADOS: Final = "outros_dados"
POR_CONFIRMAR: Final = "por_confirmar"

#: Ha artigos que se perdem se a conversa os largar.
COM_CARRINHO: Final = frozenset(
    (MODALIDADE, ZONA, BAIRRO, MORADA, PONTO_DE_LEVANTAMENTO, NOME, CONTACTO, OUTROS_DADOS, POR_CONFIRMAR)
)
SEM_NADA_A_PERDER: Final = frozenset((SEM_CARRINHO, VARIANTE, QUANTIDADE, POR_PAGAR))
PONTOS: Final = COM_CARRINHO | SEM_NADA_A_PERDER

#: O que falta da entrega. Com a morada por guardar, a zona esta dita e o COM nao respondeu: e nela que se esta.
_DA_ENTREGA: Final = {
    entrega.MODALIDADE: MODALIDADE,
    entrega.ZONA: ZONA,
    entrega.POR_GUARDAR: ZONA,
    entrega.BAIRRO: BAIRRO,
    entrega.REFERENCIA: MORADA,
    entrega.A_CONFIRMAR: MORADA,
}
_DOS_DADOS: Final = {"nome": NOME, "numero": CONTACTO, identificacao.OUTRO_NUMERO: CONTACTO}


def ponto_da_compra(deps: Dependencias, estado: Mapping[str, Any]) -> str:
    """Um dos `PONTOS`. O carrinho vale mais do que tudo: e o que se pode perder."""
    carrinho = carrinho_vivo(deps, estado)
    if carrinho is not None:
        return _do_carrinho(deps, estado, carrinho)
    if (guardada(deps, estado) or {}).get("pergunta"):
        return VARIANTE
    if _ultima_oferta_valida(deps, estado) is not None and not _largada(deps, estado):
        return QUANTIDADE  # um artigo a vista: «2» compra dois, com a pergunta feita ou por fazer
    return POR_PAGAR if registou_um_pedido(estado) else SEM_CARRINHO


def registou_um_pedido(estado: Mapping[str, Any]) -> bool:
    """Se a conversa registou um pedido e ainda o acompanha, tambem com outro artigo ja a ser escolhido."""
    return estado.get("stage") == "awaiting_payment"


def _do_carrinho(deps: Dependencias, estado: Mapping[str, Any], carrinho: Mapping[str, Any]) -> str:
    if carrinho.get("acima_do_maximo"):
        return POR_CONFIRMAR  # KAM-682: falta mudar uma linha, e mais nada se pergunta ate la
    falta = entrega.entrega_em_falta(deps, carrinho)
    if falta is not None:
        return da_entrega(falta)
    if carrinho.get("ponto_em_falta"):
        return PONTO_DE_LEVANTAMENTO
    passo = identificacao.passo_aberto(estado, deps.relogio())
    # Falta confirmar, e aqui cabem tambem o meio de pagamento e a mudanca de uma linha: di-los a ultima pergunta.
    return POR_CONFIRMAR if passo is None else dos_dados(passo)


def da_entrega(falta: str) -> str:
    """O ponto de uma pergunta da entrega."""
    return _DA_ENTREGA[falta]


def dos_dados(passo: str) -> str:
    """O ponto de uma pergunta dos dados do cliente."""
    return _DOS_DADOS.get(passo, OUTROS_DADOS)


__all__ = [
    "BAIRRO",
    "COM_CARRINHO",
    "CONTACTO",
    "MODALIDADE",
    "MORADA",
    "NOME",
    "OUTROS_DADOS",
    "PONTOS",
    "PONTO_DE_LEVANTAMENTO",
    "POR_CONFIRMAR",
    "POR_PAGAR",
    "QUANTIDADE",
    "SEM_CARRINHO",
    "SEM_NADA_A_PERDER",
    "VARIANTE",
    "ZONA",
    "da_entrega",
    "dos_dados",
    "ponto_da_compra",
    "registou_um_pedido",
]
