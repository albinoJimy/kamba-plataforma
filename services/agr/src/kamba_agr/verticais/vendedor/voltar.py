"""«voltar»: o passo anterior da compra, e mais nenhum sitio o decide (KAM-671).

O que se escreve vale por um toque que ja existe (`modo:mudar`, `zona:atras`, `cart:rever:`, `cart:abrir:`): cada no
continua a fazer o que fazia com ele. Nenhum destes toques larga o carrinho nem regista um pedido.

Com outra coisa a vista por cima da pergunta (o menu, um produto, «quer esvaziar?»), «voltar» fecha-a: o passo e o
mesmo, e a pergunta dele repete-se. So com a pergunta a vista se recua.

«sair» fica de fora: nao se sabe se quem o escreve quer recuar ou largar a compra.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from ...escolhas import Aberta
from ...saida import (
    MODO_POR_MUDAR,
    OPCAO_VER_O_MENU,
    PREFIXO_DE_ABRIR,
    PREFIXO_DE_MUDAR,
    PREFIXO_DE_REVER,
    ZONA_ATRAS,
)
from ...tls.contexto import PREFIXO_DE_CONFIRMACAO
from .apoio import Dependencias, _botao_do_turno, _mensagens_deste_turno, resposta_anterior
from .entrega import escolha_de
from .leitura import _CORTESIA, e_saudacao, frase_limpa, recua, sem_acento_minusculo
from .linhas import AVISO_DO_PONTO, carrinho_vivo
from .ponto_da_compra import (
    BAIRRO,
    MODALIDADE,
    MORADA,
    PONTO_DE_LEVANTAMENTO,
    POR_CONFIRMAR,
    ZONA,
    ponto_da_compra,
)
from .textos import FRASE_DO_AVISO, TEXTOS_DA_ENTREGA

_DA_ZONA: Final = ("qual_zona", "ou_levantar", "ou_um_colega")
#: O que o ecra diz quando a pergunta do ponto esta a vista. Lemos o texto: as opcoes abertas saltam os ecras so de saidas.
_PERGUNTAM: Final[dict[str, tuple[str, ...]]] = {
    MODALIDADE: (TEXTOS_DA_ENTREGA["qual_modalidade"],),
    ZONA: tuple(TEXTOS_DA_ENTREGA[t] for t in _DA_ZONA),
    BAIRRO: (TEXTOS_DA_ENTREGA["qual_bairro"], TEXTOS_DA_ENTREGA["escreva_o_bairro"]),
    MORADA: (TEXTOS_DA_ENTREGA["referencia"], TEXTOS_DA_ENTREGA["e_esta_a_morada"].split("\n")[0]),
    PONTO_DE_LEVANTAMENTO: tuple(FRASE_DO_AVISO[a] for a in AVISO_DO_PONTO.values()),
}


def pediu_para_voltar(estado: Mapping[str, Any]) -> bool:
    """Se o que o cliente escreveu neste turno foi «voltar», com ou sem uma saudacao ou uma cortesia."""
    if _botao_do_turno(estado) or estado.get("input_kind") not in ("text", "audio"):
        return False
    ditas = _mensagens_deste_turno(estado)
    recuam = [recua(t) for t in ditas]
    return any(recuam) and all(
        r or e_saudacao(t) or _CORTESIA.match(sem_acento_minusculo(t)) for r, t in zip(recuam, ditas, strict=True)
    )


def _a_vista(estado: Mapping[str, Any], ponto: str, aberta: Aberta | None) -> bool:
    """Se a ultima coisa que o cliente leu foi a pergunta do ponto em que esta."""
    ultima = resposta_anterior(estado)
    if ponto == POR_CONFIRMAR:
        return "Total" in ultima and aberta is not None and any(o.id.startswith(PREFIXO_DE_CONFIRMACAO) for o in aberta.opcoes)
    return any(pergunta in ultima for pergunta in _PERGUNTAM.get(ponto, ()))


def passo_anterior(deps: Dependencias, estado: Mapping[str, Any], aberta: Aberta | None) -> str | None:
    """O id do toque que leva ao passo anterior, ou `None` sem ter para onde."""
    vivo = carrinho_vivo(deps, estado)
    ao_carrinho = any("carrinho" in frase_limpa(t).split() for t in _mensagens_deste_turno(estado))
    if vivo is None and ao_carrinho:
        return None  # o guardado, se o ha, e do `guardado.py`
    if vivo is None:
        return OPCAO_VER_O_MENU if deps.menu_de_entrada else None
    if not deps.varias_linhas:
        return None  # sem ela nenhum destes toques se le
    ponto, escolha = ponto_da_compra(deps, estado), escolha_de(estado)
    if ao_carrinho or not _a_vista(estado, ponto, aberta):
        # Tambem os dados do cliente: fechar a pergunta do nome deixava o nome, escrito a seguir, ir ao modelo.
        return f"{PREFIXO_DE_ABRIR}{vivo['cart_id']}"
    # Com uma zona so nao ha lista onde voltar; a morada reposta (KAM-646) veio da modalidade.
    if ponto in (BAIRRO, MORADA) and (escolha.get("reposta") or escolha.get("zonas_da_loja") != 1):
        return ZONA_ATRAS
    if ponto in (ZONA, BAIRRO, MORADA, PONTO_DE_LEVANTAMENTO) and deps.entrega and not escolha.get("so_uma"):
        return MODO_POR_MUDAR
    return f"{PREFIXO_DE_REVER if deps.revisao else PREFIXO_DE_MUDAR}{vivo['cart_id']}"


__all__ = ["passo_anterior", "pediu_para_voltar"]
