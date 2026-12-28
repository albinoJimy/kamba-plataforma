"""O registo da loja em `staging` (KAM-531, KAM-538): o guiao sobre o do G2. O percurso corre em `db/tests_integracao/test_documentos_da_loja.py`."""

from __future__ import annotations

import unittest
from unittest import mock

from k3s_staging import aplicar, conversa, jornada, registo_da_loja

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        for com_pessoa in (False, True):
            texto = registo_da_loja.guiao("staging", ["k"], CONFIGURACAO, com_pessoa=com_pessoa)
            texto.encode("ascii")
            compile(texto, "guiao", "exec")
            self.assertNotIn(conversa.LACO_DO_G2, texto)
            self.assertIn("    medir_o_registo()\n", texto)
            self.assertIn(f"\nCOM_PESSOA = {com_pessoa}\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                registo_da_loja.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            registo_da_loja.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


class TestAntesDeCriar(unittest.TestCase):
    """O que falta diz-se antes de haver registos: nenhum destes chega a tocar na base."""

    def _comecar(self, *, flag: str = "ligada", textos: str = "4", autorizado: bool = False) -> list[str]:
        ditos: list[str] = []
        ambiente = {"Falhou": Falhou, "emitir": lambda passo, ok, **_: ditos.append(f"{passo}:{ok}"), "um": lambda _: textos}
        exec(registo_da_loja.MEDICAO, ambiente)  # noqa: S102  (o texto e nosso)
        ambiente["flag_do_registo"] = lambda *_: flag
        dono = mock.Mock(telefone="+244900000001")
        dono.no_web.return_value = {"autorizado": autorizado}
        try:
            ambiente["antes_de_comecar"]([dono])
        except Falhou as erro:
            ditos.append(str(erro))
        return ditos

    def test_pára_sem_a_flag_sem_os_contratos_ou_com_um_telefone_que_paga(self) -> None:
        self.assertNotIn("nao se criou", " ".join(self._comecar()))
        for falta in ({"flag": ""}, {"textos": "3"}, {"autorizado": True}):
            with self.subTest(falta=falta):
                self.assertIn("nao se criou registo nenhum", self._comecar(**falta)[-1])


if __name__ == "__main__":
    unittest.main()
