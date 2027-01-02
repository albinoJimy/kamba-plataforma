"""O checkpointer em memoria das baterias, que recusa um tipo por registar (KAM-687).

O `InMemorySaver` da biblioteca le qualquer tipo, com um aviso que ninguem ve. O processo usa o
`serializador()` do `checkpointer.py`, que so le os tipos registados: um tipo novo no estado passava
em todas as baterias e voltava como `dict` na conversa a serio. Este usa o mesmo serializador, e
rele o que grava **na gravacao**, para o ensaio falhar no turno que pos la o tipo.
"""

from __future__ import annotations

from typing import Any
from unittest import mock

from kamba_agr.checkpointer import serializador
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde import jsonplus


class TipoPorRegistarError(AssertionError):
    """O estado leva um tipo que nao volta inteiro do *checkpoint*."""


class SerializadorExigente:
    """O `serializador()` do AGR, com a releitura na gravacao."""

    def __init__(self) -> None:
        self._serde = serializador()

    def dumps_typed(self, obj: Any) -> tuple[str, bytes]:
        gravado = self._serde.dumps_typed(obj)
        # A `_warn_once` e privada, e e por onde passam os tres avisos da biblioteca: um tipo por
        # registar, um recusado e um que nao se reconstruiu. Se ela mudar de nome, isto rebenta.
        with mock.patch.object(jsonplus, "_warn_once") as avisar:
            self._serde.loads_typed(gravado)
        if avisar.called:
            _vistos, tipo, texto, *args = avisar.call_args.args
            raise TipoPorRegistarError(
                f"{'.'.join(tipo)} nao volta inteiro do checkpoint; junta-o aos `TIPOS_DO_ESTADO` "
                f"do `checkpointer.py`. A biblioteca diz: {texto % tuple(args)}"
            )
        return gravado

    def loads_typed(self, dados: tuple[str, bytes]) -> Any:
        return self._serde.loads_typed(dados)


class MemoriaExigente(InMemorySaver):
    """O `InMemorySaver` das baterias. Nenhuma usa o da biblioteca directamente."""

    def __init__(self) -> None:
        super().__init__(serde=SerializadorExigente())
