"""Como a encomenda chega ao cliente, do COM para o carrinho (KAM-395).

O COM diz as modalidades que a loja oferece, as zonas com o preco de cada uma e, com a zona
escolhida, a taxa. Os precos passam a linhas `store_line`, como as do ponto de levantamento: o nome
de uma zona pode ter digitos («28 de Agosto»), e um numero so sai por um *fact* (ADR-007).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any, Final

from ..validador.normalizacao import kz_display
from .erros import Fact
from .levantamento import factos_das_linhas

LEVANTAMENTO: Final = "levantamento"
ENTREGA: Final = "entrega"
MODALIDADES: Final = (LEVANTAMENTO, ENTREGA)

#: Porque e que o COM recusa uma entrega. Listas **fechadas**: as do `entregas/taxa.ts` e do
#: `moradas/moradas.ts`. O `prazo` e o mesmo do ponto de levantamento.
TAXA_MUDADA: Final = "taxa_mudada"
ZONA_EM_FALTA: Final = "zona_em_falta"
ZONA_INDISPONIVEL: Final = "zona_indisponivel"
LOJA_SEM_ZONAS: Final = "loja_sem_zonas"
MORADA_EM_FALTA: Final = "morada_em_falta"
BAIRRO_DE_OUTRA_ZONA: Final = "bairro_de_outra_zona"
MOTIVOS_DA_ENTREGA: Final = (
    TAXA_MUDADA,
    ZONA_EM_FALTA,
    ZONA_INDISPONIVEL,
    LOJA_SEM_ZONAS,
    MORADA_EM_FALTA,
    BAIRRO_DE_OUTRA_ZONA,
)

_UUID: Final = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def zona_valida(identificador: str) -> bool:
    """Se o que veio num id `zona:` tem a forma de uma zona nossa."""
    return _UUID.fullmatch(identificador) is not None


def _minor(valor: object) -> int:
    """Uma cadeia de digitos do COM. Levanta com outra coisa: um preco que nao se le nao se diz."""
    if not (isinstance(valor, str) and valor.isascii() and valor.isdigit()):
        raise ValueError("o COM deu um valor que nao e um inteiro em cadeia")
    return int(valor)


def linhas_da_entrega(corpo: Mapping[str, Any]) -> tuple[str, ...]:
    """O que os artigos somam e a taxa, antes do total. Vazio sem zona: nao ha o que separar."""
    zona = corpo.get("entrega_zona")
    if not isinstance(zona, Mapping):
        return ()
    return (
        f"Artigos: {kz_display(_minor(corpo['subtotal_minor']))}",
        f"Entrega em {zona['nome']}: {kz_display(_minor(corpo['entrega_minor']))}",
    )


def do_carrinho(
    corpo: Mapping[str, Any], *, proximo: Callable[[], str], lido_em: str
) -> tuple[dict[str, Any], tuple[Fact, ...]] | None:
    """`(dados, facts)` da entrega de uma proposta; `None` se o COM nao trata de moradas.

    Cada zona leva o *fact* do preco dela, para a lista.
    """
    opcoes = corpo.get("opcoes_de_entrega")
    if not isinstance(opcoes, Mapping):
        return None
    linhas = factos_das_linhas(linhas_da_entrega(corpo), proximo, lido_em)
    lidas = tuple(opcoes.get("zonas") or ())
    precos = factos_das_linhas([kz_display(_minor(z["precoMinor"])) for z in lidas], proximo, lido_em)
    motivo = opcoes.get("motivo")
    zona = corpo.get("entrega_zona")
    return {
        "modalidades": tuple(m for m in opcoes.get("modalidades") or () if m in MODALIDADES),
        "zonas": tuple(
            {
                "id": str(z["id"]),
                "nome": str(z["nome"]),
                "fact_id": f.fact_id,
                "bairros": tuple(str(b) for b in z.get("bairros") or ()),
            }
            for z, f in zip(lidas, precos, strict=True)
        ),
        "motivo": motivo if motivo in MOTIVOS_DA_ENTREGA else None,
        "zona_id": str(zona["id"]) if isinstance(zona, Mapping) else None,
        "taxa_minor": _minor(corpo["entrega_minor"]) if linhas else 0,
        "linhas": tuple(f.fact_id for f in linhas),
    }, (*linhas, *precos)


__all__ = [
    "BAIRRO_DE_OUTRA_ZONA",
    "ENTREGA",
    "LEVANTAMENTO",
    "LOJA_SEM_ZONAS",
    "MODALIDADES",
    "MORADA_EM_FALTA",
    "MOTIVOS_DA_ENTREGA",
    "TAXA_MUDADA",
    "ZONA_EM_FALTA",
    "ZONA_INDISPONIVEL",
    "do_carrinho",
    "linhas_da_entrega",
    "zona_valida",
]
