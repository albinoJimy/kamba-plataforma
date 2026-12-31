"""A medicao do acesso ao painel do atendimento (KAM-590): recusa, sintaxe do no, e tira sempre a pessoa que criou.

O caminho inteiro mediu-se com o Chatwoot verdadeiro (`docs/evidencia/KAM-590.md` §6)."""

from __future__ import annotations

import argparse
import ast
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from k3s_staging import acesso_ao_atendimento, aplicar

#: Um `kubectl` falso, que regista o que lhe pedem. O endereco que da leva a uma porta fechada.
KUBECTL = textwrap.dedent('''
    import json, os, sys
    args = sys.argv[1:]
    if "configmap" in args:
        print(os.environ["KAMBA_MARCA"], end="")
        sys.exit()
    ruby = args[-1]
    pedido = "tirar" if "na_conta.destroy!" in ruby else "dar" if "InboxMember.find_or_create_by!" in ruby else "acessos"
    with open(os.environ["KAMBA_PEDIDOS"], "a") as f:
        f.write(pedido + "\\n")
    print(json.dumps({"tirar": {"pessoa": "apagada"}, "acessos": {"pessoas": [["Ana", "ana@exemplo.invalid"]]},
                      "dar": {"acesso": "dado", "endereco": "http://127.0.0.1:9/app/auth/password/edit?reset_password_token=bilhete-xyz"}}[pedido]))
''')


class TestAcessoAoAtendimento(unittest.TestCase):
    def correr(self, marca: str) -> tuple[subprocess.CompletedProcess[str], list[str]]:
        with tempfile.TemporaryDirectory() as pasta:
            falso, pedidos = Path(pasta) / "kubectl.py", Path(pasta) / "pedidos"
            falso.write_text(KUBECTL, encoding="utf-8")
            pedidos.touch()
            r = subprocess.run([sys.executable, "-"], input=acesso_ao_atendimento.guiao("staging", [sys.executable, str(falso)]),
                               capture_output=True, text=True,
                               env={**os.environ, "KAMBA_MARCA": marca, "KAMBA_PEDIDOS": str(pedidos), "no_proxy": "127.0.0.1"})
            return r, pedidos.read_text().split()

    def test_o_guiao_corre_no_python_do_no(self):
        ast.parse(acesso_ao_atendimento.guiao("staging", ["k"]), feature_version=(3, 8))

    def test_aceita_a_reserva_que_o_lote_lhe_passa(self):
        analisador = argparse.ArgumentParser()
        acesso_ao_atendimento.argumentos(analisador)
        opcoes = analisador.parse_args(["--ambiente", "staging", "--ssh", "x", "--chave", "y", "--reserva", "r1"])
        self.assertEqual(opcoes.reserva, "r1")

    def test_prod_recusa_antes_de_falar_com_o_no(self):
        with self.assertRaises(aplicar.Recusado):
            acesso_ao_atendimento.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])

    def test_um_cluster_que_nao_diz_staging_recusa(self):
        r, pedidos = self.correr("prod")
        self.assertEqual((r.returncode, pedidos), (2, []))

    def test_uma_falha_a_meio_tira_a_pessoa_e_nao_mostra_o_endereco(self):
        r, pedidos = self.correr("staging")
        self.assertEqual((r.returncode, pedidos), (1, ["acessos", "dar", "tirar", "acessos"]), r.stdout + r.stderr)
        self.assertIn("NAO  a medicao chegou ao fim", r.stdout)
        for valor in ("bilhete-xyz", "reset_password_token", "ana@exemplo.invalid"):
            self.assertNotIn(valor, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
