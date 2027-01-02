"""As saidas de um ecra: o que o cliente pode tocar quando a resposta nao lhe deixa nada (KAM-599).

**Uma regra so, aplicada no `send`, por onde passam todas as respostas do Vendedor.** Cada no escrevia as suas, e
os que se esqueciam deixavam o cliente num beco: «onde fica a loja?» a meio da compra respondia e largava-o ali.

    ha um carrinho, e nenhuma opcao fala dele   -> junta «Ver o carrinho», que retoma no passo em que se estava
    nao ha opcao nenhuma                        -> junta tambem «Falar com um colega», e sem carrinho o menu ou o pedido

As opcoes que o ecra ja traz nunca se tiram nem mudam de ordem, e nada se junta a um ecra cheio.

**Um ecra so de saidas nao e uma pergunta.** `so_de_saida` diz quais sao, e o `opcoes_abertas.py` salta-os: quem
escolhia o bairro e perguntou o horario ainda pode responder «o segundo» a lista dos bairros.

shortcut: o aviso de que a entrega nao se conseguiu ler ja trazia as mesmas duas opcoes, e tambem se salta: a um
«tenta outra vez» escrito responde-se «Não percebi», com «Ver o carrinho». Revê-se se a medicao mostrar quem o escreva.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from .escolhas import MAXIMO_DE_BOTOES, MAXIMO_DE_OPCOES
from .saida import OPCAO_VER_O_MENU, PREFIXO_DE_ABRIR

COLEGA: Final = "falar_com_humano"
O_PEDIDO: Final = "menu:pedido"
#: O que fala da compra em curso: com uma destas, o cliente tem por onde continuar. E as perguntas de sim ou nao
#: sobre um pedido ou os dados (`desistir:`, `dados:`), que nao levam uma terceira resposta.
_DA_COMPRA: Final = (
    "cart:", "confirm:", "modo:", "zona:", "bairro:", "morada:", "ponto:", "dados:", "meio:", "qty:", "cancelar",
    "desistir:",
)  # fmt: skip


def o_que_se_junta(ids: Sequence[str], *, em_lista: bool, cart_id: str | None, por_pagar: bool) -> tuple[str, ...]:
    """Os ids a juntar no fim das opcoes de um ecra. Vazio se ja tem por onde seguir, ou se esta cheio.

    KAM-672. Um ecra so com o colega conta como vazio, e o que se devolve toma o lugar dele (`so_com_o_colega`):
    passava a uma pessoa quem so queria continuar. Com as duas saidas, «o segundo» responde a lista de antes.
    """
    abrir = f"{PREFIXO_DE_ABRIR}{cart_id}" if cart_id else None
    if so_com_o_colega(ids):
        return (abrir or OPCAO_VER_O_MENU, COLEGA)  # «O meu pedido» era um circulo no ecra que diz que nao ha nenhum
    if not ids:
        return (abrir or (O_PEDIDO if por_pagar else OPCAO_VER_O_MENU), COLEGA)
    maximo = MAXIMO_DE_OPCOES if em_lista else MAXIMO_DE_BOTOES
    if abrir is None or len(ids) >= maximo or any(i.startswith(_DA_COMPRA) for i in ids):
        return ()
    return (abrir,)


def so_com_o_colega(ids: Sequence[str]) -> bool:
    return tuple(ids) == (COLEGA,)


def so_de_saida(ids: Sequence[str]) -> bool:
    """Se o ecra so levava as duas saidas daqui. O `opcoes_abertas.py` tem a mesma regra em SQL."""
    return len(ids) == 2 and ids[1] == COLEGA and (ids[0].startswith(PREFIXO_DE_ABRIR) or ids[0] in (O_PEDIDO, OPCAO_VER_O_MENU))


__all__ = ["o_que_se_junta", "so_com_o_colega", "so_de_saida"]
