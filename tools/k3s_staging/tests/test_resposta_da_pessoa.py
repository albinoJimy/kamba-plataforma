"""A medicao da resposta de uma pessoa (KAM-448): o guiao compila e morde. O percurso corre em `tests_jornadas.test_medicoes`."""

from __future__ import annotations

import unittest
from unittest import mock

from k3s_staging import aplicar, conversa, resposta_da_pessoa as rdp

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
ENVIO = ["id", "failed", "100"]


class Falhou(Exception):
    pass


class TestGuiao(unittest.TestCase):
    def test_compila_e_corre_com_o_dono_desviado(self) -> None:
        texto = rdp.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertIn("    with dono_desviado():\n        medir_a_resposta()\n", texto)

    def test_o_g2_que_mudou_recusa_e_so_corre_em_staging(self) -> None:
        with mock.patch.object(conversa, "ANCORA", "nao esta la"), self.assertRaises(aplicar.Recusado):
            rdp.guiao("staging", ["k"], CONFIGURACAO)
        with self.assertRaises(aplicar.Recusado):
            rdp.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])

    def _medir(self, saidas: dict[int, list], pessoa: bool = True) -> None:
        ambiente = {"Falhou": Falhou, "Cliente": mock.Mock(), "pedir_humano": lambda _: "p", "emitir": mock.Mock(), "SOSSEGO": 0,
                    "time": mock.Mock(), "FINAIS": ("recusado",), "de": lambda _: "recusado", "esperar": lambda f: f()}
        exec(compile(rdp.MEDICAO, "<medicao>", "exec"), ambiente)  # noqa: S102 - o guiao e nosso
        ambiente["no_chatwoot"] = lambda *_: {"conversa": True, "pessoa": pessoa, "nota": 1, "resposta": 2}
        ambiente["saidas_da"] = lambda _, mensagem: saidas.get(mensagem, [])
        ambiente["medir_a_resposta"]()

    def test_morde(self) -> None:
        self._medir({2: [ENVIO]})
        for saidas, pessoa in (({}, True), ({2: [ENVIO, ENVIO]}, True), ({1: [ENVIO], 2: [ENVIO]}, True), ({2: [ENVIO]}, False)):
            with self.subTest(saidas=saidas, pessoa=pessoa), self.assertRaises(Falhou):
                self._medir(saidas, pessoa)


if __name__ == "__main__":
    unittest.main()
