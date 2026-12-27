"""A segunda pessoa em `staging` (KAM-433): o guiao sobre o do G2.

O veredicto mede-se na pilha inteira, em `db/tests_jornadas/test_medicoes.py`.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from k3s_staging import aplicar, conversa, jornada, segunda_pessoa

RAIZ = Path(__file__).resolve().parents[3]
#: Faz de no: diz que espera, e so acaba bem se alguem o leu enquanto esperava.
NO_FALSO = """
import pathlib, sys, time
sys.stdin.read()
print("a espera do dono", flush=True)
for _ in range(50):
    if pathlib.Path(sys.argv[1]).exists():
        sys.exit(0)
    time.sleep(0.1)
sys.exit(3)
"""
OPERADOR = """
import pathlib, sys
from types import SimpleNamespace
from k3s_staging import segunda_pessoa
sys.exit(segunda_pessoa.comando(pathlib.Path(sys.argv[1]), SimpleNamespace(ambiente="staging", com_o_telefone=True),
                                transporte=[sys.executable, "-c", sys.argv[2], sys.argv[3]]))
"""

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

    def test_so_com_o_telefone_o_aviso_do_registo_vai_ao_dono_verdadeiro(self) -> None:
        """A 2026-12-27 a medicao mandou-lhe «Uma pessoa escreveu o codigo», que parecia um ataque."""
        ramo = segunda_pessoa.MEDICAO.partition("            if COM_O_TELEFONE:\n                registar_a_segunda(segunda)\n")[2]
        self.assertTrue(ramo)
        self.assertEqual(segunda_pessoa.MEDICAO.count(" registar_a_segunda(segunda)\n"), 2)
        self.assertIn("                with dono_desviado():\n                    registar_a_segunda(segunda)\n", ramo)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            segunda_pessoa.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])

    def test_com_o_telefone_a_espera_ve_se_enquanto_dura(self) -> None:
        """O dono so escreve o pedido e o valor certos se quem corre a medicao os ler antes de ela acabar."""
        with tempfile.TemporaryDirectory() as pasta:
            lido = Path(pasta) / "lido"
            with subprocess.Popen([sys.executable, "-c", OPERADOR, str(RAIZ), NO_FALSO, str(lido)],
                                  cwd=RAIZ / "tools", stdout=subprocess.PIPE, text=True) as operador:
                self.assertEqual(operador.stdout.readline(), "a espera do dono\n")
                lido.touch()
            self.assertEqual(operador.returncode, 0, "a linha so apareceu depois de a medicao acabar")


if __name__ == "__main__":
    unittest.main()
