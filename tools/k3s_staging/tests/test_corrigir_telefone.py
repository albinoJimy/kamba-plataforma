"""A correccao do telefone em `staging` (KAM-576): o guiao sobre o do G2, e a medicao contra uma entrada a fingir.

O comando mede-se contra a base em `db/tests_entrada/test_corrigir_telefone.py`. Aqui ve-se que a medicao passa quando ele
acerta e falha quando ele erra: uma medicao que nunca falha nao mede nada.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from k3s_staging import aplicar, conversa, corrigir_telefone, jornada, stock

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
RAIZ = Path(__file__).resolve().parents[3]
COMANDO = "services/worker-canal/src/corrigir_telefone.ts"


class Falhou(Exception):
    pass


class Loja:
    """A entrada, a base e o comando, em memoria. O `defeito` e o que o comando ou a entrada fazem mal."""

    def __init__(self, defeito: str = "") -> None:
        self.defeito, self.contas, self.numeros = defeito, {}, {}
        self.pedidos, self.conversas, self.argumentos, self.nascidos = [], [["humano"]], [], 0
        loja = self

        class Cliente:
            def __init__(self) -> None:
                n = loja.nascer()
                self.numero, self.bsuid, self.contacto = "99900000000%d" % n, "conta-%d" % n, None

            def _novo(self):
                return loja.contas.get(self.bsuid)

            def escrever(self, _texto) -> None:
                quem = loja.contas.get(self.bsuid) or loja.numeros.get(self.numero) or "contacto-%d" % loja.nascer()
                loja.contas[self.bsuid] = loja.numeros[self.numero] = quem
                self.contacto = self.contacto or quem

            consentir = escrever

            def exigir_saida(self, _rotulo) -> None:
                pass

        self.Cliente = Cliente

    def nascer(self) -> int:
        self.nascidos += 1
        return self.nascidos

    def kubectl(self, *args, entrada=None, tempo=None):
        self.argumentos.append(args)
        um, outro = entrada.splitlines()
        if um != outro and self.defeito != "aceita dois diferentes":
            return SimpleNamespace(returncode=1, stdout='{"outcome":"correccao_recusada","error_code":"numeros_diferentes"}\n', stderr="")
        if self.defeito != "nao muda o numero":
            ela = next(iter(self.numeros.values()))
            if self.defeito != "o antigo fica":
                self.numeros.clear()
            if self.defeito != "a conta antiga fica":
                self.contas.clear()
            self.numeros[um.lstrip("+")] = ela
        self.pedidos = [["recebido", "0"]] if self.defeito == "nao fecha" else [["concluido", "1"]]
        if self.defeito == "abre outra conversa":
            self.conversas.append(["bot"])
        return SimpleNamespace(returncode=0, stdout='{"outcome":"telefone_corrigido"}\n', stderr="")

    def sql(self, texto):
        return self.pedidos if "q:correccao" in texto else self.conversas

    def medir(self) -> None:
        espaco = {
            "Cliente": self.Cliente, "kubectl": self.kubectl, "sql": self.sql, "um": lambda _t: "41", "pedir_humano": lambda _c: "p",
            "Falhou": Falhou, "emitir": lambda *_a, **_k: None, "re": re, "ESPACO": "e", "TENANT": "t", "ESPEC": {"lancador": ["sh"]},
        }
        exigir = stock.MEDICAO[stock.MEDICAO.index("def exigir("):stock.MEDICAO.index("def repor(")]
        exec(exigir + corrigir_telefone.MEDICAO, espaco)  # noqa: S102 - o guiao desta pasta, como corre no no
        espaco["medir_a_correccao"]()


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = corrigir_telefone.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_a_correccao()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                corrigir_telefone.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            corrigir_telefone.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class TestMedicao(unittest.TestCase):
    def test_passa_quando_o_comando_acerta_e_o_numero_nunca_vai_nos_argumentos(self) -> None:
        loja = Loja()
        loja.medir()
        self.assertTrue(loja.argumentos)
        self.assertNotIn("999000", " ".join(a for args in loja.argumentos for a in args))

    def test_falha_com_cada_defeito(self) -> None:
        for defeito, onde in (
            ("aceita dois diferentes", "dois numeros diferentes"), ("nao fecha", "o pedido fecha"),
            ("a conta antiga fica", "a conta antiga"), ("nao muda o numero", "a conta antiga"),
            ("o antigo fica", "o numero antigo"), ("abre outra conversa", "continua na conversa"),
        ):
            with self.subTest(defeito), self.assertRaisesRegex(Falhou, onde):
                Loja(defeito).medir()

    @unittest.skipUnless(shutil.which("node") and (RAIZ / "packages/core-ts/dist").is_dir()
                         and (RAIZ / "services/worker-canal/node_modules").exists(), "sem node, ou sem o core-ts construido")
    def test_le_a_recusa_que_o_comando_verdadeiro_escreve(self) -> None:
        argumentos = []

        def kubectl(*args, entrada=None, tempo=None):
            argumentos.extend(args[args.index(COMANDO):])
            return subprocess.run(["node", *argumentos], cwd=RAIZ, input=entrada, text=True, capture_output=True, timeout=tempo)

        espaco = {"kubectl": kubectl, "re": re, "ESPACO": "e", "ESPEC": {"lancador": ["sh"]},
                  "TENANT": "00000000-0000-4000-8000-000000000000"}
        exec(corrigir_telefone.MEDICAO, espaco)  # noqa: S102
        self.assertEqual(espaco["corrigir"]("41", ["+999000000001", "+999000000002"]), (1, ["numeros_diferentes"]))


if __name__ == "__main__":
    unittest.main()
