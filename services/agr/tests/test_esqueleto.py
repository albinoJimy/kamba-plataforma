"""O construtor partilhado do grafo (KAM-373, padrao P11 do ADR-L015).

Cada guarda do `_conferir_coerencia` leva um ensaio que a faz levantar: com
tabelas minimas, e pela ligacao real da vertical de onde veio (a colisao do
Vendedor esta no `test_degradacao.py`, a contagem e o piso aqui).
"""

from __future__ import annotations

import inspect
import re
import unittest
from types import SimpleNamespace
from typing import Any
from unittest import mock

from kamba_agr import esqueleto, grafos
from kamba_agr.esqueleto import GrafoIncoerenteError, montar_grafo
from kamba_agr.verticais import dono, servicos, vendedor
from kamba_agr.verticais.dono import arestas as tabela_do_dono
from kamba_agr.verticais.servicos import arestas as tabela_de_servicos
from kamba_agr.verticais.vendedor import arestas as tabela_do_vendedor
from langgraph.graph import END, START


def _no(_deps: Any) -> Any:
    return lambda _estado: {}


def _tabela(nos: tuple[str, ...], arestas: tuple[tuple[str, str, str | None], ...], reaproveitamento: float = 1.0) -> Any:
    """Uma tabela de arestas minima, com a forma das das verticais."""
    lista = tuple(SimpleNamespace(de=de, para=para, chave=chave, condicional=chave is not None) for de, para, chave in arestas)
    condicionais = tuple(dict.fromkeys(a.de for a in lista if a.condicional))
    return SimpleNamespace(
        NOS=nos,
        ARESTAS=lista,
        directas=lambda: tuple((a.de, a.para) for a in lista if not a.condicional),
        condicionais=lambda: condicionais,
        mapa_de=lambda no: {a.chave: a.para for a in lista if a.de == no and a.condicional},
        reaproveitamento=lambda: reaproveitamento,
    )


DEPS = SimpleNamespace(checkpointer=None)
COERENTE = _tabela(("a", "b"), ((START, "a", None), ("a", "b", "ok"), ("a", END, "fim"), ("b", END, None)))
POR_NO = {"a": lambda _estado: "ok"}


class TestAsGuardas(unittest.TestCase):
    def test_tabelas_coerentes_compilam(self) -> None:
        grafo = montar_grafo(({"a": _no, "b": _no},), COERENTE, POR_NO, DEPS)
        self.assertEqual(set(grafo.get_graph().nodes) - {START, END}, {"a", "b"})

    def test_a_colisao_entre_duas_tabelas_de_nos_levanta(self) -> None:
        with self.assertRaisesRegex(GrafoIncoerenteError, "duas tabelas"):
            montar_grafo(({"a": _no, "b": _no}, {"b": _no}), COERENTE, POR_NO, DEPS)

    def test_um_nome_repetido_no_NOS_levanta_pela_contagem(self) -> None:
        """Os conjuntos batem; so a contagem ve a repeticao."""
        repetido = _tabela(("a", "b", "b"), ((START, "a", None), ("a", "b", "ok"), ("b", END, None)))
        with self.assertRaisesRegex(GrafoIncoerenteError, "nome repetido"):
            montar_grafo(({"a": _no, "b": _no},), repetido, POR_NO, DEPS)

    def test_um_no_sem_funcao_levanta(self) -> None:
        with self.assertRaisesRegex(GrafoIncoerenteError, "nos sem funcao"):
            montar_grafo(({"a": _no},), COERENTE, POR_NO, DEPS)

    def test_uma_aresta_para_um_no_que_nao_existe_levanta(self) -> None:
        fantasma = _tabela(("a", "b"), ((START, "a", None), ("a", "b", "ok"), ("b", "c", None)))
        with self.assertRaisesRegex(GrafoIncoerenteError, "nao existem"):
            montar_grafo(({"a": _no, "b": _no},), fantasma, POR_NO, DEPS)

    def test_um_no_condicional_sem_encaminhador_levanta(self) -> None:
        with self.assertRaisesRegex(GrafoIncoerenteError, "sem encaminhador"):
            montar_grafo(({"a": _no, "b": _no},), COERENTE, {}, DEPS)

    def test_o_piso_recusa_abaixo_e_aceita_no_piso(self) -> None:
        abaixo = _tabela(COERENTE.NOS, ((START, "a", None), ("a", END, None), ("b", END, None)), 0.69)
        with self.assertRaisesRegex(GrafoIncoerenteError, "21.4"):
            montar_grafo(({"a": _no, "b": _no},), abaixo, {}, DEPS, piso=0.70)
        no_piso = _tabela(COERENTE.NOS, ((START, "a", None), ("a", END, None), ("b", END, None)), 0.70)
        montar_grafo(({"a": _no, "b": _no},), no_piso, {}, DEPS, piso=0.70)
        # Sem piso declarado nao se mede: o reaproveitamento e da vertical.
        montar_grafo(({"a": _no, "b": _no},), abaixo, {}, DEPS)


class TestPelasVerticais(unittest.TestCase):
    """As guardas chegam a cada vertical pela ligacao real do `build_graph`."""

    def _deps(self, modulo: Any) -> Any:
        return modulo.Dependencias(tools=None, saida=grafos.SaidaPorLigar())

    def test_os_tres_grafos_compilam_com_as_arestas_da_tabela(self) -> None:
        for modulo, tabela in ((vendedor, tabela_do_vendedor), (servicos, tabela_de_servicos), (dono, tabela_do_dono)):
            with self.subTest(vertical=modulo.__name__):
                compilado = modulo.build_graph(self._deps(modulo))
                self.assertEqual(tabela.pares_do_compilado(compilado), tabela.pares())

    def test_a_contagem_morde_em_servicos(self) -> None:
        repetido = (*tabela_de_servicos.NOS, "compose")
        with mock.patch.object(tabela_de_servicos, "NOS", repetido):
            with self.assertRaisesRegex(servicos.GrafoIncoerenteError, "nome repetido"):
                servicos.build_graph(self._deps(servicos))

    def test_o_piso_do_21_4_morde_no_arranque_do_dono(self) -> None:
        with mock.patch.object(tabela_do_dono, "REAPROVEITAMENTO_MINIMO", 0.99):
            with self.assertRaisesRegex(dono.GrafoIncoerenteError, "21.4"):
                dono.build_graph(self._deps(dono))

    def test_o_erro_e_um_so_nas_tres(self) -> None:
        self.assertIs(vendedor.GrafoIncoerenteError, GrafoIncoerenteError)
        self.assertIs(servicos.GrafoIncoerenteError, GrafoIncoerenteError)
        self.assertIs(dono.GrafoIncoerenteError, GrafoIncoerenteError)


class TestSemNomeDeVertical(unittest.TestCase):
    def test_o_construtor_nao_nomeia_vertical_nenhuma(self) -> None:
        fonte = inspect.getsource(esqueleto)
        self.assertIsNone(re.search(r"vendedor|servicos|assistente|dono", fonte, re.IGNORECASE))


if __name__ == "__main__":
    unittest.main()
