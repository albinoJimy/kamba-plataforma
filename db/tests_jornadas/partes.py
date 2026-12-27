"""As duas partes do G1, que o CI corre ao mesmo tempo (KAM-473).

`KAMBA_G1_PARTE` diz qual: `1` leva as jornadas e as medicoes de `COM_AS_JORNADAS`, `2` as outras. Sem ela corre
tudo na mesma pilha, que e util para uma so medicao a mao. O `make ci-g1` corre sempre as duas.
"""

from __future__ import annotations

import os

#: As medicoes da parte 1. **Uma nova vai para a 2 sem se escrever aqui**: nenhuma fica por correr. Passa-se uma
#: para ca quando a parte 2 for a mais lenta das duas.
COM_AS_JORNADAS = (
    "dias_marcados", "entregas", "stock", "definicoes", "carrinho", "dados_do_cliente", "cancelar", "consulta",
    "pagamento", "numerario", "preparacao", "revisao", "pontos_na_conversa", "avisos_ao_dono", "menu",
    "textos_da_compra", "gestao",
)
#: Deixa o ponto de levantamento de que as compras precisam: corre primeiro em cada pilha.
NAS_DUAS = ("levantamento",)


def parte() -> str:
    pedida = os.environ.get("KAMBA_G1_PARTE", "")
    if pedida not in ("", "1", "2"):
        raise ValueError(f"KAMBA_G1_PARTE={pedida!r}: tem de ser 1, 2 ou nada")
    return pedida


def corre_aqui(guiao: str, pedida: str) -> bool:
    return not pedida or guiao in NAS_DUAS or (guiao in COM_AS_JORNADAS) == (pedida == "1")
