"""A copia dos dados em `staging` (KAM-576): o guiao sobre o do G2. A copia mede-se em `db/tests_lote/test_copia_dos_dados.py`."""

from __future__ import annotations

import shutil
import subprocess
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

from k3s_staging import aplicar, conversa, copia_dos_dados, jornada

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = copia_dos_dados.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_a_copia()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                copia_dos_dados.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            copia_dos_dados.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])

    @unittest.skipUnless(shutil.which("node"), "sem node")
    def test_o_programa_do_pod_e_node_valido(self) -> None:
        feito = subprocess.run(["node", "--check", "--input-type=module", "-"], input=copia_dos_dados.NODE, text=True,
                               encoding="utf-8", capture_output=True)
        self.assertEqual(feito.returncode, 0, feito.stderr)

    def test_a_pagina_publica_da_o_estado_ou_o_erro(self) -> None:
        class Pagina(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                self.send_response(200 if self.path == "/os-meus-dados" else 404)
                self.end_headers()

            def log_message(self, *_a) -> None:
                pass

        espaco = {"urllib": urllib, "secrets": mock.Mock(token_bytes=bytes)}
        exec(copia_dos_dados.MEDICAO, espaco)  # noqa: S102 - o guiao desta pasta, como corre no no
        servidor = HTTPServer(("127.0.0.1", 0), Pagina)
        origem = "http://127.0.0.1:%d" % servidor.server_port
        threading.Thread(target=servidor.serve_forever, daemon=True).start()
        with mock.patch.dict("os.environ", {"no_proxy": "127.0.0.1"}):
            self.assertEqual([espaco["no_endereco_publico"](o) for o in (origem, origem + "/", origem + "/x")], [200, 200, 404])
            servidor.shutdown()
            servidor.server_close()
            self.assertEqual(espaco["no_endereco_publico"](origem), "URLError")


if __name__ == "__main__":
    unittest.main()
