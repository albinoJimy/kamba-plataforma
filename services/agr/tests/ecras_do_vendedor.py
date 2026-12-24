"""Os ecras que o Vendedor mostra, turno a turno: o guiao que o `test_escolhas` fixa (KAM-458).

O que saia **antes** do tradutor esta em `fixtures/ecras_do_vendedor.json`, tirado da `main`
em `d2fcaa4` com este mesmo guiao. Nao se regenera para fazer passar um ensaio: um ecra que
muda de proposito muda-se la a mao, no PR que o muda.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from kamba_agr.verticais.vendedor.fakes import BackendDeEnsaio, Produto
from test_jornada_do_vendedor import _BackendPaginado, _camisas
from test_vendedor import _Conversa

FIXTURE = Path(__file__).parent / "fixtures" / "ecras_do_vendedor.json"

ARROZ = Produto("arroz-5kg", "Arroz Agulha de 5 kg", "fixo", 450_000, 12)
OLEO = Produto("oleo-1l", "Óleo de Girassol", "a_partir_de", 180_000, 3)
FATO = Produto("fato", "Fato à Medida", "sob_consulta", None, 0)

#: Cada guiao: o catalogo e os turnos. `#` toca no primeiro id que comeca pelo que se segue.
GUIOES: dict[str, tuple[Any, tuple[str, ...]]] = {
    "resultados_e_ver_mais": (_BackendPaginado(_camisas(7)), ("tem camisa?", "#mais:", "#opt:")),
    "produto_quantidade_e_resumo": (BackendDeEnsaio((ARROZ, OLEO)), ("quanto custa o arroz?", "#qty:")),
    "carrinho": (
        BackendDeEnsaio((ARROZ, OLEO)),
        (
            "quero comprar arroz",
            "quero comprar oleo",
            "#cart:mudar:",
            "#cart:alterar:",
            "#cart:alterar:",
            "#cart:qtd:",
            "#cart:mudar:",
            "#cart:remover:",
            "#cart:remover:",
            "#confirm:",
        ),
    ),
    "quantidade_por_dizer": (BackendDeEnsaio((ARROZ, OLEO)), ("quero 0 arroz", "quero 2000 arroz")),
    "fora_de_ambito": (BackendDeEnsaio((ARROZ, OLEO)), ("ola", "quem ganhou o jogo?", "#falar_com_humano")),
    "sob_consulta": (BackendDeEnsaio((ARROZ, FATO)), ("quanto custa o fato?",)),
}


def ids(saida: Any) -> list[str]:
    return [*saida.enviadas[-1][2], *(l["id"] for l in saida.listas[-1])]


def correr(nome: str, **portas: Any) -> list[dict[str, Any]]:
    """O guiao `nome`, e o que saiu em cada turno."""
    backend, turnos = GUIOES[nome]
    backend = type(backend)(backend.catalogo)
    conversa = _Conversa(jornada=True, paginacao=True, backend=backend, **portas)
    ecras = []
    for turno in turnos:
        tocado = next((i for i in ids(conversa.saida) if i.startswith(turno[1:])), turno) if turno[0] == "#" else ""
        antes = len(conversa.saida.enviadas)
        conversa.turno(tocado or turno, tipo="interactive" if tocado else "text")
        saiu = len(conversa.saida.enviadas) > antes
        ecras.append(
            {
                "turno": turno,
                "texto": conversa.saida.enviadas[-1][0] if saiu else None,
                "botoes": list(conversa.saida.enviadas[-1][2]) if saiu else [],
                "lista": [dict(l) for l in conversa.saida.listas[-1]] if saiu else [],
            }
        )
    return ecras


def todos(**portas: Any) -> dict[str, Any]:
    return {
        f"{nome}/{'varias' if varias else 'uma'}": correr(nome, varias_linhas=varias, **portas)
        for nome in GUIOES
        for varias in (False, True)
        if varias or nome != "carrinho"
    }


def esperados() -> dict[str, Any]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))
