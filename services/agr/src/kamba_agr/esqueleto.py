"""O construtor partilhado do grafo de uma vertical (KAM-373, padrao P11 do ADR-L015).

Cada vertical entrega tres tabelas — os nos (nome -> fabrica), a tabela de
arestas e os encaminhadores — e o `montar_grafo` monta com elas o esqueleto fixo
`ingest -> [stt] -> guard_in -> classify -> {trabalho} -> compose -> validate ->
guard_out -> send`, mais `handoff_*`, `draft_*` e `degraded_menu`. O esqueleto
escreve-se aqui uma vez; o que muda de vertical para vertical sao as tabelas.

## Nada se escreve duas vezes, e as tabelas confrontam-se antes de compilar

1. **O `path_map` de cada encaminhador deriva-se da tabela de arestas.** Um mapa
   escrito a mao podia trocar dois destinos sem o teste de contrato dar por
   isso: o conjunto de arestas e o mesmo.
2. **Tabelas que nao batem recusam o arranque** (`_conferir_coerencia`): um no
   sem funcao, uma funcao sem no, um nome repetido, uma aresta para um no que
   nao existe, um no condicional sem encaminhador, e — quando a vertical o
   declara — o reaproveitamento abaixo do piso. Um grafo incoerente compila e
   so rebenta quando um cliente lhe chega; aqui rebenta no arranque.

Nenhum nome de vertical neste modulo: e o criterio (d) do §5.4, que o
`tools/reuse_metric` mede.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from typing import Any

from langgraph.graph import END, START, StateGraph

from .estado import ConversaState


class GrafoIncoerenteError(RuntimeError):
    """As tabelas da vertical nao batem com o esqueleto. Levanta no arranque."""


def montar_grafo(
    nos: Iterable[Mapping[str, Callable[[Any], Any]]],
    arestas: Any,
    encaminhadores: Mapping[str, Callable[..., str]],
    deps: Any,
    *,
    piso: float | None = None,
) -> Any:
    """O grafo da vertical, compilado, depois de as tabelas se confrontarem.

    `nos` e uma ou mais tabelas nome -> fabrica, juntas pela ordem dada. A
    `arestas` e o modulo da tabela de arestas da vertical: da o `NOS`, o
    `ARESTAS`, o `directas()`, o `condicionais()` e o `mapa_de(no)`, e o
    `reaproveitamento()` quando ha `piso`.
    """
    juntos = _conferir_coerencia(nos, arestas, encaminhadores, piso)

    g = StateGraph(ConversaState)
    for nome, fabrica in juntos.items():
        g.add_node(nome, fabrica(deps))
    for de, para in arestas.directas():
        g.add_edge(de, para)
    for no in arestas.condicionais():
        g.add_conditional_edges(no, encaminhadores[no], arestas.mapa_de(no))
    return g.compile(checkpointer=deps.checkpointer)


def _conferir_coerencia(
    nos: Iterable[Mapping[str, Callable[[Any], Any]]],
    arestas: Any,
    encaminhadores: Mapping[str, Callable[..., str]],
    piso: float | None,
) -> dict[str, Callable[[Any], Any]]:
    """As tabelas tem de bater. Devolve os nos juntos, ou levanta."""
    # **Uma colisao entre tabelas levanta, e nao sobrescreve em silencio.** Com
    # `{**a, **b}`, um no da segunda com o nome de um da primeira substituia-o, e
    # a comparacao de conjuntos abaixo continuava a bater.
    juntos: dict[str, Callable[[Any], Any]] = {}
    for tabela in nos:
        for nome, fabrica in tabela.items():
            if nome in juntos:
                raise GrafoIncoerenteError(f"o no `{nome}` esta declarado em duas tabelas de nos")
            juntos[nome] = fabrica

    declarados = set(arestas.NOS)
    com_funcao = set(juntos)
    if declarados != com_funcao:
        raise GrafoIncoerenteError(
            f"nos sem funcao: {sorted(declarados - com_funcao)}; "
            f"funcoes sem no: {sorted(com_funcao - declarados)}"
        )
    # **A contagem**: um nome repetido no `NOS` (ou num literal de `dict`, que
    # fica com o ultimo) nao muda o conjunto, e a comparacao acima nao o ve.
    if len(juntos) != len(arestas.NOS):
        raise GrafoIncoerenteError(
            f"a tabela de nos tem {len(juntos)} entradas e o `NOS` declara "
            f"{len(arestas.NOS)}: ha um nome repetido numa das duas"
        )
    # O `START` e o `END` aparecem na tabela e nao sao nos nossos (a mutacao que
    # o KAM-027 ja pagou).
    na_tabela = {a.de for a in arestas.ARESTAS} | {a.para for a in arestas.ARESTAS}
    desconhecidos = sorted(na_tabela - declarados - {START, END})
    if desconhecidos:
        raise GrafoIncoerenteError(f"a tabela de arestas liga nos que nao existem: {desconhecidos}")
    sem_encaminhador = sorted(set(arestas.condicionais()) - set(encaminhadores))
    if sem_encaminhador:
        raise GrafoIncoerenteError(f"nos condicionais sem encaminhador: {sem_encaminhador}")
    # O §21.4: um modulo abaixo do piso «e recusado», e recusa-se no arranque e
    # nao so num ensaio.
    if piso is not None and arestas.reaproveitamento() < piso:
        raise GrafoIncoerenteError(
            f"reaproveitamento de {arestas.reaproveitamento():.2f} abaixo de "
            f"{piso:.2f} (`docs/tecnica/02` §21.4)"
        )
    return juntos
