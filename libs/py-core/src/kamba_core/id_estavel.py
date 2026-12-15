"""`id_estavel(dominio, semente)` — o padrão P1 do ADR-L015 (KAM-333, decisão 1A).

Um id derivado de um contador do *checkpoint* (`*_seq`) repete-se quando o
contador reinicia (o `estado_inicial`, a retenção de 30 dias, a migração do
estado), e o id repetido cai na idempotência de um acto antigo: foi o 503 do HND
em *staging* a 2026-12-14. A semente tem de ser **imutável** — o id da mensagem
que causou o acto — e nunca um contador. A mesma semente dá o mesmo id
(idempotente); uma mensagem nova dá id novo.
"""

from __future__ import annotations

import hashlib


def id_estavel(dominio: str, semente: str) -> str:
    """`sha256(dominio:semente)` em hexadecimal.

    Só aceita texto não vazio: um `int` na semente é quase sempre um contador,
    e um vazio daria o mesmo id a todos os actos do domínio.
    """
    if not isinstance(dominio, str) or not dominio or ":" in dominio:
        raise ValueError("dominio_invalido")
    if not isinstance(semente, str) or not semente:
        raise ValueError("semente_invalida")
    return hashlib.sha256(f"{dominio}:{semente}".encode()).hexdigest()
