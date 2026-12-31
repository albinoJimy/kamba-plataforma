"""O construtor partilhado do grafo de uma vertical (KAM-373, padrao P11 do ADR-L015).

Cada vertical entrega tres tabelas — os nos (nome -> fabrica), a tabela de
arestas e os encaminhadores — e o `montar_grafo` compila com elas o grafo. O
esqueleto fixo — `ingest -> [stt] -> guard_in -> classify -> {trabalho} ->
compose -> validate -> guard_out -> send`, mais `handoff_*` e `draft_*` — declara-se
aqui uma vez (`ESQUELETO`), e a tabela de cada vertical tem de o reproduzir: o que
sai de um no do esqueleto e exactamente o `ESQUELETO`, e o que muda de vertical
para vertical e a banda de trabalho que sai do `classify`.

## As arestas derivam-se: o esqueleto, as saidas do `classify` e os tipos (KAM-374)

Nenhuma vertical escreve arestas: declara as saidas do `classify` (`HANDLES`,
chave -> no) e o tipo de cada no de trabalho (`TRABALHO`, no -> (tipo,
parametros)), e o `derivar_arestas` gera a tabela, que e o `ESQUELETO` mais
essas duas bandas. O tipo vem de um catalogo **fechado** (`TipoDeNo`), e cada
tipo diz a forma das saidas de um no, nao o efeito dele. Os parametros sao so
identificadores de no e de chave, e nenhuma expressao sobre o estado entra na
configuracao. Um tipo fora do catalogo, um parametro a mais ou a menos, ou um
valor que nao seja identificador recusam ao carregar a tabela. O
`degraded_menu` nao esta no `ESQUELETO`: so uma vertical o tem, e e um no de
trabalho do tipo `menu`.

## Nada se escreve duas vezes, e as tabelas confrontam-se antes de compilar

1. **O `path_map` de cada encaminhador deriva-se da tabela de arestas.** Um mapa
   escrito a mao podia trocar dois destinos sem o teste de contrato dar por
   isso: o conjunto de arestas e o mesmo.
2. **Tabelas que nao batem recusam o arranque** (`_conferir_coerencia`): um no
   sem funcao, uma funcao sem no, um nome repetido, uma aresta para um no que
   nao existe, um esqueleto que nao e o `ESQUELETO`, um no condicional sem
   encaminhador, e — quando a vertical o
   declara — o reaproveitamento abaixo do piso. Um grafo incoerente compila e
   so rebenta quando um cliente lhe chega; aqui rebenta no arranque.

Nenhum nome de vertical neste modulo: e o criterio (d) do §5.4, que o
`tools/reuse_metric` mede.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from enum import StrEnum
from typing import Any, Final, NamedTuple

from langgraph.graph import END, START, StateGraph

from .estado import ConversaState
from .passos_do_turno import medir_no


#: As arestas do esqueleto, como `(de, para, chave do path_map)`; `None` numa
#: aresta directa. Sao as mesmas nas tres tabelas de hoje (medido a 2026-12-18).
ESQUELETO: Final = frozenset(
    {
        (START, "ingest", None),
        ("ingest", "stt", "stt"),
        ("ingest", "guard_in", "guard_in"),
        ("ingest", END, "end"),
        ("stt", "guard_in", "ok"),
        ("stt", "ask_repeat", "repeat"),
        ("stt", "handoff_prepare", "human"),
        ("guard_in", "classify", "ok"),
        ("guard_in", "safe_reply", "safe"),
        ("guard_in", "handoff_prepare", "human"),
        ("compose", "validate", None),
        ("validate", "guard_out", "ok"),
        ("validate", "compose", "retry"),
        ("validate", "handoff_prepare", "human"),
        ("guard_out", "send", "ok"),
        ("guard_out", "safe_reply", "safe"),
        ("ask_repeat", "send", None),
        ("safe_reply", "send", None),
        ("send", END, "enviado"),
        ("send", "draft_prepare", "aprovar"),
        ("handoff_prepare", "handoff_wait", "wait"),
        ("handoff_prepare", "send", "degraded"),
        ("handoff_wait", "handoff_close", None),
        ("handoff_close", END, None),
        ("draft_prepare", "draft_wait", None),
        ("draft_wait", "send", "enviar"),
        ("draft_wait", END, "end"),
    }
)
#: Os nos de onde so sai esqueleto. O `classify` entra no esqueleto e nao e
#: origem: o que sai dele e a banda de trabalho de cada vertical.
_ORIGENS_DO_ESQUELETO: Final = frozenset(de for de, _, _ in ESQUELETO)


class GrafoIncoerenteError(RuntimeError):
    """As tabelas da vertical nao batem com o esqueleto. Levanta no arranque."""


class Aresta(NamedTuple):
    """Uma aresta: `chave` e `None` numa directa e e a chave do `path_map` numa condicional."""

    de: str
    para: str
    chave: str | None

    @property
    def condicional(self) -> bool:
        return self.chave is not None


class TipoDeNo(StrEnum):
    """O catalogo fechado dos nos de trabalho (padrao P12 do ADR-L015), pela forma das saidas.

    Medido contra os nos das tres verticais a 2026-12-19: sete formas. O
    `propose` das seis da proposta nao entra, porque nao tem forma propria: o
    `cart_build` e o `check_availability` saem como o `create_order` e o `book_slot`.
    """

    INFO = "info"  # -> compose
    COMMIT = "commit"  # ok -> compose, down -> handoff_prepare
    CONFIRM = "confirm"  # go -> segue, stale -> compose, mais os extras
    COLLECT = "collect"  # ready -> segue, ask -> compose
    READ = "read"  # hit -> segue, miss -> falha
    REPLY = "reply"  # -> send, sem passar pelo validate nem pelo guard_out
    MENU = "menu"  # -> validate, sem passar pelo compose


#: As saidas `(chave, para)` de cada tipo, e os parametros que ele pede: o
#: `segue` e o `falha` sao nos, e o `extras` e um mapa chave -> no.
_CATALOGO: Final[dict[TipoDeNo, tuple[tuple[str, ...], Callable[[Mapping[str, Any]], Iterable[tuple[str | None, str]]]]]] = {
    TipoDeNo.INFO: ((), lambda p: ((None, "compose"),)),
    TipoDeNo.COMMIT: ((), lambda p: (("ok", "compose"), ("down", "handoff_prepare"))),
    TipoDeNo.CONFIRM: (("segue", "extras"), lambda p: (("go", p["segue"]), ("stale", "compose"), *p["extras"].items())),
    TipoDeNo.COLLECT: (("segue",), lambda p: (("ready", p["segue"]), ("ask", "compose"))),
    TipoDeNo.READ: (("segue", "falha"), lambda p: (("hit", p["segue"]), ("miss", p["falha"]))),
    TipoDeNo.REPLY: ((), lambda p: ((None, "send"),)),
    TipoDeNo.MENU: ((), lambda p: ((None, "validate"),)),
}
_IDENTIFICADOR: Final = re.compile(r"[a-z][a-z0-9_]*")
#: Os nos do esqueleto a que a configuracao pode mandar a conversa (medido nas
#: tres verticais). Os outros sao internos: um `handoff_wait` ou um `send` como
#: destino saltava o `handoff_prepare` ou o `guard_out`.
_ENTRADAS_DO_ESQUELETO: Final = frozenset({"compose", "handoff_prepare", "safe_reply"})


def _identificadores(onde: str, *valores: Any) -> None:
    for valor in valores:
        if not isinstance(valor, str) or not _IDENTIFICADOR.fullmatch(valor):
            raise GrafoIncoerenteError(f"{onde}: {valor!r} nao e um identificador")


def derivar_arestas(
    handles: Mapping[str, str], trabalho: Mapping[str, tuple[Any, Mapping[str, Any]]]
) -> tuple[Aresta, ...]:
    """A tabela de arestas da vertical: o `ESQUELETO`, as saidas do `classify` e as dos tipos.

    Recusa ao carregar: um tipo fora do catalogo, um parametro a mais ou a
    menos, ou um valor que nao seja identificador levantam `GrafoIncoerenteError`.
    """
    banda = []
    for chave, no in handles.items():
        _identificadores("as saidas do `classify`", chave, no)
        banda.append(Aresta("classify", no, chave))
    for no, (tipo, parametros) in trabalho.items():
        _identificadores("o nome de um no de trabalho", no)
        try:
            tipo = TipoDeNo(tipo)
        except ValueError:
            raise GrafoIncoerenteError(f"o no `{no}` tem um tipo fora do catalogo: {tipo!r}") from None
        pede, saidas = _CATALOGO[tipo]
        if set(parametros) != set(pede):
            raise GrafoIncoerenteError(f"o no `{no}` ({tipo}) pede os parametros {sorted(pede)}, e tem {sorted(parametros)}")
        for nome, valor in parametros.items():
            # O `extras` e o unico mapa; os outros sao um identificador cada.
            if (nome == "extras") != isinstance(valor, Mapping):
                raise GrafoIncoerenteError(f"o `{nome}` de `{no}` nao tem a forma do parametro: {valor!r}")
            _identificadores(f"o `{nome}` de `{no}`", *((*valor, *valor.values()) if nome == "extras" else (valor,)))
        banda.extend(Aresta(no, para, chave) for chave, para in saidas(parametros))
    destinos = {*handles.values()} | {
        d for _, p in trabalho.values() for n, v in p.items() for d in (v.values() if n == "extras" else (v,))
    }
    if internos := sorted(destinos - set(trabalho) - _ENTRADAS_DO_ESQUELETO):
        raise GrafoIncoerenteError(f"destinos que nao sao nos de trabalho nem entradas do esqueleto: {internos}")
    # Uma chave do `extras` igual a uma do tipo (`go`, `stale`) dava duas arestas
    # com a mesma chave, e o `path_map` ficava em silencio com a ultima.
    chaves = [(a.de, a.chave) for a in banda if a.condicional]
    if repetidas := sorted({c for c in chaves if chaves.count(c) > 1}):
        raise GrafoIncoerenteError(f"chaves repetidas na mesma origem: {repetidas}")
    return (*(Aresta(*a) for a in sorted(ESQUELETO, key=str)), *banda)


def directas(arestas: Iterable[Aresta]) -> tuple[tuple[str, str], ...]:
    """As arestas sem encaminhador, para o `add_edge`."""
    return tuple((a.de, a.para) for a in arestas if not a.condicional)


def condicionais(arestas: Iterable[Aresta]) -> tuple[str, ...]:
    """Os nos com encaminhador, pela ordem da tabela e sem repetir."""
    return tuple(dict.fromkeys(a.de for a in arestas if a.condicional))


def mapa_de(arestas: Iterable[Aresta], no: str) -> dict[str, str]:
    """O `path_map` de um no condicional, derivado da tabela e nunca escrito a mao.

    Um mapa a mao podia trocar dois destinos sem o teste de contrato dar por
    isso: o conjunto de arestas e o mesmo.
    """
    saidas = {a.chave: a.para for a in arestas if a.de == no and a.condicional}
    if not saidas:
        raise KeyError(f"{no!r} nao tem arestas condicionais na tabela")
    return saidas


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
    `arestas` e o modulo da tabela de arestas da vertical: da o `NOS` e o
    `ARESTAS` (que o `derivar_arestas` gerou), e o `reaproveitamento()` quando
    ha `piso`.
    """
    juntos = _conferir_coerencia(nos, arestas, encaminhadores, piso)

    g = StateGraph(ConversaState)
    for nome, fabrica in juntos.items():
        g.add_node(nome, medir_no(nome, fabrica(deps)))
    for de, para in directas(arestas.ARESTAS):
        g.add_edge(de, para)
    for no in condicionais(arestas.ARESTAS):
        g.add_conditional_edges(no, encaminhadores[no], mapa_de(arestas.ARESTAS, no))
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
    esqueleto = {(a.de, a.para, a.chave) for a in arestas.ARESTAS if a.de in _ORIGENS_DO_ESQUELETO}
    if esqueleto != ESQUELETO:
        raise GrafoIncoerenteError(
            f"a tabela nao casa com o esqueleto: em falta {sorted(ESQUELETO - esqueleto, key=str)}; "
            f"a mais {sorted(esqueleto - ESQUELETO, key=str)}"
        )
    # **Um no sem saida e uma conversa que para.** Um nome repetido no literal do
    # `TRABALHO` fica com o ultimo, e o no que se perdeu deixa de ter saidas.
    sem_saida = sorted(declarados - {a.de for a in arestas.ARESTAS})
    if sem_saida:
        raise GrafoIncoerenteError(f"nos sem aresta de saida: {sem_saida}")
    sem_encaminhador = sorted(set(condicionais(arestas.ARESTAS)) - set(encaminhadores))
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
