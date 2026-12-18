"""O `build_graph` do grafo de Servicos. E o alvo do `registry/servicos.yaml`.

## Nada aqui esta escrito duas vezes

Este modulo entrega a **tabela de arestas** (`arestas.py`), a tabela de nos e
os encaminhadores ao construtor partilhado (`kamba_agr.esqueleto`, KAM-373), que
monta as ligacoes a partir delas e confronta as tabelas antes de compilar: o
`path_map` deriva-se da tabela, um no sem encaminhador recusa o arranque, e um
no sem funcao (ou uma funcao sem no) tambem.

**Uma tabela de nos, e nao duas como no Vendedor**: o `NOS_DO_GRAFO` do
`nos.py` ja traz os catorze importados e os oito proprios, porque nenhum deles
vem de um sub-pacote que importe o `nos.py` de volta. A guarda contra o nome
repetido fica no construtor: um nome repetido num literal de `dict` e
silenciosamente o ultimo, pelo que o construtor compara o **tamanho** da tabela
com o numero de nomes declarados em `NOS`.

## O modo degradado **nao** esta aqui, e e escopo

O KAM-037 entregou o sub-grafo deterministico do **Vendedor**
(`verticais/vendedor/degradado/`), e o bloco dele escreve por extenso que o
perfil de Servicos e ticket proprio. Este grafo nao tem `degraded_menu` e o seu
`classify` nao consulta o detector: um turno de Servicos com o LLM em baixo cai
nas regras do `REGRAS_DE_INTENCAO` e, se nenhuma decidir, em `outro` ->
`safe_reply`. Fica dito aqui porque a ausencia de um no e invisivel a quem leia
a tabela do que ha.

## O `checkpointer` e obrigatorio para o `handoff_wait` e para o `draft_wait`

Nenhum dos dois funciona sem *saver* duravel (§11: «sem checkpointer duravel o
`interrupt()` perde-se»). Este modulo **nao** o impoe, e a diferenca e de
ambito: o arranque e do `__main__.py` (KAM-026, com o codigo de saida 4), e um
`build_graph` que recusasse compilar sem *saver* impedia a bateria de medir os
vinte nos que nao precisam dele.
"""

from __future__ import annotations

from typing import Any

from ...esqueleto import montar_grafo
from . import arestas as tabela
from .encaminhadores import POR_NO
from .nos import NOS_DO_GRAFO, Dependencias


def build_graph(deps: Dependencias) -> Any:
    """O grafo de Servicos, compilado. E o alvo do `registry/servicos.yaml`."""
    return montar_grafo((NOS_DO_GRAFO,), tabela, POR_NO, deps)
