"""O que o COM diz sobre o meio de pagamento, na forma que o AGR usa (KAM-400)."""

from __future__ import annotations

from typing import Any, Final

from ..saida import MEIOS_DE_PAGAMENTO

#: Porque e que o COM recusa um meio. Lista **fechada**: a do `services/com/src/meios/index.ts`.
MEIO_INACTIVO: Final = "meio_inactivo"
LOJA_SEM_MEIOS: Final = "loja_sem_meios"
PAGAMENTO_EM_CURSO: Final = "pagamento_em_curso"
#: KAM-432: a loja ainda nao aceitou a encomenda.
POR_ACEITAR: Final = "por_aceitar"
MOTIVOS_DO_MEIO: Final = (MEIO_INACTIVO, LOJA_SEM_MEIOS, PAGAMENTO_EM_CURSO, POR_ACEITAR)


def meios_de(lidos: Any) -> tuple[str, ...]:
    """Os meios que conhecemos, pela ordem do COM. Um novo do lado de la nao tem titulo aqui."""
    return tuple(m for m in lidos or () if m in MEIOS_DE_PAGAMENTO)
