"""Os dois pagamentos retidos em `staging` (KAM-484): o guiao sobre o do G2.

O veredicto mede-se na pilha inteira, em `db/tests_jornadas/test_medicoes.py`.
"""

from __future__ import annotations

import unittest
from unittest import mock

from k3s_staging import aplicar, conversa, jornada, retidos

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        for ensaio in (None, "preparar", "conferir"):
            texto = retidos.guiao("staging", ["k"], CONFIGURACAO, ensaio)
            texto.encode("ascii")
            compile(texto, "guiao", "exec")
            self.assertNotIn(conversa.LACO_DO_G2, texto)
            self.assertIn("    with dono_desviado():\n        medir_os_retidos()\n", texto)
            self.assertIn(f"\nENSAIO = {ensaio!r}\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                retidos.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            retidos.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


if __name__ == "__main__":
    unittest.main()
