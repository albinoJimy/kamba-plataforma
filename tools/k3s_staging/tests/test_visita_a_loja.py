"""A visita a uma loja em `staging` (KAM-677): o guiao sobre o do G2, e o veredicto com um no falso."""

from __future__ import annotations

import contextlib
import re
import time
import unittest
from unittest import mock

from k3s_staging import aplicar, conversa, jornada, visita_a_loja

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
ANTES = ["0", "5000000", "NULL", "k1_completo", "sistema:x", "x.1"]


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = visita_a_loja.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_a_visita()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"), self.assertRaises(aplicar.Recusado):
            visita_a_loja.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            visita_a_loja.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


class No:
    """O no falso: a loja, a visita e a varredura, e um defeito de cada vez."""

    def __init__(self, defeito: str = "", *, viva: list | None = None, antes: list | None = None) -> None:
        self.defeito, self.viva, self.antes = defeito, viva, antes or ANTES
        self.nivel, self.motivo, self.anulou = self.antes[0], self.antes[3], ""

    @property
    def conta(self) -> bool:
        return bool(self.viva) and (self.viva[1] == "confirmada" or self.defeito == "conta por confirmar")

    def consola(self, chamada: str) -> str:
        nome, *campos = re.findall(r"^\w+|'([^']*)'", chamada)
        nome, quem = chamada.split("(")[0], campos[-1]
        if nome == "visita_registar":
            self.viva = ["v1", "registada", quem]
            return "visita_registada"
        if nome == "visita_confirmar":
            if self.viva[2] == quem and self.defeito != "a mesma confirma":
                return "visita_mesma_pessoa"
            self.viva[1] = "confirmada"
            return "visita_confirmada"
        if self.viva[1] == "registada" or self.anulou not in ("", quem) or self.defeito == "uma anula":
            self.viva, self.anulou = None, ""
            return "visita_anulada"
        self.anulou = quem
        return "visita_falta_outra"

    def sql(self, texto: str):
        if "q:viva" in texto:
            return [list(self.viva)] if self.viva else []
        if "q:antes" in texto:
            return [list(self.antes)]
        if "q:nivel" in texto:
            return [[self.nivel, self.motivo]]
        if "q:repor" in texto and self.defeito != "nao repoe":
            self.nivel, self.motivo = self.antes[0], self.antes[3]
        return []

    def um(self, texto: str) -> str:
        if "q:consola" in texto:
            return self.consola(re.search(r"SELECT platform\.(.*);$", texto).group(1))
        nivel, motivo = re.search(r"SET nivel = (\d), motivo = '(\w+)'", texto).groups()
        if nivel == "2" and not self.conta and self.defeito != "sobe sem visita":
            return "recusou"
        self.nivel, self.motivo = nivel, motivo
        return "escreveu"

    def esperar(self, condicao, _segundos=0):
        if not self.conta and self.nivel == "2" and self.defeito != "a varredura parou":
            self.nivel, self.motivo = "1", "recalibracao"
        return condicao()

    def correr(self) -> str:
        """Vazio se passou, ou o passo que falhou."""
        def exigir(passo, ok, _porque="", **_):
            if not ok:
                raise Falhou(passo)

        espaco = {"TENANT": "t", "time": time, "Falhou": Falhou, "sql": self.sql, "um": self.um, "exigir": exigir, "esperar": self.esperar,
                  "no_com": lambda _rota: {"visita": "falta" if not self.viva else "confirmada" if self.conta else "registada"}, "a_repor": contextlib.nullcontext, "emitir": lambda *_, **__: None}
        exec(visita_a_loja.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso
        try:
            espaco["medir_a_visita"]()
        except Falhou as erro:
            return str(erro)
        return ""


class TestMedicao(unittest.TestCase):
    def test_mede_tudo_e_repoe_a_loja(self) -> None:
        for antes in (ANTES, ["1", "15000000", "50000000", "historico_independente", "sistema:x", "x.1"]):
            no = No(antes=antes)
            self.assertEqual(no.correr(), "")
            self.assertEqual((no.nivel, no.motivo, no.viva), (antes[0], antes[3], None))

    def test_cada_defeito_reprova_no_passo_dele_e_nao_deixa_visita_viva(self) -> None:
        for defeito, passo in (
            ("sobe sem visita", "sem visita, a base recusa o nivel 2"), ("a mesma confirma", "a mesma pessoa nao confirma"),
            ("conta por confirmar", "por confirmar nao conta"), ("uma anula", "uma pessoa nao a anula"),
            ("a varredura parou", "a varredura baixa a loja ao nivel 1"), ("nao repoe", "o nivel de antes"),
        ):
            with self.subTest(defeito=defeito):
                no = No(defeito)
                self.assertEqual(no.correr(), passo)
                self.assertIsNone(no.viva)

    def test_a_que_uma_corrida_morta_deixou_anula_se_primeiro(self) -> None:
        no = No(viva=["v0", "confirmada", "medicao-677-a"])
        self.assertEqual((no.correr(), no.viva), ("", None))

    def test_uma_visita_verdadeira_ou_uma_loja_no_2_nao_se_tocam(self) -> None:
        verdadeira = ["v0", "confirmada", "armando"]
        no = No(viva=list(verdadeira))
        self.assertEqual(no.correr(), "a loja nao tem visita")
        self.assertEqual((no.viva, no.anulou), (verdadeira, ""))
        self.assertEqual(No(antes=["2", *ANTES[1:]]).correr(), "a loja tem nivel, e nao e o 2")


if __name__ == "__main__":
    unittest.main()
