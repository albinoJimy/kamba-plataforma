"""O comando `dados-ficticios` (KAM-618). O percurso, com a base e o codigo do painel, corre em `db/tests_lote/test_telefone_da_loja.py`."""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from k3s_staging import aplicar, dados_ficticios, valores

RAIZ = Path(__file__).resolve().parents[3]


class TestDadosFicticios(unittest.TestCase):
    def test_o_guiao_e_ascii_e_compila(self) -> None:
        texto = dados_ficticios.guiao_da_arrumacao(RAIZ, ["k"])
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn("@ESPEC@", texto)

    def test_so_staging(self) -> None:
        with mock.patch.object(valores, "correr_no_no") as correr, self.assertRaises(aplicar.Recusado):
            dados_ficticios.comando(RAIZ, mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])
        correr.assert_not_called()

    def test_sem_a_lista_das_lojas_nao_escreve(self) -> None:
        r = subprocess.run([sys.executable, "-c", dados_ficticios.guiao_da_arrumacao(RAIZ, ["false"])], capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", "a lista das lojas nao se leu\n"))


if __name__ == "__main__":
    unittest.main()
