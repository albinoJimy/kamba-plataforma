"""A segunda pessoa em `staging` (KAM-433): o guiao sobre o do G2.

O veredicto mede-se na pilha inteira, em `db/tests_jornadas/test_medicoes.py`.
"""

from __future__ import annotations

import unittest
from unittest import mock

from k3s_staging import aplicar, conversa, jornada, segunda_pessoa

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = segunda_pessoa.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_a_segunda_pessoa()\n", texto)

        self.assertIn("\nCOM_O_TELEFONE = False\n", texto)
        compile(segunda_pessoa.guiao("staging", ["k"], CONFIGURACAO, com_o_telefone=True), "guiao", "exec")

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                segunda_pessoa.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            segunda_pessoa.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


if __name__ == "__main__":
    unittest.main()
