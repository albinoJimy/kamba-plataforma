"""O aviso unico dos pedidos que expiram, em `staging` (KAM-477): o guiao sobre o do G2.

O veredicto corre contra a pilha inteira em `db/tests_jornadas/test_medicoes.py`.
"""

from __future__ import annotations

import unittest
from unittest import mock

from k3s_staging import aplicar, conversa, expirados_juntos, jornada
from k3s_staging.tests import test_preparacao as base


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = expirados_juntos.guiao("staging", ["k"], base.CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_os_expirados_juntos()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                expirados_juntos.guiao("staging", ["k"], base.CONFIGURACAO)

    def test_so_se_deixam_sair_os_avisos_a_pedido(self) -> None:
        self.assertIn("\nDEIXAR_SAIR = False\n", expirados_juntos.guiao("staging", ["k"], base.CONFIGURACAO))
        self.assertIn("\nDEIXAR_SAIR = True\n", expirados_juntos.guiao("staging", ["k"], base.CONFIGURACAO, True))

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            expirados_juntos.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


if __name__ == "__main__":
    unittest.main()
