"""O `build_graph` do Assistente do Dono. E o alvo do `registry/dono.yaml`.

A mesma construcao dos grafos de canal: as tabelas do **seu** pacote entram no
construtor partilhado (`kamba_agr.esqueleto`, KAM-373), que deriva o mapa de
cada encaminhador da tabela de arestas e confronta nos, tabela e funcoes antes
de compilar. O que o dono acrescenta e o **piso de reaproveitamento do §21.4**,
que o construtor recusa no arranque quando a vertical o declara.
"""

from __future__ import annotations

from typing import Any

from ...esqueleto import montar_grafo
from . import arestas as tabela
from .encaminhadores import POR_NO
from .nos import NOS_DO_GRAFO, Dependencias


def build_graph(deps: Dependencias) -> Any:
    """O grafo do dono, compilado."""
    return montar_grafo(
        (NOS_DO_GRAFO,), tabela, POR_NO, deps, piso=tabela.REAPROVEITAMENTO_MINIMO
    )
