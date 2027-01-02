"""As quatro partes do G1, que o CI corre ao mesmo tempo (KAM-473).

`KAMBA_G1_PARTE` diz qual: `1` leva as jornadas e as medicoes de `COM_AS_JORNADAS`, `3` e `4` as de
`NA_TERCEIRA` e `NA_QUARTA`, `2` as outras. Sem ela corre tudo na mesma pilha, que e util para uma so medicao a mao. O `make
ci-g1` corre sempre as quatro.
"""

from __future__ import annotations

import os

#: As medicoes da parte 1. **Uma nova vai para a 2 sem se escrever aqui**: nenhuma fica por correr. Passa-se uma
#: para outra quando a parte 2 for a mais lenta das quatro.
COM_AS_JORNADAS = (
    "dias_marcados", "entregas", "stock", "definicoes", "carrinho", "dados_do_cliente", "cancelar", "consulta",
    "pagamento", "preparacao", "pontos_na_conversa", "assistente_no_painel",
)
#: As medicoes da parte 3, escolhidas pelo tempo medido no lote 20: numa maquina lenta do GitHub, a parte 2 gastou
#: os 1350 s e deixou tres por provar.
NA_TERCEIRA = (
    "numerario", "incompletos", "avisos_guardados", "textos_da_compra", "variantes", "sugestoes", "avisos_da_meta",
    "aprovacao_do_dono", "retidos", "visita_a_loja",
)
#: As da parte 4, escolhidas pelo tempo medido no lote 38: a 2 e a 3 gastaram os 1350 s e deixaram uma por provar cada
#: uma, e a 1 levou 1250. Decisao do fundador de 2026-12-28 («Sim, quatro partes»).
NA_QUARTA = (
    "avisos_ao_dono", "menu", "gestao", "resposta_no_painel", "revisao", "encomenda_incerta", "cancelar_encomenda",
    "aviso_do_ritmo", "varios_clientes", "recebeu", "por_entregar",
)
PARTES = ("1", "2", "3", "4")
#: Deixa o ponto de levantamento de que as compras precisam: corre primeiro em cada pilha.
EM_TODAS = ("levantamento",)


def parte() -> str:
    pedida = os.environ.get("KAMBA_G1_PARTE", "")
    if pedida and pedida not in PARTES:
        raise ValueError(f"KAMBA_G1_PARTE={pedida!r}: tem de ser 1, 2, 3, 4 ou nada")
    return pedida


def corre_aqui(guiao: str, pedida: str) -> bool:
    a_dele = "1" if guiao in COM_AS_JORNADAS else "3" if guiao in NA_TERCEIRA else "4" if guiao in NA_QUARTA else "2"
    return not pedida or guiao in EM_TODAS or a_dele == pedida
