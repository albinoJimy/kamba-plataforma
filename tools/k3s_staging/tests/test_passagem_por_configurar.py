"""A medicao da loja sem o atendimento configurado (KAM-447): o guiao compila, repoe o molde, e morde."""

from __future__ import annotations

import json
import unittest
from unittest import mock

from k3s_staging import aplicar, conversa, jornada, passagem_por_configurar as ppc

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
TENANT = "00000000-0000-4000-8000-000000276001"
FALTA = "KAMBA_SECRET_CHATWOOT_USER_TOKEN__" + TENANT.replace("-", "_").upper()
MOLDE = f"IFS= read -r {FALTA} < /x || :\nOUTRO=1\n{FALTA}=\"${{{FALTA}:-}}\"\n"


class TestGuiao(unittest.TestCase):
    def test_compila_e_corre_com_o_dono_desviado(self) -> None:
        texto = ppc.guiao("staging", ["k"], CONFIGURACAO)
        compile(texto, "guiao", "exec")
        self.assertIn("    with dono_desviado():\n        medir_a_passagem_por_configurar()\n", texto)
        self.assertNotIn("ESPEC_ABERTURA", texto)

    def test_o_g2_que_mudou_recusa(self) -> None:
        with mock.patch.object(conversa, "ANCORA", "nao esta la"), self.assertRaises(aplicar.Recusado):
            ppc.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            ppc.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


class No:
    """`cancela`: o HND de antes. `duas`: o cliente recebe dois avisos. `avisos`: os do dono."""

    def __init__(self, *, cancela=False, duas=False, avisos=1, recusa=None, molde=MOLDE) -> None:
        self.cancela, self.duas, self.avisos, self.recusa, self.molde = cancela, duas, avisos, recusa, molde
        self.modo, self.passagem, self.reinicios = "bot", None, 0
        self.emitidos: dict[str, bool] = {}

    def kubectl(self, *args, **_):
        if args[2] == self.recusa:
            return mock.Mock(returncode=1, stdout="")
        if args[2] == "patch":
            self.molde = json.loads(args[-1])["data"]["segredos.env"]
        if args[2:4] == ("rollout", "restart"):
            self.reinicios += 1
            if FALTA in self.molde and self.passagem and self.passagem[0] == "degraded":
                self.passagem, self.modo = ["degraded", "t", "2" if self.duas else "1"], "humano"
        return mock.Mock(returncode=0, stdout=json.dumps({"data": {"segredos.env": self.molde}}))

    def sql(self, texto: str) -> list[list[str]]:
        if "aviso_ao_dono" in texto:
            return [["guardado"]] * self.avisos
        return [list(self.passagem)] if self.passagem else []

    def correr(self) -> bool:
        no = self

        class Cliente:
            contacto = "c"

            def consentir(self, _texto):
                pass

            def escrever(self, _texto):
                no.passagem = ["cancelled" if no.cancela else "degraded", "f", "0"]
                no.modo = "pausada"

            def modo(self):
                return no.modo

            def exigir_modo(self, rotulo, esperado):
                if no.modo != esperado:
                    raise Falhou(rotulo)

            def exigir_saida(self, _rotulo):
                pass

        espaco = {"ESPACO": "e", "TENANT": TENANT, "json": json, "Falhou": Falhou, "Cliente": Cliente,
                  "kubectl": self.kubectl, "sql": self.sql, "esperar": lambda condicao, _s=0: condicao(),
                  "time": mock.Mock(), "emitir": lambda passo, ok, **_: self.emitidos.__setitem__(passo, ok)}
        exec(jornada.A_REPOR + ppc.MEDICAO.replace("ESPEC_ABERTURA", "1"), espaco)  # noqa: S102 - o guiao e nosso, e o no e falso
        try:
            espaco["medir_a_passagem_por_configurar"]()
        except Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_passa_e_repoe_o_molde(self) -> None:
        no = No()
        self.assertTrue(no.correr(), no.emitidos)
        self.assertTrue(all(no.emitidos.values()), no.emitidos)
        self.assertEqual((no.molde, no.reinicios), (MOLDE, 2))

    def test_morde_e_repoe_o_molde_na_mesma(self) -> None:
        for nome, no in {"cancela": No(cancela=True), "dois avisos ao cliente": No(duas=True),
                         "o dono sem aviso": No(avisos=0), "o dono com dois": No(avisos=2)}.items():
            with self.subTest(nome):
                self.assertFalse(no.correr())
                self.assertEqual((no.molde, no.reinicios), (MOLDE, 2))

    def test_inconclusivo_nao_mexe_em_nada(self) -> None:
        for no in (No(recusa="get"), No(molde="OUTRO=1\n")):
            self.assertFalse(no.correr())
            self.assertEqual(no.reinicios, 0)


if __name__ == "__main__":
    unittest.main()
