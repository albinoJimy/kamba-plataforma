"""Quanto demora cada passo de um turno (KAM-612).

Quem espera e o cliente, e o `agr_turn_latency_ms` so diz o total. Aqui cada passo mede-se com o relogio monotonico,
os passos de um turno juntam-se num registo que as tarefas e as *threads* dele herdam, e no fim escrevem-se.

**Uma linha por passo, e nao uma por turno.** O *logger* so aceita uma duracao por linha, e a lista de campos dele e
regra de seguranca (`docs/logs.md` §5): nao se alarga por causa de uma medicao.

**Os passos sobrepoem-se.** O modelo corre dentro de um no, uma ligacao a base dentro de quase tudo, e o LangGraph
grava o estado em segundo plano, com varias gravacoes a espera da mesma ligacao. Por isso o tempo de cada passo e a
**uniao** dos seus intervalos, e a soma dos passos passa do total. O `por_atribuir` e o tempo em que nenhum corria, e
o `so_a_gravar` aquele em que so se gravava o estado: e o que o cliente espera por ele.

**Nada do cliente entra.** So nomes desta lista e dos nos do grafo, e milissegundos. Um nome fora dela nao se escreve:
fica no `por_atribuir`, onde se ve que falta.
"""

from __future__ import annotations

import contextlib
import enum
import functools
import inspect
import time
from collections.abc import Callable, Iterator
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Final


class Passo(enum.StrEnum):
    """Os passos que nao sao nos do grafo."""

    TRANCA = "tranca"
    LARGAR_A_TRANCA = "largar_a_tranca"
    LER_MENSAGENS = "ler_mensagens"
    LER_PALAVRA = "ler_palavra"
    AVISOS_RETIDOS = "avisos_retidos"
    SEGUNDA_PESSOA = "segunda_pessoa"
    COMPROVATIVOS = "comprovativos"
    ESCOLHER_O_GRAFO = "escolher_o_grafo"
    ESTADO_DA_VENDA = "estado_da_venda"
    LER_O_ESTADO = "ler_o_estado"
    GRAVAR_O_ESTADO = "gravar_o_estado"
    LIGAR_A_BASE = "ligar_a_base"
    MODELO = "modelo"
    FERRAMENTA = "ferramenta"
    ESCREVER_A_RESPOSTA = "escrever_a_resposta"


#: Os tres que o registo calcula. Nao se abrem.
FILA: Final = "fila"
SO_A_GRAVAR: Final = "so_a_gravar"
POR_ATRIBUIR: Final = "por_atribuir"

_CONHECIDOS: Final[set[str]] = set(Passo)


@dataclass(frozen=True, slots=True)
class TurnoMedido:
    """O que se escreve de um turno: so nomes da lista e milissegundos."""

    turn_id: str
    total_ms: int
    #: `(nome, milissegundos, vezes)`, do mais demorado para o menos.
    passos: tuple[tuple[str, int, int], ...]
    #: O passo em que o turno falhou, `fora_dos_passos`, ou `None` se acabou.
    parou_em: str | None = None


class _Registo:
    """Os intervalos de um turno. O `append` de uma lista e atomico, e e so isso que as *threads* fazem."""

    __slots__ = ("comecou", "erro", "erros", "fila_s", "intervalos", "turn_id")

    def __init__(self, turn_id: str, fila_s: float) -> None:
        self.turn_id = turn_id
        self.fila_s = fila_s
        self.comecou = time.monotonic()
        self.intervalos: list[tuple[str, float, float]] = []
        self.erros: list[tuple[BaseException, str]] = []
        self.erro: BaseException | None = None

    def fechar(self) -> TurnoMedido:
        acabou = time.monotonic()
        # Uma *thread* pode sobreviver ao turno (o tecto de uma ferramenta nao a mata): conta-se ate aqui.
        intervalos = [(n, a, min(b, acabou)) for n, a, b in tuple(self.intervalos) if a < acabou]
        de_cada: dict[str, list[tuple[str, float, float]]] = {}
        for intervalo in intervalos:
            de_cada.setdefault(intervalo[0], []).append(intervalo)
        tempos = {nome: (_uniao(seus), len(seus)) for nome, seus in de_cada.items()}
        ocupado = _uniao(intervalos)
        sem_gravar = _uniao([i for i in intervalos if i[0] != Passo.GRAVAR_O_ESTADO])
        tempos |= {
            FILA: (self.fila_s, 1),
            SO_A_GRAVAR: (ocupado - sem_gravar, 1),
            POR_ATRIBUIR: (acabou - self.comecou - ocupado, 1),
        }
        return TurnoMedido(
            turn_id=self.turn_id,
            total_ms=_ms(acabou - self.comecou),
            passos=tuple(
                (nome, _ms(tempo), vezes) for nome, (tempo, vezes) in sorted(tempos.items(), key=lambda p: -p[1][0])
            ),
            parou_em=self._parou_em(),
        )

    def _parou_em(self) -> str | None:
        if self.erro is None:
            return None
        # O passo mais de dentro sai primeiro. Um cancelamento nasce outra vez em cada tarefa: ai vale o tipo.
        for iguais in (lambda e: e is self.erro, lambda e: type(e) is type(self.erro)):
            for erro, nome in tuple(self.erros):
                if iguais(erro):
                    return nome
        return "fora_dos_passos"


