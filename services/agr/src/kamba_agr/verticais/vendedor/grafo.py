"""O `build_graph` do §7.4 — o grafo do Vendedor, montado a partir da tabela.

## Nada aqui esta escrito duas vezes

O esqueleto do §7.4 escreve as arestas a mao, uma `add_conditional_edges` por
no, com o `path_map` em linha. Esta versao entrega a **tabela de arestas**
(`arestas.py`), as tabelas de nos e os encaminhadores ao construtor partilhado
(`kamba_agr.esqueleto`, KAM-373), que monta as mesmas ligacoes a partir delas e
confronta as tabelas antes de compilar: o `path_map` deriva-se da tabela, um no
sem encaminhador recusa o arranque, e um no sem funcao (ou uma funcao sem no)
tambem.

## Duas tabelas de nos

Os nos do §7.4 e do concierge (`nos.py`) e os do sub-grafo deterministico
(`degradado/nos.py`). **A juncao faz-se no construtor e nao no `NOS_DO_GRAFO`**,
e e o que mantem o pacote sem ciclo: o `nos.py` nao importa o `degradado/`,
porque o `degradado/` importa os ficheiros das etapas que ele junta (ver a nota
do `degradado/intencoes.py`).
Uma colisao de nome entre as duas levanta em vez de sobrescrever: sem a guarda,
o `order_status` do modo degradado podia correr em todos os turnos.

## O `checkpointer` e obrigatorio para o `handoff_wait`, e nao para o resto

O §11 diz que «sem checkpointer duravel o `interrupt()` perde-se: o arranque do
AGR falha se o saver nao estiver configurado». Este modulo **nao** o impoe, e a
diferenca e de ambito: o arranque e do `__main__.py` (KAM-026 ja la poe a
guarda, com o codigo de saida 4), e um `build_graph` que recusasse compilar sem
saver impedia a bateria de medir os dezanove nos que nao precisam dele. O que
nao se pode e chegar ao `handoff_wait` sem saver — e isso quem o garante e o
LangGraph, que levanta no `interrupt`.
"""

from __future__ import annotations

from typing import Any

from ...esqueleto import montar_grafo
from . import arestas as tabela
from .degradado.nos import NOS_DEGRADADOS
from .encaminhadores import POR_NO
from .apoio import Dependencias
from .nos import NOS_DO_GRAFO


def build_graph(deps: Dependencias) -> Any:
    """O grafo do Vendedor, compilado. E o alvo do `registry/vendedor.yaml`."""
    return montar_grafo((NOS_DO_GRAFO, NOS_DEGRADADOS), tabela, POR_NO, deps)
