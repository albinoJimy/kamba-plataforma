"""O numerario em `staging` (KAM-401): o guiao sobre o do G2.

O veredicto mede-se contra a base e o COM, em `db/tests_entrada/test_medicao_do_numerario.py`.
"""

from __future__ import annotations

import unittest
from unittest import mock

from k3s_staging import aplicar, conversa, jornada, numerario

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = numerario.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_o_numerario()\n", texto)
        self.assertIn("\nTELEFONE = None\n", texto)

    def test_com_o_telefone_o_guiao_sabe_a_parte(self) -> None:
        for parte in ("preparar", "conferir"):
            texto = numerario.guiao("staging", ["k"], CONFIGURACAO, parte)
            compile(texto.encode("ascii"), "guiao", "exec")
            self.assertIn(f"\nTELEFONE = '{parte}'\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                numerario.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            numerario.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


if __name__ == "__main__":
    unittest.main()
