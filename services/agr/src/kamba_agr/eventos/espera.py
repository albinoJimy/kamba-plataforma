"""A espera por uma resposta por entregar, com um tecto e sem gastar tentativas (KAM-492).

Conta-se desde a **primeira** espera do evento, e nao desde a ultima resposta: contada pela resposta, cada uma que
falhasse recomecava a conta. O AGR tem duas replicas, por isso a hora vai na resposta 503 e a ponte devolve-a na volta
seguinte (`CABECALHO`, dicionario §3.33; `0` e «ainda nao esperou»). Uma volta com ele nao e uma falha, e a ponte nao a conta como tentativa.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from itertools import accumulate
from typing import Final

from kamba_core.eventos.consumo import ESCADA_DO_CONSUMIDOR

from .consultas import TECTO_DA_ESPERA_S

#: Nos dois sentidos, com o mesmo valor: a hora da primeira espera, em milissegundos desde 1970.
CABECALHO: Final = "x-kamba-espera-desde"
_FORMA: Final = re.compile(r"[0-9]{1,15}")

#: Uma hora mais velha do que isto nao e de uma espera: a escada inteira leva treze minutos. *Proposta*.
VALIDADE_S: Final = 3_600

#: KAM-680. O `outbound` reenvia uma resposta que nao saiu: 3 s depois, se a Meta recusou o que ela leva, e 60 s nos
#: outros casos (`resposta/efeito.ts`). Logo a seguir ja se sabe o que lhe aconteceu, e sem estas voltas so se via mais
#: tarde. A primeira deixa caber uma recusa lenta, ou a da imagem e a do texto. *Propostas*.
DEPOIS_DA_RECUSA_S: Final = 12.0
DEPOIS_DO_REENVIO_S: Final = 66.0

#: Quando se volta a ver, em segundos desde a primeira espera: os degraus da escada, ate ao tecto.
VOLTAS_S: Final = tuple(sorted((
    *(ate for ate in accumulate(ms / 1_000 for ms in ESCADA_DO_CONSUMIDOR) if ate < DEPOIS_DO_REENVIO_S),
    DEPOIS_DA_RECUSA_S,
    DEPOIS_DO_REENVIO_S,
    float(TECTO_DA_ESPERA_S),
)))


@dataclass(frozen=True, slots=True)
class Espera:
    """Daqui a quanto se volta, e desde quando se espera."""

    atraso_ms: int
    desde: str


def _inicio(desde: str | None, tentativas: int, agora: float) -> float:
    if desde is None:
        # So uma ponte anterior ao KAM-492 nao manda o cabecalho, e essa conta a espera como tentativa:
        # o que ja passou le-se da escada. Com a de agora nao servia, porque ha 503 de 5 s que tambem contam.
        return agora - sum(ESCADA_DO_CONSUMIDOR[: tentativas - 1]) / 1_000
    if _FORMA.fullmatch(desde):
        inicio = int(desde) / 1_000
        # As duas replicas podem ter os relogios um pouco desacertados.
        if agora - VALIDADE_S <= inicio <= agora + VOLTAS_S[0]:
            return inicio
    return agora


def espera_de(desde: str | None, *, tentativas: int, agora: float) -> Espera | None:
    """A volta seguinte, ou `None` quando o tecto passou e ja nao se espera."""
    inicio = _inicio(desde, tentativas, agora)
    for ate in VOLTAS_S:
        falta_ms = math.ceil((inicio + ate - agora) * 1_000)
        if falta_ms > 0:
            return Espera(atraso_ms=falta_ms, desde=str(int(inicio * 1_000)))
    return None
