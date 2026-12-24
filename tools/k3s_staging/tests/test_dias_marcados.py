"""Um dia que o dono fecha, em `staging` (KAM-474): o guiao sobre o do G2, e o veredicto com um no falso."""

from __future__ import annotations

import datetime
import json
import unittest
from unittest import mock

from k3s_staging import aplicar, conversa, dias_marcados, jornada, pontos_na_conversa
from k3s_staging.tests.test_pontos_na_conversa import No

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
NATAL = datetime.date(2026, 12, 25)


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = dias_marcados.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_os_dias_marcados()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                dias_marcados.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            dias_marcados.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class NoComDias(No):
    """O no falso da `pontos_na_conversa`, com a previsao a 25 de Dezembro e o dia seguinte se ela estiver fechada."""

    def __init__(self, defeito: str = "", flags=("ligada", "ligada")) -> None:
        super().__init__(defeito, flags)
        self.pontos["loja"]["diasMarcados"] = []

    def dizer(self, ponto) -> str:
        fechado = bool(ponto["diasMarcados"]) or self.defeito == "nao volta" and bool(self.marcacoes)
        dia = NATAL + datetime.timedelta(days=fechado and self.defeito != "promete na mesma")
        texto = f"{super().dizer(ponto)}\nPrevisão para levantar: a partir de {dia:%d/%m/%Y} às 08h45"
        return texto + ("\nFechado a 25 de Dezembro" if fechado else "")

    def receber(self, contacto, mensagem) -> None:
        super().receber(contacto, mensagem)
        if self.defeito == "a morada cala" and "morada" in mensagem["text"]["body"]:
            self.texto = "Morada: Rua de Ensaio, 1"

    marcacoes = 0

    def com(self, servico, codigo, entrada):
        pedido = json.loads(entrada)
        if not pedido["rota"].endswith("mark-pickup-days"):
            return super().com(servico, codigo, entrada)
        self.marcacoes += 1
        corpo = pedido["corpo"]
        if self.defeito == "cai uma vez" and self.marcacoes == 2:
            raise OSError("o Pod reiniciou")
        fecha = corpo["horas"] is not None or self.defeito == "nao desmarca"
        self.pontos["loja"]["diasMarcados"] = [f"{corpo['de']}/{corpo['ate']}="] if fecha else []
        return mock.Mock(stdout=json.dumps({"http": 200, "corpo": {"valor": {"pontos": []}}}), returncode=0)

    def correr(self) -> bool:
        partes = pontos_na_conversa.MEDICAO + dias_marcados.MEDICAO
        # O arranque do no falso chama a medicao dos pontos: aqui e a dos dias.
        partes += "\n\nmedir_os_pontos_na_conversa = medir_os_dias_marcados\n"
        with mock.patch.object(pontos_na_conversa, "MEDICAO", partes):
            return super().correr()


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_e_nao_deixa_nada(self) -> None:
        no = NoComDias()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertTrue(all(no.emitidos.values()), no.emitidos)
        self.assertEqual((no.feitas, no.pontos["loja"]["diasMarcados"], len(no.clientes)), ([], [], 1))

    def test_cada_defeito_reprova_no_seu_passo_e_o_dia_desmarca_se(self) -> None:
        for defeito, passo in (("promete na mesma", "o dia fechado muda a previsao"),
                               ("a morada cala", "a morada diz o dia fechado"), ("nao desmarca", "reposicao"),
                               ("nao volta", "desmarcado")):
            with self.subTest(defeito):
                no = NoComDias(defeito)
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo], no.emitidos)
                if defeito != "nao desmarca":
                    self.assertEqual(no.pontos["loja"]["diasMarcados"], [])

    def test_uma_falha_ao_desmarcar_repete_se(self) -> None:
        no = NoComDias("cai uma vez")
        with mock.patch("time.sleep"):
            self.assertTrue(no.correr(), no.emitidos)
        self.assertEqual((no.marcacoes, no.pontos["loja"]["diasMarcados"]), (3, []))

    def test_com_um_dia_ja_marcado_nao_lhe_toca(self) -> None:
        no = NoComDias()
        no.pontos["loja"]["diasMarcados"] = ["2026-12-26/2026-12-26=10:00-14:00"]
        self.assertFalse(no.correr())
        self.assertEqual((no.marcacoes, no.nascidos), (0, 0))

    def test_sem_a_flag_num_pod_nao_comeca(self) -> None:
        no = NoComDias(flags=("ligada", ""))
        self.assertFalse(no.correr())
        self.assertEqual(no.nascidos, 0)


if __name__ == "__main__":
    unittest.main()