def _ms(segundos: float) -> int:
    return max(0, round(segundos * 1_000))


def _uniao(intervalos: list[tuple[str, float, float]]) -> float:
    total, ate = 0.0, float("-inf")
    for _, a, b in sorted(intervalos, key=lambda i: i[1]):
        if b > ate:
            total += b - max(a, ate)
            ate = b
    return total


_TURNO: ContextVar[_Registo | None] = ContextVar("kamba_agr_passos_do_turno", default=None)


@contextlib.contextmanager
def passo(nome: str) -> Iterator[None]:
    """Mede o bloco. Fora de um turno medido nao faz nada."""
    registo = _TURNO.get()
    if registo is None or nome not in _CONHECIDOS:
        yield
        return
    comecou = time.monotonic()
    try:
        yield
    except BaseException as erro:
        registo.erros.append((erro, str(nome)))
        raise
    finally:
        registo.intervalos.append((str(nome), comecou, time.monotonic()))


def medido[F: Callable[..., Any]](nome: str) -> Callable[[F], F]:
    """O `passo`, a volta de uma funcao inteira, sincrona ou nao. A assinatura fica a mesma."""

    def embrulhar(funcao: F) -> F:
        if inspect.iscoroutinefunction(funcao):

            @functools.wraps(funcao)
            async def com_espera(*args: Any, **kwargs: Any) -> Any:
                with passo(nome):
                    return await funcao(*args, **kwargs)

            return com_espera  # type: ignore[return-value]

        @functools.wraps(funcao)
        def directa(*args: Any, **kwargs: Any) -> Any:
            with passo(nome):
                return funcao(*args, **kwargs)

        return directa  # type: ignore[return-value]

    return embrulhar


def medir_no(nome: str, funcao: Any) -> Any:
    """Um no do grafo, medido como `no_<nome>`. O nome vem da tabela da vertical, e nunca de um cliente."""
    if not inspect.isfunction(funcao):
        return funcao  # um objecto do LangGraph fica como veio, e conta no `por_atribuir`
    _CONHECIDOS.add(f"no_{nome}")
    return medido(f"no_{nome}")(funcao)


@contextlib.contextmanager
def medir_turno(escrever: Callable[[TurnoMedido], None] | None, turn_id: str, *, fila_s: float) -> Iterator[None]:
    """Mede o turno que corre no bloco e escreve-o no fim. **Nunca parte o turno**: a resposta ja saiu."""
    if escrever is None:
        yield
        return
    registo = _Registo(turn_id, fila_s)
    marca = _TURNO.set(registo)
    try:
        yield
    except BaseException as erro:
        registo.erro = registo.erro or erro
        raise
    finally:
        _TURNO.reset(marca)
        with contextlib.suppress(Exception):
            escrever(registo.fechar())


def acabou(turn_id: str, erro: BaseException | None = None) -> None:
    """O turno que afinal correu, e o erro que o parou: o executor entrega-o a quem espera, e nao o levanta."""
    registo = _TURNO.get()
    if registo is not None:
        registo.turn_id = turn_id
        registo.erro = erro


def linhas_do_registo(turno: TurnoMedido) -> Iterator[dict[str, Any]]:
    """Os campos de cada linha, na forma do *logger*. O `turn_id` e quem chama que o torna opaco."""
    yield {
        "outcome": "turno_medido",
        "latency_ms": turno.total_ms,
        **({} if turno.parou_em is None else {"error_code": f"parou_em_{turno.parou_em}"}),
    }
    for nome, ms, vezes in turno.passos:
        yield {"outcome": "passo_do_turno", "tool": nome, "latency_ms": ms, "error_code": f"vezes_{vezes}"}
