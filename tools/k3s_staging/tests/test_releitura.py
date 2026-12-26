"""A releitura dos conteudos em `staging` (KAM-499): o guiao sobre o do G2, e o veredicto com um no falso."""

from __future__ import annotations

import re
import time
import unittest
from unittest import mock

from k3s_staging import ambiente, aplicar, conversa, jornada, releitura

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = releitura.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_a_releitura()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                releitura.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            releitura.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])

    def test_com_a_tarefa_parada_recusa_em_vez_de_esperar_25_minutos(self) -> None:
        with mock.patch.object(ambiente, "RELEITURA_PARADA_EM", ("staging",)):
            with self.assertRaisesRegex(aplicar.Recusado, "parada"):
                releitura.comando(mock.Mock(), mock.Mock(ambiente="staging", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


TRES_METRICAS = "screening_por_ler_age_seconds 0\nscreening_gasto_usd 0.4\nscreening_ilegiveis 0"


class No:
    """A tarefa corre logo a seguir a sementeira."""

    def __init__(self, *, corre=True, normal=("permitida", "nao"), vinho=("bloqueada", "sim"), gasto=("1", "0.000125", "310"), metricas=TRES_METRICAS):
        self.corre, self.normal, self.vinho, self.gasto, self.metricas = corre, normal, vinho, gasto, metricas
        self.semeados: list[str] = []
        self.arquivados = False
        self.emitidos: dict[str, bool] = {}

    def sql(self, texto: str) -> list[list[str]]:
        rotulo = re.match(r"/\*q:([\w-]+)\*/", texto)[1]
        if rotulo == "semear":
            self.semeados.append(re.search(r"stg-releitura-x-\w", texto)[0])
        elif rotulo == "fichas" and self.corre:
            return [[s, *v] for s, v in zip(self.semeados, (self.normal, self.vinho))]
        elif rotulo == "gasto":
            return [list(self.gasto)]
        elif rotulo == "arquivar":
            self.arquivados = all(s in texto for s in self.semeados)
        return []

    def correr(self) -> bool:
        espaco = {"TENANT": "t", "TRACO": "x", "Falhou": Falhou, "sql": self.sql, "um": lambda _t: "2026-12-26",
                  "time": mock.Mock(monotonic=time.monotonic), "esperar": lambda condicao, *_: condicao(),
                  "no_pod": lambda *_: mock.Mock(stdout=self.metricas + "\n"),
                  "emitir": lambda passo, ok, **_: self.emitidos.__setitem__(passo, ok)}
        exec(jornada.A_REPOR + releitura.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso, e o no e falso
        try:
            espaco["medir_a_releitura"]()
        except Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_e_arquiva(self) -> None:
        no = No()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertEqual((len(no.semeados), len(no.emitidos), all(no.emitidos.values())), (2, 5, True))
        self.assertTrue(no.arquivados)

    def test_cada_defeito_reprova_e_arquiva_na_mesma(self) -> None:
        for passo, no in (("a normal le-se e mostra-se", No(corre=False)),
                          ("a normal le-se e mostra-se", No(normal=("condicional", "sim"))),
                          ("a que fala de vinho cala-se", No(vinho=("bloqueada", "nao"))),
                          ("o classificador verdadeiro respondeu", No(gasto=("0", "0", "0"))),
                          ("as tres metricas dos alertas", No(metricas="screening_gasto_usd 0.4"))):
            with self.subTest(passo):
                self.assertFalse(no.correr())
                self.assertFalse(no.emitidos[passo])
                self.assertTrue(no.arquivados)


if __name__ == "__main__":
    unittest.main()
