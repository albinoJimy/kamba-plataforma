"""O `@defeito` mede o que promete, sem pilha (KAM-345)."""

from __future__ import annotations

import io
import unittest

from tests_jornadas.invariantes import ERRO_DO_ARNES, InvarianteViolada, defeito


def _correr(nome: str) -> unittest.TestResult:
    # A classe nasce aqui para o `discover` da suite nao a correr como jornada.
    class Jornadas(unittest.TestCase):
        def tearDown(self) -> None:
            erro = getattr(self, ERRO_DO_ARNES, None)
            if erro is not None:
                raise AssertionError("erro do arnes") from erro

        @defeito("canario")
        def test_invariante(self) -> None:
            raise InvarianteViolada("I1")

        @defeito("canario")
        def test_arnes(self) -> None:
            raise RuntimeError("o GWY respondeu 500")

        @defeito("canario")
        def test_corrigido(self) -> None:
            return

    return unittest.TextTestRunner(stream=io.StringIO()).run(Jornadas(nome))


class TestODefeito(unittest.TestCase):
    def test_a_invariante_violada_e_a_falha_esperada(self) -> None:
        r = _correr("test_invariante")
        self.assertEqual((len(r.expectedFailures), len(r.errors)), (1, 0))
        self.assertTrue(r.wasSuccessful())

    def test_um_erro_do_arnes_continua_erro(self) -> None:
        r = _correr("test_arnes")
        # O `tearDown` levanta-o: fica como falha, nunca como falha esperada.
        self.assertEqual((len(r.failures) + len(r.errors), len(r.expectedFailures)), (1, 0))
        self.assertFalse(r.wasSuccessful())

    def test_a_jornada_marcada_que_passa_parte_a_suite(self) -> None:
        r = _correr("test_corrigido")
        self.assertEqual(len(r.unexpectedSuccesses), 1)
        self.assertFalse(r.wasSuccessful())


if __name__ == "__main__":
    unittest.main()
