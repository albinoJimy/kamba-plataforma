"""As condicoes que a loja aplica a uma encomenda, ditas no resumo (KAM-398).

O COM devolve o prazo para pagar de cada meio, em minutos, e a taxa de entrega em centimos. Aqui
passam a **linhas inteiras**, cada uma um *fact* `store_line`, pela razao do `levantamento.py`: um
numero so sai ao cliente por um *fact* (ADR-007).

As linhas vao com o resumo e nao com a pergunta «como quer pagar?»: quem confirma tem de as ter
visto antes.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Final

from ..saida import MEIOS_DE_PAGAMENTO
from ..validador.normalizacao import kz_display
from .erros import Fact
from .levantamento import factos_das_linhas

#: Os limites que o fundador decidiu para o prazo (decisao 9(a)): de 30 minutos a 72 horas. O que
#: vier fora deles nao se diz ao cliente.
MINUTOS_MINIMOS: Final = 30
MINUTOS_MAXIMOS: Final = 72 * 60
#: Como o prazo de cada meio se diz. Um meio novo sem frase aqui cala as linhas todas.
PAGAR_POR: Final = {
    "transferencia": "por transferência bancária",
    "multicaixa_express": "por Multicaixa Express",
    "numerario_loja": "em numerário, na loja",
    "numerario_entrega": "em numerário, na entrega",
}
assert set(PAGAR_POR) == set(MEIOS_DE_PAGAMENTO)


def _quantos(n: int, um: str, muitos: str) -> str:
    return f"{n} {um if n == 1 else muitos}"


def duracao(minutos: int) -> str:
    """90 -> «1 hora e 30 minutos»; 1440 -> «24 horas»."""
    horas, resto = divmod(minutos, 60)
    partes = [_quantos(horas, "hora", "horas")] if horas else []
    partes += [_quantos(resto, "minuto", "minutos")] if resto else []
    return " e ".join(partes)


def linhas_do_prazo(prazos: Any) -> tuple[str, ...]:
    """Uma linha se todos os meios tem o mesmo prazo, uma por meio se nao.

    Uma resposta que nao se percebe cala as linhas todas: dizer o prazo de um meio e calar o do
    outro parecia que so aquele tinha prazo.
    """
    if not isinstance(prazos, (list, tuple)) or not prazos:
        return ()
    lidos: list[tuple[str | None, int]] = []
    for prazo in prazos:
        meio, minutos = (prazo.get("meio"), prazo.get("minutos")) if isinstance(prazo, Mapping) else (None, None)
        if (
            type(minutos) is not int
            or not MINUTOS_MINIMOS <= minutos <= MINUTOS_MAXIMOS
            or (meio is not None and meio not in PAGAR_POR)
        ):
            return ()
        lidos.append((meio, minutos))
    if len({m for _, m in lidos}) == 1:
        return (f"Prazo para pagar: {duracao(lidos[0][1])} depois de confirmar",)
    return tuple(
        f"Prazo para pagar {PAGAR_POR.get(meio or '', '')}: {duracao(minutos)}"
        for meio, minutos in lidos
    )


def linhas_dos_valores(corpo: Mapping[str, Any]) -> tuple[str, ...]:
    """O subtotal e a taxa, so quando ha entrega: sem ela o subtotal e o total.

    Uma zona de graca diz-se na mesma (KAM-395): o cliente ve para onde vai e que nao paga por isso.
    """
    subtotal, taxa = corpo.get("subtotal_minor"), corpo.get("entrega_minor")
    zona = corpo.get("entrega_zona")
    if not all(isinstance(v, str) and v.isascii() and v.isdigit() for v in (subtotal, taxa)) or not (
        int(taxa) or isinstance(zona, Mapping)  # type: ignore[arg-type]
    ):
        return ()
    nome = " ".join(str(zona.get("nome") or "").split()) if isinstance(zona, Mapping) else ""
    onde = f" ({nome})" if nome else ""
    return (f"Subtotal: {kz_display(int(subtotal))}", f"Taxa de entrega{onde}: {kz_display(int(taxa))}")  # type: ignore[arg-type]


def linhas_do_maximo(corpo: Mapping[str, Any]) -> tuple[str, ...]:
    """Até quanto pode ir um pedido, quando este o passa (KAM-682). A taxa conta, e diz-se."""
    maximo, taxa = corpo.get("maximo_minor"), corpo.get("entrega_minor")
    if not (isinstance(maximo, str) and maximo.isascii() and maximo.isdigit()):
        return ()
    com_a_entrega = ", com a entrega" if isinstance(taxa, str) and taxa.strip("0") else ""
    return (f"Valor máximo de um pedido por aqui{com_a_entrega}: {kz_display(int(maximo))}",)


def cabia_sem_a_entrega(corpo: Mapping[str, Any]) -> bool:
    """Se é só a taxa que faz o pedido passar o máximo."""
    try:
        return 0 < int(corpo["subtotal_minor"]) <= int(corpo["maximo_minor"])
    except (KeyError, TypeError, ValueError):
        return False


def do_carrinho(
    corpo: Mapping[str, Any], *, proximo: Callable[[], str], lido_em: str
) -> tuple[dict[str, tuple[str, ...]], tuple[Fact, ...]]:
    """`(dados, facts)` da resposta do `propose-cart`: os `fact_id` das linhas de cada parte.

    Com a confirmacao do dono por fazer, o prazo nao se diz: a cobranca so nasce depois dela.
    """
    valores = factos_das_linhas(linhas_dos_valores(corpo), proximo, lido_em)
    prazos = None if corpo.get("exige_confirmacao_do_dono") else corpo.get("prazos")
    condicoes = factos_das_linhas(linhas_do_prazo(prazos), proximo, lido_em)
    return {
        "valores": tuple(f.fact_id for f in valores),
        "condicoes": tuple(f.fact_id for f in condicoes),
    }, (*valores, *condicoes)


__all__ = ["cabia_sem_a_entrega", "do_carrinho", "duracao", "linhas_do_maximo", "linhas_do_prazo", "linhas_dos_valores"]
